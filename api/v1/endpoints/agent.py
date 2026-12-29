# -*- coding: utf-8 -*-
"""
Agent API endpoints.
"""

import asyncio
from copy import copy
import json
import logging
import time
import uuid
from functools import partial
from typing import Any, Dict, List, Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from api.deps import get_agent_chat_session_service
from api.v1.schemas.system_config import AgentBackendStatusResponse
from src.config import get_config
from src.core.stock_execution_context import (
    StockCancellationToken, raise_if_stock_cancelled, set_current_stock_cancellation,
)
from src.llm.backend_registry import EXTERNAL_AGENT_NAMES
from src.llm.local_cli_backend import effective_local_cli_concurrency
from src.services.agent_chat_session_service import AgentChatSessionService, sanitize_chat_error
from src.services.agent_model_service import list_agent_model_deployments
from src.services.run_diagnostics import (
    activate_run_diagnostic_context, build_trace_id, reset_run_diagnostic_context,
)
from src.storage import ChatSessionStateConflict

# Tool name -> Chinese display name mapping
TOOL_DISPLAY_NAMES: Dict[str, str] = {
    "get_realtime_quote":         "获取实时行情",
    "get_daily_history":          "获取历史K线",
    "get_chip_distribution":      "分析筹码分布",
    "get_analysis_context":       "获取分析上下文",
    "get_stock_info":             "获取股票基本面",
    "search_stock_news":          "搜索股票新闻",
    "search_comprehensive_intel": "搜索综合情报",
    "analyze_trend":              "分析技术趋势",
    "calculate_ma":               "计算均线系统",
    "get_volume_analysis":        "分析量能变化",
    "analyze_pattern":            "识别K线形态",
    "calculate_quant_factors":    "计算量化多因子",
    "get_market_indices":         "获取市场指数",
    "get_sector_rankings":        "分析行业板块",
    "get_skill_backtest_summary": "获取技能回测概览",
    "get_strategy_backtest_summary": "获取策略回测概览",
    "get_stock_backtest_summary": "获取个股回测数据",
}

logger = logging.getLogger(__name__)

router = APIRouter()



AgentChoice = Literal["litellm", "codex_cli", "dsh_cli", "claude_code_cli", "opencode_cli"]
AgentMode = Literal["single", "quick", "standard", "full", "specialist"]
AgentRole = Literal["technical", "intel", "risk", "decision", "specialist"]


class ChatRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    message: str
    backend: Optional[AgentChoice] = None
    mode: Optional[AgentMode] = None
    role_backends: Dict[AgentRole, AgentChoice] = Field(default_factory=dict)
    session_id: Optional[str] = None
    session_generation: Optional[str] = Field(default=None, min_length=1, max_length=36)
    request_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    skills: Optional[List[str]] = Field(
        default=None,
        validation_alias=AliasChoices("skills", "strategies"),
    )
    context: Optional[Dict[str, Any]] = None  # Previous analysis context for data reuse

    @property
    def effective_skills(self) -> Optional[List[str]]:
        """Return skill ids from the unified request shape."""
        return self.skills


def _build_agent_chat_context(request: ChatRequest, config, skills: Optional[List[str]]) -> Dict[str, Any]:
    """Build the shared context contract for regular and streaming Agent Chat."""
    context = dict(request.context or {})
    context.pop("skills", None)
    context.pop("strategies", None)
    context.pop("analysis_memory_section", None)
    if skills is not None:
        context["skills"] = skills
    report_language = context.get("report_language")
    if not isinstance(report_language, str) or not report_language.strip():
        context["report_language"] = config.report_language
    return context


class ActiveStockContextResponse(BaseModel):
    stock_code: str
    stock_name: Optional[str]
    canonical_id: str
    asset_type: str


class SessionStateResponse(BaseModel):
    selected_skill_ids: Optional[List[str]]


class ChatResponse(BaseModel):
    success: bool
    content: str
    session_id: str
    trace_id: Optional[str] = Field(
        default=None, pattern="^[a-f0-9]{32}$", description="Server-generated usage trace for this turn",
    )
    error: Optional[str] = None
    backend: str
    mode: AgentMode
    role_backends: Dict[AgentRole, AgentChoice] = Field(default_factory=dict)
    duration_ms: int
    reused_reads: int
    error_code: Optional[str] = None
    active_stock_context: Optional[ActiveStockContextResponse]
    session_state_version: int
    session_generation: str
    session_state: SessionStateResponse


def _public_chat_state(*, active_stock_context, session_state_version, session_generation, selected_skill_ids):
    """One whitelist for detail, accepted and non-stream committed state."""
    stock = None if active_stock_context is None else {
        key: active_stock_context[key] for key in ("stock_code", "stock_name", "canonical_id", "asset_type")
    }
    return {
        "active_stock_context": stock,
        "session_state_version": session_state_version,
        "session_generation": session_generation,
        "session_state": {"selected_skill_ids": selected_skill_ids},
    }


def _execution_metrics(result, start: float) -> dict[str, int]:
    return {
        "duration_ms": round((time.monotonic() - start) * 1000),
        "reused_reads": getattr(result, "prefilled_reads", 0) + sum(
            1 for call in (getattr(result, "tool_calls_log", None) or [])
            if call.get("cached") and call.get("success")
        ),
    }


def _prepare_chat_request(request, config, session_id, session_service):
    """Prepare once against the session snapshot, then commit exactly one turn."""
    resolved = session_service.prepare_session_turn(
        config, session_id, request.message, request.effective_skills,
        context=_build_agent_chat_context(request, config, None),
        expected_generation=request.session_generation,
    )
    raise_if_stock_cancelled()
    if resolved.clarification is not None:
        accepted = session_service.commit_user_turn(resolved)
        return None, None, accepted, resolved.clarification
    executor = _build_executor(config, resolved.skill_selection.effective_skill_ids)
    turn = executor.prepare_turn(
        message=request.message, session_id=session_id, context=resolved.effective_context,
        selected_skill_ids=resolved.skill_selection.selected_skill_ids_update,
        resolved_turn=resolved, session_service=session_service,
    )
    return executor, turn, turn.accepted_snapshot, None


def _clarification_result(session_service, accepted, content, backend_id):
    from src.agent.executor import AgentResult

    raise_if_stock_cancelled()
    session_service.db.save_conversation_message(
        accepted["session_id"], "assistant", content, accepted_turn=accepted,
    )
    return AgentResult(success=True, content=content, backend=backend_id)


def _accepted_state_payload(accepted):
    return _public_chat_state(
        active_stock_context=accepted["active_stock_context"],
        session_state_version=accepted["session_state_version"],
        session_generation=accepted["session_generation"],
        selected_skill_ids=accepted["selected_skill_ids"],
    )


class SkillInfo(BaseModel):
    id: str
    name: str
    description: str
    category: Optional[str] = None
    revision: Optional[Dict[str, Any]] = None


class LegacyStrategyInfo(BaseModel):
    id: str
    name: str
    description: str


class SkillsResponse(BaseModel):
    skills: List[SkillInfo]
    default_skill_id: str = ""


class StrategiesResponse(BaseModel):
    strategies: List[LegacyStrategyInfo]
    default_strategy_id: str = ""


class AgentModelDeployment(BaseModel):
    deployment_id: str
    model: str
    provider: str
    source: str
    api_base: Optional[str] = None
    deployment_name: Optional[str] = None
    is_primary: bool = False
    is_fallback: bool = False


class AgentModelsResponse(BaseModel):
    models: List[AgentModelDeployment]


class AgentChatStatus(AgentBackendStatusResponse):
    mode: AgentMode
    cli_concurrency: int
    options: List[AgentBackendStatusResponse]
    debate_enabled: bool
    single_allowed: bool


@router.get("/models", response_model=AgentModelsResponse)
async def get_agent_models():
    """Get configured Agent model deployments for frontend selection."""
    config = get_config()
    from src.agent.agent_backend import AgentBackendConfigError, resolve_agent_backend_id

    try:
        if resolve_agent_backend_id(config) != "litellm":
            return AgentModelsResponse(models=[])
    except AgentBackendConfigError:
        return AgentModelsResponse(models=[])
    return AgentModelsResponse(
        models=[AgentModelDeployment(**item) for item in list_agent_model_deployments(config)]
    )


@router.get("/status", response_model=Union[AgentChatStatus, AgentBackendStatusResponse])
async def get_agent_status(include_options: bool = False):
    """Return the current effective Chat backend status for the Chat page."""
    config = get_config()
    if include_options:
        return await asyncio.to_thread(_chat_options, config)
    return _agent_status_response(await asyncio.to_thread(_get_agent_chat_status, config))


def _chat_mode(config) -> str:
    if getattr(config, "agent_arch", "single") != "multi":
        return "single"
    return getattr(config, "agent_orchestrator_mode", "standard")


def _single_allowed(config) -> bool:
    return _chat_mode(config) == "single" or not getattr(config, "agent_role_policy", "")


def _chat_options(config):
    """No executable is launched, even when listing the whole catalog."""
    status = _agent_status_response(_get_agent_chat_status(config))
    options = []
    for key in ("litellm", *EXTERNAL_AGENT_NAMES):
        candidate = copy(config)
        candidate.agent_backend = key
        options.append(_agent_status_response(_get_agent_chat_status(candidate)))
    return AgentChatStatus(
        **status.model_dump(), options=options, mode=_chat_mode(config),
        cli_concurrency=effective_local_cli_concurrency(config),
        debate_enabled=getattr(config, "agent_debate_enabled", False),
        single_allowed=_single_allowed(config),
    )


def _agent_status_response(payload: Dict[str, Any]) -> AgentBackendStatusResponse:
    return AgentBackendStatusResponse(
        backend=payload["backend"],
        available=payload["available"],
        experimental=payload["experimental"],
        version=payload.get("version"),
        error_code=payload.get("error_code"),
        message=payload.get("message"),
    )


def _build_skills_response(config) -> SkillsResponse:
    from src.agent.factory import get_skill_manager
    from src.agent.skills.base import Skill
    from src.agent.skills.defaults import get_primary_default_skill_id

    skill_manager = get_skill_manager(config)
    available_skills = sorted(
        [
            skill
            for skill in skill_manager.list_skills()
            if getattr(skill, "user_invocable", True)
        ],
        key=lambda skill: (
            int(getattr(skill, "default_priority", 100)),
            skill.display_name,
            skill.name,
        ),
    )
    skills = [
        SkillInfo(
            id=skill.name,
            name=skill.display_name,
            description=skill.description,
            category=getattr(skill, "category", None) or None,
            revision=skill.revision() if isinstance(skill, Skill) and skill.method_version else None,
        )
        for skill in available_skills
    ]
    return SkillsResponse(
        skills=skills,
        default_skill_id=get_primary_default_skill_id(available_skills),
    )


@router.get("/skills", response_model=SkillsResponse)
async def get_skills():
    """
    Get available agent strategy skills.
    """
    return _build_skills_response(get_config())


@router.get("/strategies", response_model=StrategiesResponse, include_in_schema=False)
async def get_strategies():
    """Compatibility alias for legacy clients."""
    payload = _build_skills_response(get_config())
    return StrategiesResponse(
        strategies=[
            LegacyStrategyInfo(id=skill.id, name=skill.name, description=skill.description)
            for skill in payload.skills
        ],
        default_strategy_id=payload.default_skill_id,
    )


def _run_agent_worker(operation, cancellation: StockCancellationToken, trace_id: Optional[str] = None):
    """Bind one worker only, including when a stream resumes in a different task."""
    previous = set_current_stock_cancellation(cancellation)
    diagnostic = None
    try:
        raise_if_stock_cancelled()
        if trace_id:
            diagnostic = activate_run_diagnostic_context(trace_id=trace_id, scope="chat")
        return operation()
    finally:
        reset_run_diagnostic_context(diagnostic)
        set_current_stock_cancellation(previous)


@router.post("/chat", response_model=ChatResponse)
async def agent_chat(
    request: ChatRequest,
    session_service: AgentChatSessionService = Depends(get_agent_chat_session_service),
    http_request: Request = None,
):
    """Chat with the AI Agent without progress events."""
    config, backend_id = _resolve_chat_runtime(request)

    session_id = request.session_id or str(uuid.uuid4())
    trace_id = build_trace_id()

    def respond():
        executor, turn, accepted, clarification = _prepare_chat_request(request, config, session_id, session_service)
        raise_if_stock_cancelled()
        start = time.monotonic()
        if clarification is not None:
            result = _clarification_result(session_service, accepted, clarification, backend_id)
        else:
            result = executor.execute_turn(turn)

        return ChatResponse(
            success=result.success,
            content=result.content,
            session_id=session_id,
            trace_id=trace_id,
            error=result.error,
            backend=backend_id,
            mode=_chat_mode(config),
            role_backends=request.role_backends,
            error_code=getattr(result, "error_code", None),
            **_execution_metrics(result, start),
            **_accepted_state_payload(accepted),
        )

    try:
        return await _run_agent_request(respond, http_request, trace_id=trace_id)
    except ChatSessionStateConflict as exc:
        raise HTTPException(status_code=409, detail={"error": exc.code, "message": str(exc)}) from exc
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Agent chat API failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail=sanitize_chat_error(e, config)) from None


class SessionItem(BaseModel):
    session_id: str
    title: str
    message_count: int
    created_at: Optional[str] = None
    last_active: Optional[str] = None

class SessionsResponse(BaseModel):
    sessions: List[SessionItem]

class SessionMessagesResponse(BaseModel):
    session_id: str
    messages: List[Dict[str, Any]]
    session_state: SessionStateResponse
    active_stock_context: Optional[ActiveStockContextResponse]
    session_state_version: int
    session_generation: Optional[str]


@router.get("/chat/sessions", response_model=SessionsResponse)
async def list_chat_sessions(
    limit: int = 50,
    user_id: Optional[str] = None,
    session_service: AgentChatSessionService = Depends(get_agent_chat_session_service),
):
    """获取聊天会话列表

    Args:
        limit: Maximum number of sessions to return.
        user_id: Optional platform-prefixed user identifier for session
            isolation.  When provided, only sessions whose session_id
            starts with this prefix are returned.  The value must
            include the platform prefix, e.g. ``telegram_12345``,
            ``feishu_ou_abc``.
    """
    sessions = session_service.list_sessions(limit, user_id)
    return SessionsResponse(sessions=sessions)


@router.get("/chat/sessions/{session_id}", response_model=SessionMessagesResponse)
async def get_chat_session_messages(
    session_id: str,
    limit: int = 100,
    session_service: AgentChatSessionService = Depends(get_agent_chat_session_service),
):
    """获取单个会话的完整消息"""
    detail = session_service.get_session_detail(
        session_id,
        limit,
    )
    return SessionMessagesResponse(
        session_id=session_id,
        messages=detail.messages,
        **_public_chat_state(
            active_stock_context=detail.active_stock_context,
            session_state_version=detail.session_state_version,
            session_generation=detail.session_generation,
            selected_skill_ids=detail.selected_skill_ids,
        ),
    )


@router.delete("/chat/sessions/{session_id}")
async def delete_chat_session(
    session_id: str,
    session_service: AgentChatSessionService = Depends(get_agent_chat_session_service),
):
    """删除指定会话"""
    count = session_service.delete_session(session_id)
    return {"deleted": count}


class SendChatRequest(BaseModel):
    """Request body for sending chat content to notification channels."""

    content: str = Field(..., min_length=1, max_length=50000)
    title: Optional[str] = None


@router.post("/chat/send")
async def send_chat_to_notification(request: SendChatRequest):
    """
    Send chat session content to configured notification channels.
    Uses run_in_executor to avoid blocking the event loop.
    """
    from src.notification import NotificationService

    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(
        None,
        lambda: NotificationService().send_with_results(request.content),
    )
    if result.success:
        return {"success": True}
    if result.status == "no_channel":
        return {
            "success": False,
            "error": "no_channels",
            "message": "未配置通知渠道，请先在设置中配置",
        }
    if result.status == "noise_suppressed":
        return {
            "success": False,
            "error": "noise_suppressed",
            "message": result.message or "通知降噪规则已跳过本次发送。",
        }
    return {
        "success": False,
        "error": "all_failed",
        "message": "通知渠道发送失败，请查看服务日志后重试。",
    }


def _build_executor(config, skills: Optional[List[str]] = None):
    """Build and return the backend-neutral Chat executor (sync helper)."""
    from src.agent.factory import build_agent_chat_executor

    return build_agent_chat_executor(config, skills=skills)


def _get_agent_chat_status(config) -> Dict[str, Any]:
    from src.services.agent_backend_status_service import AgentBackendStatusService

    return AgentBackendStatusService(config=config).get_status()


def _select_agent_chat_backend(config) -> str:
    """Select the runtime backend without repeating the compatibility probe."""
    from src.services.agent_backend_status_service import evaluate_agent_backend_config

    evaluation = evaluate_agent_backend_config(config)
    if not evaluation["available"]:
        raise HTTPException(
            status_code=400,
            detail={
                "error": evaluation["error_code"],
                "message": evaluation["message"],
            },
        )
    return evaluation["backend"]


def _resolve_chat_runtime(request: ChatRequest):
    """Resolve all choices before accepting a turn. Never mutate the shared Config."""
    config = get_config()
    if request.mode == "single" and not _single_allowed(config):
        raise HTTPException(status_code=400, detail={
            "error": "role_policy_required", "message": "Server role policy requires multi-agent analysis",
        })
    if request.mode or request.backend or request.role_backends:
        config = copy(config)
        if request.backend:
            config.agent_backend = request.backend
        if request.mode:
            config.agent_arch = "single" if request.mode == "single" else "multi"
            if request.mode != "single":
                config.agent_orchestrator_mode = request.mode
        config.agent_role_backends = dict(request.role_backends)
    backend = _select_agent_chat_backend(config)
    mode = _chat_mode(config)
    if mode == "single" and not request.role_backends:
        return config, backend
    roles = set() if mode == "single" else {"technical", "decision"}
    if mode in {"standard", "full", "specialist"}:
        roles.add("intel")
    if mode in {"full", "specialist"} or (roles and getattr(config, "agent_debate_enabled", False)):
        roles.add("risk")
    if mode == "specialist":
        roles.add("specialist")
    if request.role_backends.keys() - roles:
        raise HTTPException(status_code=422, detail={"error": "inactive_role", "message": "Role is not active in this mode"})
    for key in set(request.role_backends.values()) - {backend}:
        candidate = copy(config)
        candidate.agent_backend = key
        _select_agent_chat_backend(candidate)
    from src.agent.role_policy import parse_role_policy
    try:
        policy = parse_role_policy(config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": "invalid_role_policy", "message": str(exc)}) from exc
    if policy and any(rule.model and request.role_backends.get(name, backend) != "litellm"
                      for name, rule in policy.roles.items() if name in roles):
        raise HTTPException(status_code=400, detail={
            "error": "role_model_pinned", "message": "Server role policy requires a specific model for this role",
        })
    return config, backend


async def _run_research_in_background(
    agent,
    question: str,
    context: Optional[Dict[str, Any]],
    *,
    timeout: int,
    http_request: Optional[Request] = None,
):
    """Run deep research off the event loop with an internal overall timeout."""
    return await _run_agent_request(
        partial(agent.research, question, context, timeout_seconds=timeout), http_request,
    )


async def _run_agent_request(operation, http_request: Optional[Request], *, trace_id: Optional[str] = None):
    """Run a non-streaming POST and stop the worker on disconnect."""
    # asyncio.to_thread copies the context but cannot stop its thread when
    # the awaiting request is cancelled. Stop before the next model or tool.
    cancellation = StockCancellationToken()
    worker = asyncio.create_task(asyncio.to_thread(_run_agent_worker, operation, cancellation, trace_id))
    # FastAPI has already consumed the complete JSON body. A normal POST,
    # unlike a streaming response, does not monitor the next ASGI event.
    disconnect = asyncio.create_task(http_request.receive()) if http_request is not None else None
    try:
        if disconnect is not None:
            done, _ = await asyncio.wait((worker, disconnect), return_when=asyncio.FIRST_COMPLETED)
            if disconnect in done and disconnect.result()["type"] == "http.disconnect":
                raise HTTPException(status_code=499, detail="Client disconnected")
        return await worker
    finally:
        if disconnect is not None:
            disconnect.cancel()
        if not worker.done() or worker.cancelled():
            cancellation.request_cancel()
            worker.cancel()
            await asyncio.to_thread(cancellation.cancel)
        if disconnect is not None:
            await asyncio.gather(disconnect, worker, return_exceptions=True)


# ============================================================
# Deep research endpoint
# ============================================================

class ResearchRequest(BaseModel):
    question: str
    stock_code: Optional[str] = None

class ResearchResponse(BaseModel):
    success: bool
    content: str
    sources: List[str] = Field(default_factory=list)
    token_usage: int = 0
    error: Optional[str] = None
    trace_id: Optional[str] = Field(default=None, description="Server-generated ID for usage reconciliation")


@router.post("/research", response_model=ResearchResponse)
async def agent_research(request: ResearchRequest, http_request: Request = None):
    """Run a deep-research query via the ResearchAgent.

    Similar to the ``/research`` bot command but exposed as a REST endpoint.
    """
    config = get_config()
    if not config.is_agent_available():
        raise HTTPException(status_code=400, detail="Agent mode is not enabled")

    question = request.question
    context: Optional[Dict[str, Any]] = None
    if request.stock_code:
        question = f"[Stock: {request.stock_code}] {question}"
        context = {"stock_code": request.stock_code}

    try:
        from src.agent.research import ResearchAgent
        from src.agent.factory import get_tool_registry
        from src.agent.llm_adapter import LLMToolAdapter

        registry = get_tool_registry()
        llm_adapter = LLMToolAdapter(config)
        budget = getattr(config, "agent_deep_research_budget", 30000)

        agent = ResearchAgent(
            tool_registry=registry,
            llm_adapter=llm_adapter,
            token_budget=budget,
        )

        research_timeout = getattr(config, "agent_deep_research_timeout", 180)

        result = await _run_research_in_background(
            agent,
            question,
            context,
            timeout=research_timeout,
            http_request=http_request,
        )
        if getattr(result, "timed_out", False):
            logger.warning("Agent research API timed out")
            return ResearchResponse(
                success=False,
                content="",
                sources=[],
                token_usage=result.total_tokens,
                error=result.error or "Deep research timed out",
                trace_id=getattr(result, "trace_id", None),
            )

        return ResearchResponse(
            success=result.success,
            content=result.report,
            sources=[f"Sub-question {i+1}: {q}" for i, q in enumerate(result.sub_questions)] if result.success else [],
            token_usage=result.total_tokens,
            error=result.error if not result.success else None,
            trace_id=getattr(result, "trace_id", None),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Agent research API failed (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Deep research failed") from None


@router.post(
    "/chat/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
async def agent_chat_stream(
    request: ChatRequest,
    session_service: AgentChatSessionService = Depends(get_agent_chat_session_service),
    http_request: Request = None,
):
    """
    Chat with the AI Agent, streaming progress via SSE.
    Each SSE event is a JSON object with a 'type' field.
    The accepted and terminal events share a server-generated trace_id for usage.
    Close the connection to stop further work when can_stop is true.
      - accepted: user turn saved, includes request_id, session state and can_stop
      - thinking: AI is deciding next action
      - stage_start: an agent or orchestrator stage has begun
      - stage_done: an agent or orchestrator stage finished
      - tool_start: a tool call has begun
      - tool_done: a tool call finished
      - generating: final answer being generated
      - pipeline_timeout: analysis stopped because the stage/pipeline budget expired
      - pipeline_budget_skipped: analysis stopped before an unstarted stage
        because the remaining budget was too low for useful work
      - done: analysis complete, contains 'content' and 'success'
      - error: error occurred, contains 'message'
    """
    config, backend_id = _resolve_chat_runtime(request)

    session_id = request.session_id or str(uuid.uuid4())
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    request_id = request.request_id or str(uuid.uuid4())
    trace_id = build_trace_id()
    cancellation = StockCancellationToken()

    def publish(event: dict):
        if not cancellation.is_cancelled() and not loop.is_closed():
            loop.call_soon_threadsafe(queue.put_nowait, event)

    def progress_callback(event: dict):
        # Enrich tool events with display names
        if event.get("type") in ("tool_start", "tool_done"):
            tool = event.get("tool", "")
            event["display_name"] = TOOL_DISPLAY_NAMES.get(tool, tool)
        publish(event)

    def run_sync(executor, turn):
        start = time.monotonic()
        try:
            result = executor.execute_turn(turn, progress_callback=progress_callback)
            event = {
                "type": "done",
                "success": result.success,
                "content": result.content,
                "error": result.error,
                "total_steps": result.total_steps,
                **_execution_metrics(result, start),
                "session_id": session_id,
            }
            event.update({
                "backend": getattr(result, "backend", "") or backend_id,
                "error_code": getattr(result, "error_code", None),
                "request_id": request_id,
                "trace_id": trace_id,
            })
            publish(event)
        except Exception as exc:
            if cancellation.is_cancelled():
                return
            logger.error("Agent stream error (%s)", type(exc).__name__)
            event = {
                "type": "error",
                "message": sanitize_chat_error(exc, config),
                "error_code": getattr(exc, "code", "unknown_backend_error"),
                "backend": backend_id,
                "request_id": request_id,
                "trace_id": trace_id,
                "session_id": session_id,
            }
            publish(event)

    async def watch_disconnect():
        # ASGI 2.4 streaming responses rely on send() raising once disconnected.
        # During a long model turn there may be no send until after tool dispatch.
        while True:
            if (await http_request.receive())["type"] == "http.disconnect":
                cancellation.request_cancel()
                queue.put_nowait(None)
                return

    async def event_generator():
        fut = None
        disconnect = None
        finished = False
        if http_request is not None:
            spec = http_request.scope.get("asgi", {}).get("spec_version", "2.0")
            # Older ASGI versions already have a StreamingResponse receive loop.
            if tuple(map(int, spec.split("."))) >= (2, 4):
                disconnect = asyncio.create_task(watch_disconnect())
        try:
            try:
                executor, turn, accepted, clarification = await asyncio.to_thread(
                    _run_agent_worker, partial(_prepare_chat_request, request, config, session_id, session_service),
                    cancellation, trace_id,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if cancellation.is_cancelled():
                    return
                logger.error("Agent request preparation failed (%s)", type(exc).__name__)
                event = {
                    "type": "error",
                    "message": str(exc) if isinstance(exc, ChatSessionStateConflict) else "Agent request was not accepted",
                    "error_code": exc.code if isinstance(exc, ChatSessionStateConflict) else "request_not_accepted",
                    "backend": backend_id,
                    "request_id": request_id,
                    "trace_id": trace_id,
                    "session_id": session_id,
                }
                yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                return

            if cancellation.is_cancelled():
                return
            accepted_event = {
                "type": "accepted",
                "can_stop": clarification is None,
                "backend": backend_id,
                "mode": _chat_mode(config),
                "role_backends": request.role_backends,
                "request_id": request_id,
                "trace_id": trace_id,
                "session_id": session_id,
                **_accepted_state_payload(accepted),
            }
            yield "data: " + json.dumps(accepted_event, ensure_ascii=False) + "\n\n"

            # Backend execution starts only after the accepted event has been
            # yielded, so Web state and server persistence share one commit point.
            if cancellation.is_cancelled():
                return
            if clarification is not None:
                result = await asyncio.to_thread(
                    _run_agent_worker, partial(_clarification_result, session_service, accepted, clarification, backend_id),
                    cancellation, trace_id,
                )
                event = {"type": "done", "success": result.success, "content": result.content,
                         "error": None, "total_steps": 0, "session_id": session_id,
                         "duration_ms": 0, "reused_reads": 0,
                         "backend": backend_id, "request_id": request_id, "trace_id": trace_id, "error_code": None}
                finished = True
                yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                return
            fut = loop.run_in_executor(None, _run_agent_worker, partial(run_sync, executor, turn), cancellation, trace_id)
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=300.0)
                except asyncio.TimeoutError:
                    cancellation.request_cancel()
                    event = {"type": "error", "message": "分析超时", "error_code": "timeout",
                             "request_id": request_id, "session_id": session_id, "trace_id": trace_id}
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                    break
                if event is None or cancellation.is_cancelled():
                    break
                finished = event.get("type") in ("done", "error")
                yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                if finished:
                    break
        finally:
            if disconnect is not None:
                disconnect.cancel()
            if not finished:
                # Cancelling an asyncio Future alone would leave the worker
                # free to call a fallback model or dispatch another tool.
                cancellation.request_cancel()
                if fut is not None:
                    fut.cancel()
                await loop.run_in_executor(None, cancellation.cancel)
            if disconnect is not None:
                await asyncio.gather(disconnect, return_exceptions=True)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
