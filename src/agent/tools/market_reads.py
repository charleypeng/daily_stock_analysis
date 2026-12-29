"""Share accepted public market reads only within one orchestrator run."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
import json
import threading
import time
from typing import Optional

from src.agent.tools.execution import (
    _PreparedToolCall,
    _ToolExecutionObservation,
    _prepare_runner_tool_call,
    check_tool_execution,
)
from src.agent.tools.registry import ToolRegistry
from src.core.stock_execution_context import raise_if_stock_cancelled

# A quote ages much faster than daily bars. News has independent per-stage
# evidence attribution. Portfolio, memory, news and actions never enter here.
_TTL = {
    "get_realtime_quote": 10,
    "get_daily_history": 60,
    "get_stock_info": 60,
    "get_chip_distribution": 60,
    "analyze_trend": 10,
    "calculate_ma": 60,
    "get_volume_analysis": 10,
    "analyze_pattern": 60,
    "calculate_quant_factors": 60,
}
_MAX_KEYS = 32
_MAX_CHARS = 64 * 1024
_Key = tuple[str, int, int]


@dataclass(frozen=True)
class _Read:
    expires: float
    # Keep both identities used in _key alive until the entry is evicted.
    prepared: _PreparedToolCall
    observation: _ToolExecutionObservation


def _usable_result(name: str, result: dict) -> bool:
    if any(result.get(key) for key in (
        "error", "timeout", "is_stale", "partial", "is_partial", "partial_cache",
        "is_stale_for_session", "is_unverified_for_session",
    )):
        return False
    if result.get("success") is False or result.get("source") == "db_cache_stale":
        return False
    incomplete = {"partial", "failed", "error", "stale", "unavailable", "not_supported"}
    if str(result.get("status", "")).lower() in incomplete:
        return False
    fundamentals = result.get("fundamental_context")
    if isinstance(fundamentals, dict) and str(fundamentals.get("status", "")).lower() in incomplete:
        return False
    if name == "get_realtime_quote" and result.get("price") is None:
        return False
    return True


def _key(call: _PreparedToolCall) -> Optional[_Key]:
    if (call.semantic_tool_name not in _TTL or not call.cache_key
            or call.guard_result is not None or call.is_side_effecting):
        return None
    tool = call.tool_registry.resolve(call.tool_call.name)
    if (tool is None or tool.policy.policy_status != "declared" or tool.policy.read_only is not True
            or tool.policy.permissions != ["market_data:read"]):
        return None
    # Different handler bindings or validated scopes cannot borrow one another's results.
    return call.cache_key, id(tool), id(call.stock_scope)


class MarketReads:
    """Coalesce concurrent identical reads. Only the coordinator may publish."""

    def __init__(self) -> None:
        self._ready: dict[_Key, _Read] = {}
        self._owners: dict[_Key, tuple[_PreparedToolCall, float]] = {}
        self._condition = threading.Condition()

    def prompt_inputs(self, registry: ToolRegistry, ctx, inputs: dict[str, str]) -> dict:
        """Offer small, role-authorized results before a model asks for them.

        Re-validate the current scope using the receiving role's filtered
        registry. Never wait, dispatch a handler or replace supplied data.
        """
        from src.agent.llm_adapter import ToolCall
        from src.agent.tool_semantics import build_safe_model_tool_result

        if not ctx.stock_code:
            return {}
        values = {}
        for name, field in inputs.items():
            if name not in registry or ctx.data.get(field) is not None:
                continue
            if name == "get_stock_info" and ctx.data.get("fundamental_context") is not None:
                continue
            call = _prepare_runner_tool_call(
                tool_call=ToolCall("", name, {"stock_code": ctx.stock_code}),
                tool_registry=registry, stock_scope=ctx.meta.get("stock_scope"),
            )
            key = _key(call)
            with self._condition:
                item = self._ready.get(key) if key else None
                if not item or time.monotonic() >= item.expires:
                    continue
                raw = item.observation.result_str
            if len(raw) <= 4000:
                safe = build_safe_model_tool_result(
                    raw_result=json.loads(raw), raw_result_str=raw, ok=True, error_type=None, retriable=False,
                )
                values[field] = json.loads(safe)
        return values

    def acquire(self, call: _PreparedToolCall) -> Optional[_ToolExecutionObservation]:
        key = _key(call)
        if key is None:
            return None
        with self._condition:
            while key in self._owners:
                check_tool_execution()
                raise_if_stock_cancelled()
                self._condition.wait(timeout=0.05)
            check_tool_execution()
            raise_if_stock_cancelled()
            item = self._ready.get(key)
            if item and time.monotonic() < item.expires:
                obs = item.observation
                return replace(
                    obs, tool_call=call.tool_call, raw_result=json.loads(obs.result_str),
                    resolved_identity=call.identity, cached=True, duration=0.0,
                )
            self._ready.pop(key, None)
            self._owners[key] = (call, time.monotonic() + _TTL[call.semantic_tool_name])
            return None

    def finish(self, call: _PreparedToolCall, obs: Optional[_ToolExecutionObservation] = None) -> None:
        key = _key(call)
        if key is None:
            return
        with self._condition:
            owner = self._owners.get(key)
            if not owner or owner[0] is not call:
                return
            del self._owners[key]
            self._condition.notify_all()
            if not (obs and obs.ok and not obs.cached and isinstance(obs.raw_result, dict)
                    and obs.raw_result and len(obs.result_str) <= _MAX_CHARS
                    and time.monotonic() < owner[1]
                    and _usable_result(call.semantic_tool_name, obs.raw_result)):
                return
            # A handler may return values that fell back to str() serialization.
            try:
                if not isinstance(json.loads(obs.result_str), dict):
                    return
            except (ValueError, RecursionError):
                return
            if len(self._ready) >= _MAX_KEYS:
                self._ready.pop(next(iter(self._ready)))
            self._ready[key] = _Read(owner[1], call, replace(obs, raw_result=None))


current_market_reads: ContextVar[Optional[MarketReads]] = ContextVar("market_reads", default=None)


@contextmanager
def market_read_scope():
    """Copied worker contexts share this run's map, never a process-wide cache."""
    token = current_market_reads.set(MarketReads())
    try:
        yield
    finally:
        current_market_reads.reset(token)
