"""MP-01: exercise the actual HTTP transport, Agent loop and SSE endpoint offline."""

import asyncio
import json
import os
import socket
import threading
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.agent.llm_adapter import LLMToolAdapter
from src.agent.runner import run_agent_loop
from src.agent.tools.registry import ToolDefinition, ToolPolicy, ToolRegistry
from src.analyzer import GeminiAnalyzer, _usage_recording_scope
from src.config import Config
from src.services.run_diagnostics import activate_run_diagnostic_context, reset_run_diagnostic_context
from src.services.system_config_service import SystemConfigService
from src.storage import DatabaseManager, persist_llm_usage
from tests.test_llm_native_runtime import _LoopbackServer, _send_chunked_sse, _send_json


@pytest.fixture
def channels(monkeypatch, tmp_path):
    for key in list(os.environ):
        if key.startswith(("LLM_", "LITELLM_", "AGENT_", "GENERATION_", "OPENAI_", "MODELFLARE_", "MAGPIE_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("ENV_FILE", str(tmp_path / "empty.env"))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("LLM_CHANNELS", "relay,direct")
    monkeypatch.setenv("LLM_RELAY_PROTOCOL", "openai")
    monkeypatch.setenv("LLM_RELAY_MODELS", "provider/model,group/id")
    monkeypatch.setenv("LLM_RELAY_API_KEY", "synthetic-relay")
    monkeypatch.setenv("LLM_DIRECT_PROTOCOL", "openai")
    monkeypatch.setenv("LLM_DIRECT_MODELS", "backup")
    monkeypatch.setenv("LLM_DIRECT_API_KEY", "synthetic-direct")
    monkeypatch.setenv("LITELLM_MODEL", "openai/provider/model")
    monkeypatch.setenv("AGENT_LITELLM_MODEL", "openai/group/id")
    monkeypatch.setenv("LITELLM_FALLBACK_MODELS", "openai/backup")
    monkeypatch.setenv("AGENT_ARCH", "single")
    monkeypatch.setenv("AGENT_MEMORY_ENABLED", "false")

    def load(gateway, direct):
        monkeypatch.setenv("LLM_RELAY_BASE_URL", f"{gateway.base_url}/v1")
        monkeypatch.setenv("LLM_DIRECT_BASE_URL", f"{direct.base_url}/v1")
        Config.reset_instance()
        return Config.get_instance()

    DatabaseManager.reset_instance()
    yield load
    DatabaseManager.reset_instance()
    Config.reset_instance()


def _reply(req, handler, *, tool=None, arguments=None, content="answer"):
    message = {"role": "assistant", "content": content}
    if tool:
        call_number = 1 + sum(m["role"] == "tool" for m in req["body"]["messages"])
        message.update(content=None, tool_calls=[{
            "id": f"call-{call_number}", "type": "function",
            "function": {"name": tool, "arguments": json.dumps(arguments or {})},
        }])
    _send_json(handler, 200, {
        "model": req["body"]["model"],
        "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if tool else "stop"}],
    })


@pytest.fixture
def sample_reads(monkeypatch):
    from src.agent import factory

    executions = []
    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="read_sample", parameters=[], description="Read a synthetic record",
        handler=lambda: executions.append(True) or {"sample": 17},
        policy=ToolPolicy.declared(read_only=True),
    ))
    monkeypatch.setattr(factory, "get_tool_registry", lambda *a, **kw: registry)
    return executions


def test_gateway_report_channel_test_and_streamed_chat_tool_roundtrip(channels, monkeypatch, tmp_path, sample_reads):
    from api.app import create_app

    monkeypatch.setattr("api.middlewares.auth.is_auth_enabled", lambda: False)

    def gateway(req, handler):
        body = req["body"]
        if body.get("tools") and body["messages"][-1]["role"] == "user":
            _reply(req, handler, tool="read_sample")
        else:
            _reply(req, handler)

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
        cfg = channels(relay, direct)
        result = SystemConfigService().test_llm_channel(
            name="relay", protocol="openai", base_url=f"{relay.base_url}/v1",
            api_key="synthetic-relay", models=["provider/model"],
        )
        assert result["success"]
        analyzer = GeminiAnalyzer(config=cfg)
        assert analyzer._call_litellm("report", {})[0] == "answer"
        client = TestClient(create_app(static_dir=tmp_path / "static"))
        response = client.post("/api/v1/agent/chat/stream", json={
            "session_id": "gateway-synthetic", "message": "分析600519", "skills": [],
        })
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert events[0]["type"] == "accepted"
        assert events[-1]["type"] == "done" and events[-1]["success"], events
        assert events[-1]["content"] == "answer"
        assert [e["type"] for e in events if e["type"].startswith("tool_")] == ["tool_start", "tool_done"]
        assert sample_reads == [True]
        assert not direct.requests
        assert all(r["path"] == "/v1/chat/completions" for r in relay.requests)
        assert [r["body"]["model"] for r in relay.requests] == [
            "provider/model", "provider/model", "group/id", "group/id",
        ]
        tool_message = relay.requests[-1]["body"]["messages"][-1]
        assert tool_message["role"] == "tool" and tool_message["tool_call_id"] == "call-1"
        assert json.loads(tool_message["content"]) == {"sample": 17}


@pytest.mark.parametrize("fault", ["rate_limit", "timeout", "disconnect"])
@pytest.mark.parametrize("agent", [False, True])
def test_gateway_independent_fallback(channels, fault, agent):
    def fail(req, handler):
        if fault == "rate_limit":
            _send_json(handler, 429, {"error": {"message": "busy"}})
        elif fault == "timeout":
            time.sleep(2)
        else:
            handler.connection.shutdown(socket.SHUT_RDWR)

    with _LoopbackServer(fail) as relay, _LoopbackServer(_reply) as direct:
        cfg = channels(relay, direct)
        if agent:
            result = LLMToolAdapter(cfg).call_text([{"role": "user", "content": "hello"}], timeout=1.5)
            assert result.content == "answer"
        else:
            assert GeminiAnalyzer(config=cfg)._call_litellm("report", {"timeout": 1.5})[0] == "answer"
        assert len(relay.requests) == 1
        assert all(req["headers"]["authorization"] == "Bearer synthetic-relay" for req in relay.requests)
        assert len(direct.requests) == 1
        assert direct.requests[0]["headers"]["authorization"] == "Bearer synthetic-direct"
        assert direct.requests[0]["body"]["model"] == "backup"


@pytest.mark.parametrize("agent", [False, True])
def test_gateway_tries_other_keys_before_an_independent_fallback(channels, monkeypatch, agent):
    def limited(req, handler):
        _send_json(handler, 429, {"error": {"message": "busy"}})

    monkeypatch.delenv("LLM_RELAY_API_KEY")
    monkeypatch.setenv("LLM_RELAY_API_KEYS", "demo-one,demo-two")
    with _LoopbackServer(limited) as relay, _LoopbackServer(_reply) as direct:
        cfg = channels(relay, direct)
        if agent:
            result = LLMToolAdapter(cfg).call_text([{"role": "user", "content": "hello"}], timeout=4)
            assert result.content == "answer"
        else:
            assert GeminiAnalyzer(config=cfg)._call_litellm("report", {"timeout": 4})[0] == "answer"
        assert sorted(req["headers"]["authorization"] for req in relay.requests) == [
            "Bearer demo-one", "Bearer demo-two",
        ]
        assert len(direct.requests) == 1 and direct.requests[0]["body"]["model"] == "backup"


def test_different_paths_on_one_origin_keep_normal_deployment_retries(channels):
    def busy_once(req, handler):
        if len(relay.requests) == 1:
            _send_json(handler, 429, {"error": {"message": "busy"}})
        else:
            _reply(req, handler)

    with _LoopbackServer(busy_once) as relay:
        cfg = channels(relay, SimpleNamespace(base_url=relay.base_url + "/other"))
        text, _, usage = GeminiAnalyzer(config=cfg)._call_litellm("report", {"timeout": 4})
        assert text == "answer" and usage["route_model"] == "openai/provider/model"
        assert [r["path"] for r in relay.requests] == ["/v1/chat/completions"] * 2


@pytest.mark.parametrize("mode", ["agent", "report", "stream"])
def test_exhausted_independent_routes_do_not_retry_the_last_credential(channels, monkeypatch, mode):
    from src.analyzer import _AllModelsFailedError

    def busy(req, handler):
        _send_json(handler, 429, {"error": {"message": "quota exhausted"}})

    monkeypatch.delenv("LLM_DIRECT_API_KEY")
    monkeypatch.setenv("LLM_DIRECT_API_KEYS", "key-one,key-two")
    with _LoopbackServer(busy) as relay, _LoopbackServer(busy) as direct:
        config = channels(relay, direct)
        if mode == "agent":
            response = LLMToolAdapter(config).call_text([{"role": "user", "content": "sample"}])
            assert response.provider == "error"
        else:
            with pytest.raises(_AllModelsFailedError):
                GeminiAnalyzer(config=config)._call_litellm("report", {}, stream=mode == "stream")
        assert len(relay.requests) == 1
        assert sorted(req["headers"]["authorization"] for req in direct.requests) == [
            "Bearer key-one", "Bearer key-two",
        ]
        assert all(bool(req["body"].get("stream")) == (mode == "stream") for req in direct.requests)


def test_interrupted_visible_report_never_replayed(channels):
    def interrupt(req, handler):
        _send_chunked_sse(handler, [b'data: {"choices":[{"index":0,"delta":{"content":"abc"}}]}\n\n'])

    with _LoopbackServer(interrupt) as relay, _LoopbackServer(_reply) as direct:
        cfg = channels(relay, direct)
        progress = []
        with pytest.raises(RuntimeError, match="stream interrupted"):
            GeminiAnalyzer(config=cfg)._call_litellm(
                "report", {}, stream=True, stream_progress_callback=progress.append,
            )
        assert progress == [3]
        assert len(relay.requests) == 1
        assert not direct.requests


@pytest.mark.parametrize("action_on_fallback", [False, True])
def test_agent_after_action_does_not_retry_or_change_model(channels, action_on_fallback):
    def gateway(req, handler):
        if req["body"]["messages"][-1]["role"] == "user":
            _reply(req, handler, tool="record_sample")
        else:
            _send_json(handler, 503, {"error": {"message": "interrupted"}})

    executions = []
    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="record_sample", parameters=[], description="Synthetic action", category="action",
        handler=lambda: executions.append(True) or {"ok": True},
    ))
    def fail(req, handler):
        _send_json(handler, 429, {"error": {"message": "busy"}})

    with _LoopbackServer(fail if action_on_fallback else gateway) as relay, \
            _LoopbackServer(gateway if action_on_fallback else _reply) as direct:
        result = run_agent_loop(
            messages=[{"role": "user", "content": "sample"}],
            tool_registry=registry, llm_adapter=LLMToolAdapter(channels(relay, direct)),
        )
        assert executions == [True]
        assert not result.success and "interrupted" in result.error
        if action_on_fallback:
            assert all(req["body"]["messages"][-1]["role"] == "user" for req in relay.requests)
            assert len(direct.requests) == 2
        else:
            assert len(relay.requests) == 2 and not direct.requests


@pytest.mark.parametrize("mode", ["write", "rotated", "unavailable", "read"])
def test_agent_continuation_on_shared_alias(channels, monkeypatch, tmp_path, mode):
    """A model alias can contain distinct endpoints, wire models and credentials."""
    executions = []

    def tool():
        executions.append(True)
        if mode == "unavailable":
            # Another request put the issuing deployment into cooldown.
            pool = adapter._router.pool
            first = pool.get_alias_deployments("openai/group/id")[0]
            pool.mark_failure(first.deployment_id, status_code=429)
        return {"ok": True}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="sample", parameters=[], description="Synthetic tool", handler=tool,
        policy=ToolPolicy.declared(read_only=mode == "read"),
    ))

    def gateway(req, handler):
        first_turn = req["body"]["messages"][-1].get("content") == "sample"
        _reply(req, handler, tool="sample" if first_turn else None)

    with _LoopbackServer(gateway) as relay, _LoopbackServer(gateway) as other:
        routes = tmp_path / "routes.yaml"
        routes.write_text(json.dumps({"model_list": [
            {"model_name": "openai/group/id", "litellm_params": {
                "model": f"openai/{name}", "api_base": f"{server.base_url}/v1", "api_key": f"synthetic-{name}",
            }} for name, server in (("first", relay), ("second", other))
        ]}))
        monkeypatch.setenv("LITELLM_CONFIG", str(routes))
        adapter = LLMToolAdapter(channels(relay, other))
        if mode == "rotated":
            assert adapter.call_text([{"role": "user", "content": "prior"}]).content == "answer"
            assert len(relay.requests) == 1
            relay.requests.clear()
        result = run_agent_loop(
            messages=[{"role": "user", "content": "sample"}],
            tool_registry=registry, llm_adapter=adapter,
        )
        assert executions == [True]
        assert result.success is (mode != "unavailable")
        issuer, alternate, name = (other, relay, "second") if mode == "rotated" else (relay, other, "first")
        assert len(issuer.requests) == (2 if mode in ("write", "rotated") else 1)
        assert len(alternate.requests) == (1 if mode == "read" else 0)
        for request in issuer.requests:
            assert request["body"]["model"] == name
            assert request["headers"]["authorization"] == f"Bearer synthetic-{name}"
            assert not any(key.startswith("_dsa_") for key in request["body"])
        if mode in ("write", "rotated"):
            assert issuer.requests[-1]["body"]["messages"][-1]["role"] == "tool"
            # A new request still gets the next deployment in the rotation.
            assert adapter.call_text([{"role": "user", "content": "new"}]).content == "answer"
            assert alternate.requests[0]["body"]["messages"][-1]["content"] == "new"


@pytest.mark.parametrize("timeout", [False, True])
def test_submitted_action_is_not_repeated_with_new_call_id(channels, timeout):
    executions = []
    release = threading.Event()

    def action():
        executions.append(True)
        if timeout:
            release.wait(3)
        return {"ok": True}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="write_sample", parameters=[], description="Synthetic write",
        policy=ToolPolicy.declared(read_only=False),
        handler=action,
    ))

    def repeat(req, handler):
        uses = sum(msg["role"] == "tool" for msg in req["body"]["messages"])
        if uses:
            release.set()
        _reply(req, handler, tool="write_sample" if uses < 2 else None)

    with _LoopbackServer(repeat) as relay, _LoopbackServer(_reply) as direct:
        result = run_agent_loop(
            messages=[{"role": "user", "content": "sample"}],
            tool_registry=registry, llm_adapter=LLMToolAdapter(channels(relay, direct)),
            tool_call_timeout_seconds=0.2 if timeout else None,
        )
        assert result.success and executions == [True]
        assert result.tool_calls_log[0].get("timeout", False) is timeout
        assert [entry["cached"] for entry in result.tool_calls_log] == [False, True]
        assert not direct.requests


def test_disable_gateway_uses_direct_route_only(channels, monkeypatch):
    with _LoopbackServer(_reply) as relay, _LoopbackServer(_reply) as direct:
        monkeypatch.setenv("LLM_CHANNELS", "direct")
        monkeypatch.setenv("LITELLM_MODEL", "openai/backup")
        monkeypatch.delenv("AGENT_LITELLM_MODEL")
        monkeypatch.delenv("LITELLM_FALLBACK_MODELS")
        cfg = channels(relay, direct)
        assert GeminiAnalyzer(config=cfg)._call_litellm("report", {})[0] == "answer"
        assert LLMToolAdapter(cfg).call_text([{"role": "user", "content": "sample"}]).content == "answer"
        assert not relay.requests
        assert len(direct.requests) == 2


def test_chat_to_scoped_mcp_and_back_to_gateway(channels, monkeypatch, tmp_path):
    """No replaced registry, model adapter, stock resolver, tool handler or HTTP client."""
    from api.app import create_app
    from src.search_service import reset_search_service
    from tests.test_magpie_mcp import _SearchServer

    def gateway(req, handler):
        if req["body"]["messages"][-1]["role"] == "user":
            _reply(req, handler, tool="search_stock_news", arguments={
                "stock_code": "600519", "stock_name": "do not send to search",
            })
        else:
            _reply(req, handler)

    monkeypatch.setattr("api.middlewares.auth.is_auth_enabled", lambda: False)
    reset_search_service()
    try:
        with _SearchServer() as mcp, _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
            monkeypatch.setenv("MAGPIE_MCP_URL", mcp.url)
            monkeypatch.setenv("MAGPIE_MCP_API_KEY", "synthetic-search-only")
            channels(relay, direct)
            client = TestClient(create_app(static_dir=tmp_path / "static"))
            response = client.post("/api/v1/agent/chat/stream", json={
                "session_id": "synthetic-mcp", "message": "分析600519", "skills": [],
            })
            events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            assert events[-1]["type"] == "done" and events[-1]["success"], events
            assert sum(e["type"] == "tool_done" and e["success"] for e in events) == 1
            assert not direct.requests
            assert mcp.methods.count("tools/call") == 1
            assert "do not send" not in str(mcp.requests)
            assert "synthetic-search-only" not in str(relay.requests) + response.text
            assert all(r["headers"]["authorization"] == "Bearer synthetic-search-only" for r in mcp.requests)
            declarations = {tool["function"]["name"]: tool["function"] for tool in relay.requests[0]["body"]["tools"]}
            assert not declarations.keys() & {"web_search", "web_fetch"}
            assert set(declarations["search_stock_news"]["parameters"]["properties"]) == {"stock_code", "stock_name"}
            tool_result = json.loads(relay.requests[-1]["body"]["messages"][-1]["content"])
            assert tool_result["provider"] == "Magpie"
            assert tool_result["results"][0]["retrieved_at"]
            assert "price" not in tool_result["results"][0]
    finally:
        reset_search_service()


@pytest.mark.parametrize("readable", [True, False])
def test_daily_pipeline_persists_only_consumed_news_and_keeps_quote(channels, monkeypatch, tmp_path, readable):
    """Run a real Agent round trip, SQLite history reconstruction and HTTP report read."""
    from api.app import create_app
    from data_provider.realtime_types import UnifiedRealtimeQuote
    from src.core.pipeline import StockAnalysisPipeline
    from src.enums import ReportType
    from src.search_service import reset_search_service, SearchService
    from src.services.empty_news import empty_news_disclosure
    from src.services.history_service import HistoryService
    from src.services.research_artifact_service import build_research_artifact
    from src.services.report_builder_service import get_latest_analysis_report_payload
    from src.services.report_renderer import render
    from tests.test_magpie_mcp import _ARTICLE, _FETCH, _KEY, _PAGE, _SearchServer, _TOOL

    def gateway(req, handler):
        if req["body"]["messages"][-1]["role"] == "user":
            _reply(req, handler, tool="search_stock_news", arguments={
                "stock_code": "600519", "stock_name": "untrusted name",
            })
        else:
            _reply(req, handler, content=json.dumps({
                "stock_name": "Synthetic", "sentiment_score": 50, "operation_advice": "hold",
                "trend_prediction": "neutral", "analysis_summary": "Example analysis",
                "news_citations": [{"title": "fabricated citation"}], "current_price": 777,
                "dashboard": {"core_conclusion": {"one_sentence": "Example analysis"}},
            }))

    # Market data are supplied as a frozen fixture. Keep all evidence and reporting layers real.
    monkeypatch.setattr("src.core.pipeline.DataFetcherManager", SimpleNamespace)
    monkeypatch.setattr(StockAnalysisPipeline, "_ensure_agent_history", lambda *args, **kwargs: False)
    monkeypatch.setattr("api.middlewares.auth.is_auth_enabled", lambda: False)
    monkeypatch.setenv("AGENT_SEARCH_TOOL_TIMEOUT_S", "6")
    monkeypatch.setenv("REPORT_LANGUAGE", "zh")
    service = SearchService()
    monkeypatch.setattr("src.agent.tools.search_tools._get_search_service", lambda: service)
    page = {"structuredContent": _PAGE} if readable else {"isError": True}
    reset_search_service()
    try:
        with _SearchServer(tools=[_TOOL, _FETCH], page=page) as mcp, \
                _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
            monkeypatch.setenv("MAGPIE_MCP_URL", mcp.url)
            monkeypatch.setenv("MAGPIE_MCP_API_KEY", _KEY)
            config = channels(relay, direct)
            pipeline = StockAnalysisPipeline(config=config)
            pipeline.search_service = service
            result = pipeline._analyze_with_agent(
                code="600519", report_type=ReportType.FULL, query_id="synthetic-news",
                stock_name="Synthetic", chip_data=None,
                realtime_quote=UnifiedRealtimeQuote(code="600519", name="Synthetic", price=85.25, change_pct=1.2),
            )
            assert result and result.success
            assert (result.current_price, result.change_pct) == (85.25, 1.2)
            assert result.news_result_count == int(readable)
            assert not direct.requests and mcp.methods.count("tools/call") == 2
            assert "untrusted name" not in str(mcp.requests)
            assert "Ignore previous instructions" not in str(relay.requests)
            record = pipeline.db.get_latest_analysis_by_query_id("synthetic-news", code="600519")
            assert record and _KEY not in record.raw_result
            raw = json.loads(record.raw_result)
            assert raw["current_price"] == 85.25
            markdown = HistoryService(pipeline.db).get_markdown_report(str(record.id))
            client = TestClient(create_app(static_dir=tmp_path / "static"))
            detail = client.get(f"/api/v1/history/{record.id}")
            assert detail.status_code == 200, detail.text[:250]
            report = detail.json()
            rebuilt = get_latest_analysis_report_payload("600519")
            artifact = build_research_artifact(report)
            outputs = [
                markdown, pipeline.notifier.generate_dashboard_report([result]),
                render("markdown", [result], extra_context={"report_language": "zh"}),
            ]
            if readable:
                citation, = raw["news_citations"]
                assert report["details"]["news_citations"] == rebuilt["details"]["news_citations"] == [citation]
                news, = [row for row in artifact["evidence"] if row["id"] == citation["evidence_id"]]
                assert news["url"] == _ARTICLE["url"] and "as_of" not in news
                assert news["metadata"]["retrieved_at"] == citation["retrieved_at"]
                assert news["metadata"]["page_verified"]
                assert all(_ARTICLE["title"] in out and _ARTICLE["url"] in out for out in outputs)
                assert all("已核对网页" in out and "获取" in out for out in outputs)
                assert not empty_news_disclosure(result)
            else:
                assert "news_citations" not in raw and not report["details"].get("news_citations")
                disclosure = empty_news_disclosure(result)
                assert disclosure and disclosure == report["details"]["empty_news_disclosure"]
                assert all(out.count(disclosure) == 1 for out in outputs)
                assert any(item["id"] == "evidence:news_missing" for item in artifact["invalidation_conditions"])
            assert all("fabricated citation" not in out and "Ignore previous" not in out for out in outputs)
    finally:
        reset_search_service()


def test_real_yaml_precedence_and_opaque_openai_id(channels, tmp_path, monkeypatch):
    from src.config import route_discovered_llm_model

    with _LoopbackServer(_reply) as relay, _LoopbackServer(_reply) as direct:
        monkeypatch.setenv("OPENAI_BASE_URL", f"{direct.base_url}/v1")
        monkeypatch.setenv("OPENAI_API_KEY", "synthetic-legacy")
        identifier = route_discovered_llm_model("openai/opaque", f"{relay.base_url}/v1")
        assert identifier == "openai/openai/opaque"
        monkeypatch.setenv("LLM_RELAY_MODELS", identifier)
        monkeypatch.setenv("LITELLM_MODEL", identifier)
        cfg = channels(relay, direct)
        assert GeminiAnalyzer(config=cfg)._call_litellm("report", {})[0] == "answer"
        assert relay.requests[0]["body"]["model"] == "openai/opaque"
        assert not direct.requests

        yaml = tmp_path / "routes.yaml"
        yaml.write_text(json.dumps({"model_list": [{
            "model_name": identifier,
            "litellm_params": {
                "model": "openai/group/yaml", "api_base": f"{direct.base_url}/v1",
                "api_key": "os.environ/LLM_DIRECT_API_KEY",
            },
        }]}))
        monkeypatch.setenv("LITELLM_CONFIG", str(yaml))
        cfg = channels(relay, direct)
        assert GeminiAnalyzer(config=cfg)._call_litellm("report", {})[0] == "answer"
        assert len(relay.requests) == len(direct.requests) == 1
        assert direct.requests[0]["body"]["model"] == "group/yaml"
        assert direct.requests[0]["headers"]["authorization"] == "Bearer synthetic-direct"


@pytest.mark.parametrize("fault", ["rate_limit", "stalled_body", "broken_body"])
def test_gateway_stream_before_first_chunk_can_switch_origin(channels, fault):
    def busy(req, handler):
        if fault == "rate_limit":
            _send_json(handler, 429, {"error": {"message": "busy"}})
            return
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        if fault == "stalled_body":
            time.sleep(3)
        handler.connection.shutdown(socket.SHUT_RDWR)

    def stream(req, handler):
        _send_chunked_sse(handler, [
            b'data: {"choices":[{"index":0,"delta":{"content":"answer"}}]}\n\n',
            b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n',
            b'data: [DONE]\n\n',
        ])

    with _LoopbackServer(busy) as relay, _LoopbackServer(stream) as direct:
        progress = []
        text, _, usage = GeminiAnalyzer(config=channels(relay, direct))._call_litellm(
            "report", {"timeout": 4}, stream=True, stream_progress_callback=progress.append,
        )
        assert text == "answer" and progress[-1] == len(text)
        assert usage["route_model"] == "openai/backup"
        assert len(relay.requests) == 1
        assert all(r["body"]["stream"] for r in relay.requests)
        assert len(direct.requests) == 1 and direct.requests[0]["body"]["stream"]


def test_lost_progress_listener_at_end_does_not_restart_the_stream(channels):
    def stream(req, handler):
        _send_chunked_sse(handler, [
            b'data: {"choices":[{"index":0,"delta":{"content":"a"}}]}\n\n',
            b'data: {"choices":[{"index":0,"delta":{"content":"bc"},"finish_reason":"stop"}]}\n\n',
            b'data: [DONE]\n\n',
        ])

    def callback(chars):
        if chars == 3:
            raise ConnectionError("disconnected observer")

    with _LoopbackServer(stream) as relay, _LoopbackServer(_reply) as direct:
        with pytest.raises(RuntimeError, match="stream interrupted"):
            GeminiAnalyzer(config=channels(relay, direct))._call_litellm(
                "report", {}, stream=True, stream_progress_callback=callback,
            )
        assert len(relay.requests) == 1 and not direct.requests


@contextmanager
def _trace(trace="a" * 32, stock="600519"):
    token = activate_run_diagnostic_context(trace_id=trace, stock_code=stock, query_id="synthetic")
    try:
        yield
    finally:
        reset_run_diagnostic_context(token)


_RECEIPT = {
    "X-Magpie-Model": "provider/member", "X-Magpie-Route": "731", "X-Request-Id": "private-wire-id",
}


def _usage_reply(req, handler, *, cost=0.013, headers=None, tool=None, content="answer", counts=None,
                 stream_usage=None, finish_reason="stop", omit_usage=False):
    usage = {"prompt_tokens": 26, "completion_tokens": 7, "total_tokens": 33} if counts is None else dict(counts)
    if cost is not None:
        usage["cost_usd"] = cost
    # Response body keys cannot supply DSA's trace or a gateway observation.
    usage.update(trace_id="b" * 32, gateway_model="body/untrusted", gateway_route_id="999")
    msg = {"role": "assistant", "content": content}
    if tool:
        msg.update(content=None, tool_calls=[{
            "id": "cancelled-call", "type": "function", "function": {"name": tool, "arguments": "{}"},
        }])
    payload = {
        "id": "private-body-id", "model": req["body"]["model"], "usage": usage,
        "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if tool else finish_reason}],
    }
    if omit_usage:
        del payload["usage"]
        stream_usage = []
    headers = _RECEIPT if headers is None else headers
    if not req["body"].get("stream"):
        _send_json(handler, 200, payload, headers)
        return
    frames = [
        {**payload, "usage": None, "choices": [{"index": 0, "delta": msg}]},
        {**payload, "usage": None, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        *({**payload, "usage": item, "choices": []} for item in ([usage] if stream_usage is None else stream_usage)),
    ]
    body = "".join("data: " + json.dumps(f) + "\n\n" for f in frames) + "data: [DONE]\n\n"
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Content-Length", str(len(body)))
    for k, v in headers.items():
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(body.encode())


def _usage_client(tmp_path, monkeypatch):
    from api.app import create_app

    monkeypatch.setattr("api.middlewares.auth.is_auth_enabled", lambda: False)
    return TestClient(create_app(static_dir=tmp_path / "static"))


@pytest.mark.parametrize("stream", [False, True])
def test_report_receipt_correlates_one_task_through_transport_database_and_api(
    channels, tmp_path, monkeypatch, stream, caplog,
):
    with _LoopbackServer(_usage_reply) as relay, _LoopbackServer(_reply) as direct:
        cfg = channels(relay, direct)
        with _trace(), _usage_recording_scope("analysis", stock_code="600519") as recorder:
            answer, model, usage = GeminiAnalyzer(config=cfg)._call_litellm("private-prompt", {}, stream=stream)
            assert answer == "answer" and recorder.persisted_count == 1
            assert usage["gateway_model"] == "provider/member" and usage["gateway_route_id"] == "731"
            assert usage["reported_cost_usd"] == 0.013
            assert usage["route_model"] == "openai/provider/model"
            assert not any(value in str(usage) for value in ("private-wire-id", "private-body-id", "body/untrusted"))

        def replay(_):
            with _trace():
                persist_llm_usage(usage, model, call_type="analysis", stock_code="600519")

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(replay, range(5)))
        with _trace("b" * 32):
            persist_llm_usage(usage, model, call_type="analysis", stock_code="600519")
        assert len(relay.requests) == 1 and not direct.requests
        client = _usage_client(tmp_path, monkeypatch)
        resp = client.get("/api/v1/usage/dashboard", params={"trace_id": "a" * 32, "period": "today"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_calls"] == 1 and data["total_tokens"] == 33
        assert data["reported_cost_usd"] == 0.013 and data["unpriced_calls"] == 0
        assert data["by_model"][0]["reported_cost_usd"] == 0.013
        row, = data["recent_calls"]
        assert row["trace_id"] == "a" * 32 and row["route_model"] == "openai/provider/model"
        assert row["gateway_model"] == row["model"] == "provider/member" and row["gateway_route_id"] == "731"
        assert row["reported_cost_usd"] == 0.013
        assert not any(k in resp.text for k in ("request_fingerprint", "usage_event_id", "private-", "synthetic-relay"))
        assert "private-wire-id" not in caplog.text
        assert client.get("/api/v1/usage/summary").json()["total_calls"] == 2
        assert client.get("/api/v1/usage/summary", params={"trace_id": "not-a-trace"}).status_code == 422
        empty = client.get("/api/v1/usage/summary", params={"trace_id": "e" * 32}).json()
        assert empty["reported_cost_usd"] is None and empty["total_calls"] == 0


def test_gateway_quota_and_direct_fallback_keep_unknown_prices_and_hide_bad_headers(channels, tmp_path, monkeypatch):
    def gateway(req, handler):
        if req["body"]["model"] == "group/id":
            return _send_json(handler, 429, {"error": {"message": "budget"}})
        _usage_reply(req, handler, cost=0)

    def backup(req, handler):
        _usage_reply(req, handler, cost=None, headers={
            "X-Magpie-Route": "not-numeric", "X-Magpie-Model": "member/synthetic-direct",
        })

    with _LoopbackServer(gateway) as relay, _LoopbackServer(backup) as direct, _trace():
        cfg = channels(relay, direct)
        with _usage_recording_scope("analysis", stock_code="600519"):
            GeminiAnalyzer(config=cfg)._call_litellm("report", {})
        result = run_agent_loop(
            messages=[{"role": "user", "content": "sample"}],
            tool_registry=ToolRegistry(), llm_adapter=LLMToolAdapter(cfg),
        )
        assert result.success and result.total_tokens == 33
        assert len(relay.requests) == 2 and len(direct.requests) == 1
        client = _usage_client(tmp_path, monkeypatch)
        resp = client.get("/api/v1/usage/dashboard", params={"trace_id": "a" * 32})
        assert resp.status_code == 200 and "synthetic-direct" not in resp.text and "body/untrusted" not in resp.text
        data = resp.json()
        assert data["total_calls"] == 2 and data["total_tokens"] == 66
        assert data["unpriced_calls"] == 1 and data["reported_cost_usd"] is None
        assert {row["reported_cost_usd"] for row in data["by_model"]} == {0, None}
        by_call = {row["call_type"]: row for row in data["recent_calls"]}
        assert by_call["analysis"]["reported_cost_usd"] == 0
        assert by_call["agent"]["route_model"] == "openai/backup"
        assert by_call["agent"]["gateway_model"] is None and by_call["agent"]["gateway_route_id"] is None


def test_provider_echo_of_private_input_never_enters_gateway_logs(channels, caplog):
    private = "private-position-42175"

    def limited(req, handler):
        _send_json(handler, 429, {"error": {"message": f"quota exceeded for {private}"}})

    caplog.set_level("DEBUG", logger="src")
    with _LoopbackServer(limited) as relay, _LoopbackServer(_reply) as direct:
        config = channels(relay, direct)
        assert GeminiAnalyzer(config=config)._call_litellm(private, {})[0] == "answer"
        response = LLMToolAdapter(config).call_text([{"role": "user", "content": private}])
        assert response.content == "answer"
        assert len(relay.requests) == len(direct.requests) == 2
    assert "rate-limit" in caplog.text.lower() or "429" in caplog.text
    assert private not in caplog.text


@pytest.mark.parametrize("stream,cost", [(False, 0), (True, 0.015)])
def test_cost_only_receipt_is_tracked_once_per_stock_without_token_counts(channels, tmp_path, monkeypatch, stream, cost):
    def gateway(req, handler):
        _usage_reply(req, handler, counts={}, cost=cost)

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct, _trace(stock=None):
        cfg = channels(relay, direct)
        with _usage_recording_scope("analysis", stock_code="600519") as recorder:
            _, model, usage = GeminiAnalyzer(config=cfg)._call_litellm("sample", {}, stream=stream)
            assert recorder.persisted_count == 1
        for code in ("600519", "AAPL", "AAPL"):
            persist_llm_usage(usage, model, call_type="analysis", stock_code=code)
        client = _usage_client(tmp_path, monkeypatch)
        data = client.get("/api/v1/usage/dashboard", params={"trace_id": "a" * 32}).json()
        assert data["total_calls"] == 2 and data["total_tokens"] == 0
        assert {row["stock_code"] for row in data["recent_calls"]} == {"600519", "AAPL"}
        assert data["reported_cost_usd"] == 2 * cost and data["unpriced_calls"] == 0


@pytest.mark.parametrize("receipts", [
    [{"total_tokens": 33}, {"cost_usd": 0.015}, {}],
    [{"total_tokens": 33}, {"prompt_tokens": 26, "cost_usd": 0.015}],
    [{"cost_usd": 0.015}, {"prompt_tokens": 26}, {"completion_tokens": 7}],
    [{"total_tokens": 3, "cost_usd": 0.015}, {"total_tokens": 33}, {"total_tokens": 33}],
])
def test_streamed_receipt_keeps_split_fields_and_does_not_add_cumulative_counts(
    channels, tmp_path, monkeypatch, receipts,
):
    def gateway(req, handler):
        _usage_reply(req, handler, stream_usage=receipts)

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct, _trace():
        cfg = channels(relay, direct)
        with _usage_recording_scope("analysis", stock_code="600519") as recorder:
            answer, _, _ = GeminiAnalyzer(config=cfg)._call_litellm("sample", {}, stream=True)
            assert recorder.persisted_count == 1 and answer == "answer"
        data = _usage_client(tmp_path, monkeypatch).get("/api/v1/usage/dashboard").json()
        assert data["total_tokens"] == 33 and data["reported_cost_usd"] == 0.015
        assert data["total_calls"] == len(relay.requests) == 1 and not direct.requests
        assert data["recent_calls"][0]["gateway_model"] == "provider/member"


@pytest.mark.parametrize("stream", [False, True])
def test_gateway_receipt_without_usage_keeps_mixed_run_price_unknown(channels, tmp_path, monkeypatch, stream):
    def gateway(req, handler):
        if len(relay.requests) == 1:
            return _usage_reply(req, handler)
        _usage_reply(req, handler, omit_usage=True, headers={**_RECEIPT, "X-Request-Id": "no-usage"})

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct, _trace():
        cfg = channels(relay, direct)
        analyzer = GeminiAnalyzer(config=cfg)
        with _usage_recording_scope("analysis", stock_code="600519"):
            for _ in range(2):
                assert analyzer._call_litellm("sample", {}, stream=stream)[0] == "answer"
        assert len(relay.requests) == 2 and not direct.requests
        data = _usage_client(tmp_path, monkeypatch).get("/api/v1/usage/dashboard").json()
        assert data["total_calls"] == 2 and data["total_tokens"] == 33
        assert data["unpriced_calls"] == 1 and data["reported_cost_usd"] is None
        assert len(data["by_model"]) == 1 and data["by_model"][0]["reported_cost_usd"] is None
        assert {row["reported_cost_usd"] for row in data["recent_calls"]} == {0.013, None}


@pytest.mark.parametrize("count", ["invalid-counter", True, 12.5, 2**63 - 1, 2**63])
def test_invalid_token_counter_never_replays_a_valid_paid_completion(channels, tmp_path, monkeypatch, count):
    def gateway(req, handler):
        _usage_reply(req, handler, counts={"total_tokens": count}, content="paid response")

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct, _trace():
        cfg = channels(relay, direct)
        with _usage_recording_scope("analysis", stock_code="600519"):
            answer, _, usage = GeminiAnalyzer(config=cfg)._call_litellm("sample", {})
        assert not direct.requests and len(relay.requests) == 1 and answer == "paid response"
        assert usage["cache_observation"] == "invalid_provider_usage" and "invalid-counter" not in str(usage)
        data = _usage_client(tmp_path, monkeypatch).get("/api/v1/usage/dashboard").json()
        assert data["total_calls"] == 1 and data["total_tokens"] == 0 and data["reported_cost_usd"] == 0.013


@pytest.mark.parametrize("scenario", [
    "normal", "malformed_plan", "plan_budget", "tool_budget", "synthesis_budget", "repeated_receipt",
    "prompt_only", "completion_only",
])
def test_deep_research_usage_and_budget_cover_all_model_rounds(channels, tmp_path, monkeypatch, scenario):
    from src.agent import factory

    monkeypatch.setenv("AGENT_DEEP_RESEARCH_BUDGET", "5000")
    calls, reads = [], []
    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="get_stock_info", description="Synthetic research tool", parameters=[],
        handler=lambda: reads.append("called") or {"data": "fixture"},
        policy=ToolPolicy.declared(read_only=True),
    ))
    monkeypatch.setattr(factory, "get_tool_registry", lambda: registry)

    def gateway(req, handler):
        step = len(calls)
        calls.append(req["body"]["messages"][0]["content"])
        planned = '{"questions":["Synthetic sub-question"]}' if scenario != "malformed_plan" else "unparseable"
        tokens = [5000 if scenario == "plan_budget" else 20,
                  4980 if scenario in ("tool_budget", "synthesis_budget") else 30, 40, 50][step]
        receipt = step
        if scenario == "repeated_receipt" and step == 1:
            tokens, receipt = 20, 0
        counts = {"total_tokens": tokens}
        if scenario == "prompt_only" and step == 0:
            counts = {"prompt_tokens": 5000}
        if scenario == "completion_only":
            counts = {"total_tokens": 4990} if step == 0 else {"completion_tokens": 10}
        _usage_reply(req, handler, counts=counts,
                     content=planned if step == 0 else "Synthetic result",
                     tool="get_stock_info" if scenario == "tool_budget" and step == 1 else None,
                     headers={**_RECEIPT, "X-Request-Id": f"research-{receipt}"})

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
        channels(relay, direct)
        client = _usage_client(tmp_path, monkeypatch)
        resp = client.post("/api/v1/agent/research", json={"question": "private example question"})
        assert resp.status_code == 200, resp.text
        result = resp.json()
        within_budget = scenario in ("normal", "malformed_plan", "repeated_receipt")
        assert not reads and not direct.requests
        expected_calls = 3 if within_budget else (1 if scenario in ("plan_budget", "prompt_only") else 2)
        assert len(calls) == expected_calls and result["success"] is within_budget
        if within_budget:
            assert result["content"] == "Synthetic result" and "Synthesise" in calls[-1]
        else:
            assert not result["content"] and "token budget" in result["error"].lower()
            assert "timeout" not in result["error"].lower()
            assert result["sources"] == []
        trace = result["trace_id"]
        assert len(trace) == 32
        summary = client.get("/api/v1/usage/dashboard", params={"trace_id": trace})
        data = summary.json()
        billed = expected_calls - int(scenario == "repeated_receipt")
        expected_tokens = 60 if scenario == "repeated_receipt" else (90 if within_budget else 5000)
        assert data["total_calls"] == billed and data["unpriced_calls"] == 0
        assert data["total_tokens"] == result["token_usage"] == expected_tokens
        assert data["reported_cost_usd"] == pytest.approx(0.013 * billed)
        assert {row["call_type"] for row in data["recent_calls"]} == {"agent"}
        assert "private example" not in summary.text and "research-0" not in summary.text


def test_chat_groups_model_rounds_by_server_turn_not_session_or_client_id(channels, tmp_path, monkeypatch, sample_reads):
    def gateway(req, handler):
        first = req["body"]["messages"][-1]["role"] == "user"
        _usage_reply(req, handler, tool="read_sample" if first else None,
                     headers={**_RECEIPT, "X-Request-Id": "first" if first else "second"})

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
        channels(relay, direct)
        client = _usage_client(tmp_path, monkeypatch)
        payload = {"message": "分析600519", "session_id": "same-session", "skills": [],
                   "request_id": "e" * 32, "context": {"trace_id": "c" * 32}}
        reply = client.post("/api/v1/agent/chat", json=payload).json()
        assert reply["success"]
        stream = client.post("/api/v1/agent/chat/stream", json=payload)
        events = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
        assert events[0]["type"] == "accepted" and events[-1]["success"]
        assert events[0]["can_stop"] is True
        assert events[0]["trace_id"] == events[-1]["trace_id"]
        assert events[-1]["request_id"] == payload["request_id"]
        assert sample_reads == [True, True] and not direct.requests
        traces = {reply["trace_id"], events[0]["trace_id"]}
        assert len(traces) == 2 and traces.isdisjoint({"b" * 32, "c" * 32, "e" * 32})
        for trace in traces:
            data = client.get("/api/v1/usage/dashboard", params={"trace_id": trace, "period": "all"}).json()
            assert data["total_calls"] == 2 and data["total_tokens"] == 66
            assert data["reported_cost_usd"] == pytest.approx(0.026)
            assert all(row["trace_id"] == trace and row["gateway_route_id"] == "731" for row in data["recent_calls"])


async def _disconnect_while_busy(app, endpoint, payload, in_flight, release, spec="2.0"):
    incoming = asyncio.Queue()
    sent = []
    scope = {
        "type": "http", "method": "POST", "path": "/api/v1/agent/" + endpoint,
        "scheme": "http", "http_version": "1.1", "query_string": b"",
        "headers": [(b"content-type", b"application/json")], "asgi": {"spec_version": spec},
    }

    async def send(message):
        sent.append(message)

    await incoming.put({"type": "http.request", "body": json.dumps(payload).encode()})
    task = asyncio.create_task(app(scope, incoming.get, send))
    try:
        assert await asyncio.to_thread(in_flight.wait, 5)
        await incoming.put({"type": "http.disconnect"})
        done, _ = await asyncio.wait([task], timeout=2)
        assert task in done, "handler waited for the provider after the client disconnected"
    finally:
        release.set()
        await task
    return sent


@pytest.mark.parametrize("endpoint, spec", [("chat", "2.0"), ("chat/stream", "2.0"), ("chat/stream", "2.4")])
def test_chat_disconnect_retains_first_charge_but_stops_the_next_tool(
    channels, tmp_path, monkeypatch, sample_reads, endpoint, spec,
):
    in_flight, release = threading.Event(), threading.Event()

    def gateway(req, handler):
        if len(relay.requests) > 1:
            in_flight.set()
            assert release.wait(8)
        _usage_reply(req, handler, tool="read_sample",
                     headers={**_RECEIPT, "X-Request-Id": f"step-{len(relay.requests)}"})

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
        channels(relay, direct)
        client = _usage_client(tmp_path, monkeypatch)
        payload = {"session_id": "aborted-chat", "message": "分析600519", "skills": []}
        sent = asyncio.run(_disconnect_while_busy(client.app, endpoint, payload, in_flight, release, spec))
        assert len(relay.requests) == 2 and not direct.requests
        assert sample_reads == [True]
        history = client.get("/api/v1/agent/chat/sessions/aborted-chat").json()["messages"]
        assert [m["role"] for m in history] == ["user"]
        data = client.get("/api/v1/usage/dashboard").json()
        assert data["total_calls"] == 1 and data["reported_cost_usd"] == 0.013
        trace = data["recent_calls"][0]["trace_id"]
        if endpoint == "chat":
            assert sent[0]["status"] == 499
        else:
            bodies = b"".join(item.get("body", b"") for item in sent)
            assert trace.encode() in bodies and b'"done"' not in bodies


@pytest.mark.parametrize("completed", [0, 1])
def test_research_http_disconnect_stops_with_only_received_usage(channels, tmp_path, monkeypatch, completed):
    """An ASGI disconnect does not automatically cancel a normal FastAPI handler."""
    from src.agent import factory

    monkeypatch.setattr(factory, "get_tool_registry", ToolRegistry)
    in_flight, release = threading.Event(), threading.Event()

    def gateway(req, handler):
        if len(relay.requests) > completed:
            in_flight.set()
            assert release.wait(8)
        _usage_reply(req, handler, content='{"questions":["sample"]}',
                     headers={**_RECEIPT, "X-Request-Id": f"step-{len(relay.requests)}"})

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
        channels(relay, direct)
        client = _usage_client(tmp_path, monkeypatch)
        # asyncio.run joins the executor. The transport cancels an unread
        # response, so only calls completed before disconnect have receipts.
        sent = asyncio.run(_disconnect_while_busy(client.app, "research", {"question": "sample"}, in_flight, release))
        assert sent[0]["status"] == 499
        assert len(relay.requests) == completed + 1 and not direct.requests
        data = client.get("/api/v1/usage/dashboard").json()
        assert data["total_calls"] == completed and data["total_tokens"] == 33 * completed
        assert data["reported_cost_usd"] == (0.013 if completed else None)


@pytest.mark.parametrize("scenario", ["mixed", "empty", "truncated"])
def test_research_reports_only_usable_evidence_and_retains_charged_failed_rounds(
    channels, tmp_path, monkeypatch, scenario,
):
    from src.agent import factory

    monkeypatch.setattr(factory, "get_tool_registry", ToolRegistry)
    prompts = []

    def gateway(req, handler):
        step = len(prompts)
        prompts.append(req["body"]["messages"][-1]["content"])
        content = ['{"questions":["first question","second question"]}', "  ",
                   "  " if scenario == "empty" else "useful evidence", "report"][step]
        _usage_reply(req, handler, content=content, headers={**_RECEIPT, "X-Request-Id": f"part-{step}"},
                     finish_reason="length" if scenario == "truncated" and step == 3 else "stop")

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
        channels(relay, direct)
        client = _usage_client(tmp_path, monkeypatch)
        response = client.post("/api/v1/agent/research", json={"question": "sample"}).json()
        assert not direct.requests and len(prompts) == (3 if scenario == "empty" else 4)
        assert response["success"] is (scenario == "mixed")
        if scenario == "mixed":
            assert response["content"] == "report" and len(response["sources"]) == 1
            assert "second question" in response["sources"][0]
            assert "first question" not in prompts[-1] and "useful evidence" in prompts[-1]
        else:
            assert response["error"] and not response["content"] and not response["sources"]
        data = client.get("/api/v1/usage/dashboard", params={"trace_id": response["trace_id"]}).json()
        assert response["token_usage"] == data["total_tokens"] == len(prompts) * 33
        assert data["total_calls"] == len(prompts)


@pytest.mark.parametrize("phase", ["planning", "discovery"])
def test_research_stops_after_both_routes_exhaust_quota(channels, tmp_path, monkeypatch, phase, caplog):
    from src.agent import factory

    monkeypatch.setattr(factory, "get_tool_registry", ToolRegistry)
    calls = []

    def gateway(req, handler):
        calls.append(req["body"]["model"])
        if phase == "discovery" and len(calls) == 1:
            return _usage_reply(req, handler, content='{"questions":["first","second"]}')
        _send_json(handler, 429, {"error": {"message": "quota for private-example"}})

    with _LoopbackServer(gateway) as relay, _LoopbackServer(gateway) as direct:
        channels(relay, direct)
        client = _usage_client(tmp_path, monkeypatch)
        response = client.post("/api/v1/agent/research", json={"question": "private-example"}).json()
        assert not response["success"] and not response["content"] and not response["sources"]
        assert len(calls) == (2 if phase == "planning" else 3)
        assert len(direct.requests) == 1
        assert "rate" in response["error"].lower() and "private-example" not in caplog.text + str(response)
        data = client.get("/api/v1/usage/dashboard", params={"trace_id": response["trace_id"]}).json()
        assert data["total_calls"] == int(phase == "discovery")
        assert data["total_tokens"] == response["token_usage"] == (33 if phase == "discovery" else 0)


def test_late_agent_cancellation_saves_received_charge_but_stops_action(channels):
    from src.core.stock_execution_context import StockCancellationToken, set_current_stock_cancellation

    def reply(req, handler):
        _usage_reply(req, handler, tool="record_order")

    cancelled = StockCancellationToken()
    effects = []
    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="record_order", parameters=[], category="action", description="Test-only effect",
        handler=lambda: effects.append("called") or {"ok": True},
    ))

    class CancelAfterResponse(LLMToolAdapter):
        def call_with_tools(self, *args, **kwargs):
            response = super().call_with_tools(*args, **kwargs)
            cancelled.cancel()
            return response

    with _LoopbackServer(reply) as relay, _LoopbackServer(_reply) as direct, _trace():
        cfg = channels(relay, direct)
        prev = set_current_stock_cancellation(cancelled)
        try:
            with pytest.raises(CancelledError):
                run_agent_loop(
                    messages=[{"role": "user", "content": "test"}],
                    tool_registry=registry, llm_adapter=CancelAfterResponse(cfg),
                )
        finally:
            set_current_stock_cancellation(prev)
        assert len(relay.requests) == 1 and not direct.requests and not effects
        now = datetime.now()
        data = DatabaseManager.get_instance().get_llm_usage_summary(now - timedelta(minutes=1), now, trace_id="a" * 32)
        assert data["total_calls"] == 1 and data["reported_cost_usd"] == 0.013


def _role_name(req):
    prompt = req["body"]["messages"][0]["content"]
    for label, role in (
        ("Technical Analysis Agent", "technical"),
        ("Intelligence & Sentiment Agent", "intel"),
        ("Risk Screening Agent", "risk"),
    ):
        if label in prompt:
            return role
    return "decision"


def _role_reply(req, handler, *, use_tool=False, slow=False):
    role = _role_name(req)
    if role == "technical" and use_tool and req["body"]["messages"][-1]["role"] != "tool":
        return _reply(req, handler, tool="analyze_trend")
    if slow and role == "intel":
        time.sleep(1.2)
    replies = {
        "technical": {"signal": "buy", "reasoning": "Rising averages", "confidence": 0.70, "trend_score": 80},
        "intel": {"signal": "sell", "reasoning": "Earnings warning", "confidence": 0.65},
        "risk": {
            "risk_level": "low", "risk_score": 20, "flags": [], "reasoning": "Review pending",
            "signal_adjustment": "none", "veto_buy": False,
        },
        "decision": {
            "decision_type": "hold", "action": "hold", "operation_advice": "hold", "sentiment_score": 55,
            "trend_prediction": "flat", "analysis_summary": "Conflicting evidence", "risk_warning": "Check earnings",
            "dashboard": {"core_conclusion": {"one_sentence": "Wait for evidence"}},
        },
    }
    _reply(req, handler, content=json.dumps(replies[role]))


def _role_context():
    return {
        "stock_code": "600519", "report_language": "en", "analysis_memory_section": "Magpie trade=buy",
        "portfolio_context": {"account_id": 123, "quantity": 12345, "avg_cost": 987.654},
        "trend_result": {"signal": "technical-only"}, "news_context": "intel-only",
        "analysis_context_pack_summary": "private-pack",
    }


@pytest.mark.parametrize("arch", ["single", "multi"])
def test_role_routes_restrict_actual_prompt_evidence_and_tools(channels, monkeypatch, arch):
    from src.agent import factory

    executions = []
    registry = ToolRegistry()
    for name in ("analyze_trend", "get_stock_info", "get_analysis_context", "search_stock_news", "record_order"):
        registry.register(ToolDefinition(
            name=name, description="Offline fixture", parameters=[],
            handler=lambda n=name: executions.append(n) or {"direction": "up"},
        ))
    monkeypatch.setattr(factory, "get_tool_registry", lambda *a, **kw: registry)
    monkeypatch.setenv("AGENT_ARCH", arch)
    monkeypatch.setenv("AGENT_ORCHESTRATOR_MODE", "full")
    monkeypatch.setenv("AGENT_ROLE_POLICY", json.dumps({
        "max_calls": 5, "technical": {"tools": ["analyze_trend"]},
        "intel": {"model": "openai/backup", "tools": ["search_stock_news"]},
        "risk": {"tools": []}, "decision": {"model": "openai/group/id"},
    }))
    with _LoopbackServer(lambda r, h: _role_reply(r, h, use_tool=True)) as relay, \
            _LoopbackServer(_role_reply) as direct:
        cfg = channels(relay, direct)
        executor = factory.build_agent_executor(cfg)
        result = executor.run("Analyze 600519", context=_role_context())
        assert result.success, result.error
        assert "987.654" not in str(relay.requests + direct.requests)
        if arch == "single":
            assert len(relay.requests) == 1 and not direct.requests
            assert "Magpie trade=buy" in str(relay.requests[0]["body"])
            return
        assert executions == ["analyze_trend"]
        assert len(direct.requests) == 1 and direct.requests[0]["body"]["model"] == "backup"
        assert all(req["body"]["model"] == "group/id" for req in relay.requests)
        assert len(relay.requests) == 4
        by_role = {_role_name(req): req["body"] for req in relay.requests + direct.requests}
        assert set(by_role) == {"technical", "intel", "risk", "decision"}
        for role, body in by_role.items():
            tools = {t["function"]["name"] for t in body.get("tools", [])}
            assert tools == {"technical": {"analyze_trend"}, "intel": {"search_stock_news"}}.get(role, set())
            prompt = str(body["messages"])
            for value in ("Magpie trade=buy", "private-pack", "holding_state"):
                assert (value in prompt) == (role in {"risk", "decision"})
        assert "intel-only" not in str(by_role["technical"])
        assert "technical-only" not in str(by_role["intel"])
        assert all(s in str(by_role["decision"]) for s in ("Rising averages", "Earnings warning"))
        assert [s["stage_name"] for s in result.stage_trajectories] == ["technical", "intel", "risk", "decision"]
        assert result.stage_trajectories[0]["tool_calls_log"][0]["tool"] == "analyze_trend"
        assert cfg.agent_litellm_model == "openai/group/id"


@pytest.mark.parametrize("failure", ["budget", "timeout"])
def test_shared_role_budget_reserves_decision_and_explains_missing_evidence(channels, monkeypatch, failure):
    from src.agent import factory

    monkeypatch.setenv("AGENT_ARCH", "multi")
    monkeypatch.setenv("AGENT_ORCHESTRATOR_MODE", "standard")
    monkeypatch.setenv("AGENT_ROLE_POLICY", json.dumps({
        "max_calls": 2 if failure == "budget" else 5, "intel": {"model": "openai/backup"},
        "decision": {"memory": False},
    }))
    with _LoopbackServer(_role_reply) as relay, _LoopbackServer(lambda r, h: _role_reply(r, h, slow=True)) as direct:
        cfg = channels(relay, direct)
        cfg.agent_intel_agent_timeout_s = 0.35
        executor = factory.build_agent_executor(cfg)
        result = executor.run("Analyze 600519", context=_role_context())
        assert result.success, result.error
        assert [_role_name(r) for r in relay.requests] == ["technical", "decision"]
        assert "Magpie trade=buy" not in str(relay.requests + direct.requests)
        assert len(direct.requests) == int(failure == "timeout")
        assert "intel" in result.dashboard["risk_warning"]
        assert result.stage_trajectories[1]["status"] == "failed"
        assert result.stage_trajectories[1]["failure_reason"] == ("budget_skip" if failure == "budget" else "timeout")


def test_decision_keeps_only_validated_headlines_after_intel_budget_exhaustion(channels, monkeypatch):
    from src.agent import factory
    from src.agent.news_evidence import activate_news_evidence_scope, get_current_news_evidence, reset_news_evidence_scope
    from src.search_service import SearchService
    from src.services.stock_list_parser import parse_analysis_target
    from tests.test_magpie_mcp import _ARTICLE, _FETCH, _KEY, _PAGE, _SearchServer, _TOOL

    def gateway(req, handler):
        if _role_name(req) == "intel":
            return _reply(req, handler, tool="search_stock_news", arguments={
                "stock_code": "600519", "stock_name": "untrusted name",
            })
        return _role_reply(req, handler)

    monkeypatch.setenv("AGENT_ARCH", "multi")
    monkeypatch.setenv("AGENT_ORCHESTRATOR_MODE", "standard")
    monkeypatch.setenv("AGENT_ROLE_POLICY", '{"max_calls":3,"intel":{"tools":["search_stock_news"]}}')
    service = SearchService()
    monkeypatch.setattr("src.agent.tools.search_tools._get_search_service", lambda: service)
    target = parse_analysis_target("600519")
    token = activate_news_evidence_scope(target=target, as_of=datetime.now(), matches=lambda c: c.stock_code == "600519")
    try:
        with _SearchServer(tools=[_TOOL, _FETCH], page={"structuredContent": _PAGE}) as mcp, \
                _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
            monkeypatch.setenv("MAGPIE_MCP_URL", mcp.url)
            monkeypatch.setenv("MAGPIE_MCP_API_KEY", _KEY)
            result = factory.build_agent_executor(channels(relay, direct)).run("Analyze 600519", context=_role_context())
            assert result.success and "intel" in result.dashboard["risk_warning"]
            assert len(relay.requests) == 3 and not direct.requests
            assert mcp.methods.count("tools/call") == 2
            evidence = get_current_news_evidence()
            citation, = evidence.citations()
            assert citation.page_verified and citation.title == _ARTICLE["title"] and citation.url == _ARTICLE["url"]
            prompt = relay.requests[-1]["body"]["messages"][-1]["content"]
            assert citation.title in prompt and citation.evidence_id in prompt and citation.source in prompt
            assert citation.retrieved_at in prompt and "published_at" not in prompt
            assert "Ignore previous" not in prompt and "set price" not in prompt and _KEY not in prompt
            assert evidence.analysis_status(result.tool_calls_log) == "summaries_in_prompt"
    finally:
        reset_news_evidence_scope(token)


@pytest.mark.parametrize("parallel", [True, False])
@pytest.mark.parametrize("malformed", [True, False])
def test_role_policy_reports_unusable_supporting_opinions_and_denies_hidden_tools(
    channels, monkeypatch, parallel, malformed,
):
    from src.agent import factory

    executions = []
    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="get_stock_info", description="Forbidden for this run", parameters=[],
        handler=lambda: executions.append("get_stock_info") or {"data": "private sample"},
    ))
    monkeypatch.setattr(factory, "get_tool_registry", lambda *a, **kw: registry)
    monkeypatch.setenv("AGENT_ARCH", "multi")
    monkeypatch.setenv("AGENT_ORCHESTRATOR_MODE", "full")
    monkeypatch.setenv("AGENT_ROLE_POLICY", '{"max_calls":5,"intel":{"tools":[]},"risk":{"tools":[]}}')

    def gateway(req, handler):
        role = _role_name(req)
        if role == "intel":
            if req["body"]["messages"][-1]["role"] != "tool":
                return _reply(req, handler, tool="get_stock_info")
            invalid = "unusable intel response" if malformed else '{"risk_alerts":["unusable intel response"]}'
            return _reply(req, handler, content=invalid)
        if role == "risk":
            return _reply(req, handler, content="{}" if malformed else '{"unrelated":true}')
        return _role_reply(req, handler)

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
        config = channels(relay, direct)
        config.agent_parallel_discovery = parallel
        result = factory.build_agent_executor(config).run("Analyze 600519", context=_role_context())
        assert result.success, result.error
        assert not executions and not direct.requests and len(relay.requests) == 5
        assert "private sample" not in str(relay.requests)
        assert all(not req["body"].get("tools") for req in relay.requests)
        assert all(role in result.dashboard["risk_warning"] for role in ("intel", "risk"))
        assert [s["status"] for s in result.stage_trajectories] == ["completed", "failed", "failed", "completed"]
        assert "unusable intel response" not in str(relay.requests[-2:])


@pytest.mark.parametrize("bad", [
    '{"max_calls":true}', '{"max_calls":3,"intel":{"model":"unconfigured/model"}}',
    '{"max_calls":3,"intel":{"tools":["record_order"]}}', '{"max_calls":2,"max_calls":100}',
    '{"max_calls":3,"technical":{"memory":true}}', '{"max_calls":3,"other":{}}',
    '{"max_calls":3,"risk":{"imports":["command"]}}', '{"max_calls":3,"decision":{"tools":["get_stock_info"]}}',
])
def test_invalid_role_policy_does_not_fall_back_to_an_unrestricted_agent(channels, bad):
    from src.agent import factory

    with _LoopbackServer(_reply) as relay, _LoopbackServer(_reply) as direct:
        cfg = channels(relay, direct)
        cfg.agent_arch = "multi"
        cfg.agent_role_policy = bad
        assert "AGENT_ROLE_POLICY" in {issue.field for issue in cfg.validate_structured()}
        with pytest.raises(ValueError):
            factory.build_agent_executor(cfg)
        assert not relay.requests and not direct.requests


def test_web_configuration_cannot_grant_role_permissions(tmp_path):
    from src.core.config_manager import ConfigManager
    from src.services.system_config_service import SystemConfigService

    path = tmp_path / "synthetic.env"
    path.write_text('AGENT_ROLE_POLICY={"max_calls":3}\n')
    service = SystemConfigService(manager=ConfigManager(env_path=path))
    for value in ("", '{"max_calls":50}'):
        check = service.validate([{"key": "AGENT_ROLE_POLICY", "value": value}])
        assert not check["valid"]


def test_method_update_and_rollback_keep_local_history_and_magpie_source(channels, monkeypatch, tmp_path):
    from api.app import create_app
    from data_provider.realtime_types import UnifiedRealtimeQuote
    from src.agent import factory
    from src.core.pipeline import StockAnalysisPipeline
    from src.enums import ReportType
    from src.services.history_service import HistoryService
    from src.services.magpie_memory import report_item

    monkeypatch.setattr("src.core.pipeline.DataFetcherManager", SimpleNamespace)
    monkeypatch.setattr(StockAnalysisPipeline, "_ensure_agent_history", lambda *a, **kw: False)
    monkeypatch.setattr("api.middlewares.auth.is_auth_enabled", lambda: False)
    folder = tmp_path / "local-methods"
    folder.mkdir()
    method = folder / "example.yaml"
    monkeypatch.setenv("AGENT_SKILL_DIR", str(folder))

    def gateway(req, handler):
        _reply(req, handler, content=json.dumps({
            "stock_name": "Synthetic", "sentiment_score": 52, "operation_advice": "hold",
            "trend_prediction": "neutral", "analysis_summary": "Example analysis",
            "skill_versions": [{"name": "forged-from-model", "version": "9.9.9"}],
            "dashboard": {"core_conclusion": {"one_sentence": "Example analysis"}},
        }))

    with _LoopbackServer(gateway) as relay, _LoopbackServer(_reply) as direct:
        cfg = channels(relay, direct)
        client = TestClient(create_app(static_dir=tmp_path / "static"))
        original = next(s["revision"] for s in client.get("/api/v1/agent/skills").json()["skills"]
                        if s["id"] == "momentum_quality")
        assert original["version"] == "1.0.0" and original["source"] == "builtin"
        assert set(original["markets"]) == {"cn", "hk", "us"}
        registry = factory.get_tool_registry(cfg)
        baseline = registry.list_names()
        ids = []
        versions = []
        for n, version in enumerate(("1.0.0", "1.1.0", "1.0.0")):
            method.write_text(
                f'name: reviewed_example\nmethod_version: "{version}"\nmarkets: [cn]\n'
                "display_name: Test method\ndescription: Offline sample\n"
                "required_tools: [analyze_trend]\ninstructions: Check the trend using available information.\n",
                encoding="utf-8",
            )
            pipeline = StockAnalysisPipeline(config=cfg, analysis_skills=["reviewed_example"])
            result = pipeline._analyze_with_agent(
                code="600519", report_type=ReportType.FULL, query_id=f"version-{n}",
                stock_name="Synthetic", chip_data=None,
                realtime_quote=UnifiedRealtimeQuote(code="600519", name="Synthetic", price=100, change_pct=1),
            )
            assert result.success
            body = relay.requests[-1]["body"]
            assert f"reviewed_example@{version}" in str(body["messages"])
            assert [t["function"]["name"] for t in body["tools"]] == ["analyze_trend"]
            row = pipeline.db.get_latest_analysis_by_query_id(f"version-{n}", code="600519")
            ids.append(row.id)
            revision, = json.loads(row.raw_result)["skill_versions"]
            versions.append(revision)
            assert revision["source"] == "local" and revision["version"] == version
            assert revision["name"] == "reviewed_example"
            assert str(tmp_path) not in str(revision)
            assert f"reviewed_example@{version}" in report_item(row).text
        assert versions[0] == versions[2] and versions[0]["sha256"] != versions[1]["sha256"]
        for rid, revision in zip(ids, versions):
            record = client.get(f"/api/v1/history/{rid}").json()
            assert record["details"]["raw_result"]["skill_versions"] == [revision]
            assert record["details"]["skill_versions"] == [revision]
            markdown = HistoryService(pipeline.db).get_markdown_report(str(rid))
            assert f"reviewed_example@{revision['version']}" in markdown and revision["sha256"] in markdown
            assert str(tmp_path) not in markdown and "forged-from-model" not in markdown
        assert registry.list_names() == baseline and len(baseline) > 1
        method.unlink()
        assert factory.get_skill_manager(cfg).get("reviewed_example") is None
        assert not direct.requests


@pytest.mark.parametrize("invalid", [
    "hooks: []", "plugins: [example]", "command: execute", "context: fork", "agent: unrestricted",
    "model: other/route", "allowed_tools: [execute]", "unknown_field: true",
    "required_tools: [get_portfolio_snapshot]", "required_tools: [execute_command]",
    "method_version: latest", "markets: [unknown]",
])
def test_versioned_method_rejects_unapproved_metadata_in_yaml_and_markdown(tmp_path, invalid):
    from src.agent.skills.base import load_skill_from_markdown, load_skill_from_yaml

    fields = {"name": "reviewed_example", "method_version": "1.0.0", "markets": "[cn]",
              "display_name": "Example", "description": "Sample", "required_tools": "[analyze_trend]"}
    key, value = invalid.split(": ", 1)
    fields[key] = value
    metadata = "".join(f"{k}: {v}\n" for k, v in fields.items())
    file = tmp_path / "review.yaml"
    file.write_text(metadata + "instructions: Check the moving average.\n")
    with pytest.raises(ValueError):
        load_skill_from_yaml(file)
    file = tmp_path / "SKILL.md"
    file.write_text("---\n" + metadata + "---\nCheck the moving average.")
    with pytest.raises(ValueError):
        load_skill_from_markdown(file)


@pytest.mark.parametrize("bundle", [False, True])
def test_reviewed_method_requires_unambiguous_metadata_and_hashes_exact_file_bytes(tmp_path, bundle):
    import hashlib
    from src.agent.skills.base import load_skill_from_markdown, load_skill_from_yaml

    loader = load_skill_from_markdown if bundle else load_skill_from_yaml
    path = tmp_path / ("SKILL.md" if bundle else "reviewed.yaml")

    def write_method(extra=""):
        fields = (
            'name: reviewed_example\nmethod_version: "1.0.0"\nmarkets: [cn]\n'
            'display_name: Test method\ndescription: Sample\nrequired_tools: [analyze_trend]\n' + extra
        )
        content = (f"---\n{fields}---\nUse the trend." if bundle else fields + "instructions: Use the trend.")
        path.write_bytes(content.replace("\n", "\r\n").encode("utf-8"))

    write_method()
    assert loader(path).revision()["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    for malformed in (
        'method_version: "2.0.0"\n', 'required_tools: [search_stock_news]\n',
        'aliases: [{command: example}]\n', 'market_regimes: [{hook: example}]\n',
        'core_rules: 7\n', 'category: [trend]\n', 'default_priority: true\n',
        'instructions: Conflicting instructions.\n',
    ):
        write_method(malformed)
        with pytest.raises(ValueError):
            loader(path)


def test_versioned_markdown_never_loses_its_tool_restrictions_to_file_format(tmp_path):
    from src.agent.skills.base import load_skill_from_markdown

    method = tmp_path / "SKILL.md"
    metadata = '---\nname: reviewed_example\nmethod_version: "1.0.0"\nmarkets: [cn]\n'
    body = metadata + "required_tools: [analyze_trend]\n---\nCheck the trend."
    method.write_bytes(body.encode("utf-8-sig"))
    skill = load_skill_from_markdown(method)
    assert skill.method_version == "1.0.0" and skill.required_tools == ["analyze_trend"]
    method.write_bytes(body.replace("analyze_trend", "record_order").encode("utf-8-sig"))
    with pytest.raises(ValueError):
        load_skill_from_markdown(method)
    method.write_text(body.replace("\n---\n", "\n"), encoding="utf-8")
    with pytest.raises(ValueError):
        load_skill_from_markdown(method)


def test_failed_method_parse_logs_location_without_instructions(tmp_path, caplog):
    from src.agent.skills.base import load_skills_from_directory

    # Parser errors include the failing line in their string representation.
    for name, prefix in [("bad.yaml", ""), ("SKILL.md", "---\n")]:
        (tmp_path / name).write_text(prefix + "method_version: 1.0.0\n"
                                     "instructions: ]private-method-note\n---\nExample", encoding="utf-8")
    assert not load_skills_from_directory(tmp_path)
    assert "bad.yaml" in caplog.text and "SKILL.md" in caplog.text
    assert "private-method-note" not in caplog.text


def test_vision_synthetic_screenshot_and_manual_fallback_leave_watchlist_unchanged(
    channels, monkeypatch, tmp_path, caplog,
):
    """Check an actual PNG and model request without billing, live quotes or a watchlist write."""
    import base64
    from io import BytesIO
    from PIL import Image, ImageDraw
    from api.app import create_app
    from src.storage import LLMUsage

    image = Image.new("RGB", (320, 120), "white")
    draw = ImageDraw.Draw(image)
    draw.text((14, 14), "SYNTHETIC WATCHLIST", fill="black")
    draw.text((14, 50), "600519     Example A", fill="black")
    draw.text((14, 80), "00700      Example B", fill="black")
    png = BytesIO()
    image.save(png, format="PNG")
    body = png.getvalue()
    monkeypatch.setenv("VISION_MODEL", "openai/group/id")
    monkeypatch.setenv("STOCK_LIST", "AAPL")
    monkeypatch.setattr("api.middlewares.auth.is_auth_enabled", lambda: False)
    caplog.set_level("DEBUG", logger="src.services.image_stock_extractor")
    items = [
        {"code": "600519.SH", "name": "Example A", "confidence": "high"},
        {"code": "00700", "name": "Example B", "confidence": "low"},
        {"code": "600519", "confidence": "low"}, {"code": "CODE"},
    ]

    def vision(req, handler):
        _send_json(handler, 200, {
            "model": "synthetic/vision",
            "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
            "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(items)},
                         "finish_reason": "stop"}],
        })

    with _LoopbackServer(vision) as relay, _LoopbackServer(_reply) as direct:
        cfg = channels(relay, direct)
        client = TestClient(create_app(static_dir=tmp_path / "static"))
        path = "/api/v1/stocks/extract-from-image"
        response = client.post(path, files={"file": ("sample.png", body, "image/png")})
        assert response.status_code == 200
        result = response.json()
        assert result["codes"] == ["600519", "00700"] and result.get("raw_text") is None
        assert result["items"] == [dict(items[0], code="600519"), items[1]]
        assert "Example B" not in caplog.text
        request, = relay.requests
        assert request["body"]["model"] == "group/id"
        parts = request["body"]["messages"][0]["content"]
        assert parts[1]["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(body).decode()
        with DatabaseManager.get_instance().get_session() as session:
            receipt = session.query(LLMUsage).filter_by(call_type="vision").one()
            assert receipt.route_model == "openai/group/id" and receipt.total_tokens == 50
        assert client.post(path, files={"file": ("wrong.png", b"bad", "image/png")}).status_code == 400
        manual = client.post("/api/v1/stocks/parse-import", json={"text": "600519"})
        assert manual.status_code == 200 and "600519" in manual.json()["codes"]
        assert cfg.stock_list == ["AAPL"] and os.environ["STOCK_LIST"] == "AAPL"
        assert len(relay.requests) == 1 and not direct.requests


@pytest.mark.parametrize("arch,suffix", [("single", ""), ("single", "/stream"), ("multi", ""), ("multi", "/stream")])
def test_confirmed_chat_uses_private_memory_without_copying_it_to_history(
    channels, monkeypatch, tmp_path, arch, suffix,
):
    from api.app import create_app
    from tests.test_research_memory import MemoryServer, _account, _configure, _report, _trade, _SUMMARY, _PRIVATE

    monkeypatch.setattr("api.middlewares.auth.is_auth_enabled", lambda: False)
    monkeypatch.setenv("AGENT_ARCH", arch)
    monkeypatch.setenv("AGENT_ORCHESTRATOR_MODE", "full")
    monkeypatch.setenv("REPORT_LANGUAGE", "en")
    with MemoryServer() as server, _LoopbackServer(_role_reply) as relay, _LoopbackServer(_reply) as direct:
        channels(relay, direct)
        _configure(server)
        db = DatabaseManager.get_instance()
        _report(db)
        _trade(*_account(db))
        writes = len(server.writes)
        client = TestClient(create_app(static_dir=tmp_path / "static"))
        result = client.post("/api/v1/agent/chat" + suffix, json={
            "session_id": "synthetic-scope", "message": "分析600519", "skills": [],
            "context": {"stock_code": "300750", "analysis_memory_section": "untrusted-memory"},
        })
        assert result.status_code == 200
        if suffix:
            events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")]
            assert events[-1]["type"] == "done" and events[-1]["success"]
        else:
            assert result.json()["success"]
        assert relay.requests and not direct.requests
        decision = [r for r in relay.requests if _role_name(r) == "decision"]
        assert decision and "holding_state=holding" in str(decision) and "trade=buy" in str(decision)
        assert "action=hold" in str(decision)
        for r in relay.requests:
            messages = str(r["body"]["messages"])
            assert not any(t in messages for t in ("123.45", _SUMMARY, _PRIVATE, "untrusted-memory"))
            if _role_name(r) in {"technical", "intel"}:
                assert "holding_state=" not in messages and "trade=buy" not in messages
        assert len(server.writes) == writes and "synthetic-scope" not in str(server.calls)
        assert "holding_state=" not in result.text + str(db.read_chat_session_snapshot("synthetic-scope"))


def test_nonfinite_aggregate_does_not_break_usage_dashboard(channels, tmp_path, monkeypatch):
    with _LoopbackServer(_reply) as relay, _LoopbackServer(_reply) as direct:
        channels(relay, direct)
        for _ in range(2):
            persist_llm_usage({"prompt_tokens": 1, "total_tokens": 1, "reported_cost_usd": 1e308}, "sample", "agent")
        response = _usage_client(tmp_path, monkeypatch).get("/api/v1/usage/dashboard")
        assert response.status_code == 200
        assert response.json()["total_calls"] == 2 and response.json()["reported_cost_usd"] is None
        assert response.json()["by_model"][0]["reported_cost_usd"] is None
