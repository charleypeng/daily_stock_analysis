"""Exercise the run-scoped read cache through the actual runner and guards."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import replace
import json
from threading import Barrier, Event

import pytest

from src.agent.llm_adapter import ToolCall
from src.agent.protocols import AgentContext
from src.agent.runner import _execute_tools
from src.agent.stock_scope import StockScope
from src.agent.tools import market_reads
from src.agent.tools.data_tools import get_realtime_quote_tool
from src.agent.tools.market_reads import current_market_reads, market_read_scope
from src.agent.tools.registry import ToolRegistry


def _registry(handler, **changes):
    registry = ToolRegistry()
    registry.register(replace(get_realtime_quote_tool, handler=handler, **changes))
    return registry


def _read(registry, call_id="first", stock="AAPL", scope=None, timeout=3, name="get_realtime_quote"):
    log, events = [], []
    call = ToolCall(call_id, name, {"stock_code": stock})
    result = _execute_tools([call], registry, 1, events.append, log, stock_scope=scope,
                            tool_call_timeout_seconds=timeout)
    assert result[0]["tc"] is call
    assert log[0]["tool_call_id"] == call_id
    assert events[-1]["type"] == "tool_done"
    assert bool(events[-1].get("cached")) == log[0]["cached"]
    return log[0], json.loads(result[0]["result_str"])


def test_parallel_read_shared_by_one_run_only():
    entered = Barrier(2)
    release = Event()
    calls = []

    def fetch(stock_code):
        calls.append(stock_code)
        assert release.wait(4)
        return {"price": len(calls)}

    def query(label):
        entered.wait(3)
        return _read(registry, label)

    registry = _registry(fetch)
    with market_read_scope(), ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(copy_context().run, query, label) for label in ("tech", "risk")]
        release.set()
        results = [item.result(timeout=5) for item in futures]
        assert sorted(log["cached"] for log, _ in results) == [False, True]
        assert [payload["price"] for _, payload in results] == [1, 1]
        assert _read(registry, "third")[0]["cached"]
        assert _read(registry, stock="MSFT")[1]["price"] == 2
        with market_read_scope():
            assert _read(registry)[1]["price"] == 3
        assert _read(registry)[1]["price"] == 1
    assert current_market_reads.get() is None
    with market_read_scope():
        assert _read(registry)[1]["price"] == 4
    assert calls == ["AAPL", "MSFT", "AAPL", "AAPL"]


def test_filter_and_handler_are_enforced_even_when_an_earlier_read_matches():
    registry = _registry(lambda stock_code: {"price": 1})
    other = _registry(lambda stock_code: {"price": 2})
    aapl = StockScope(expected_stock_code="AAPL", allowed_stock_codes={"AAPL"})
    msft = StockScope(expected_stock_code="MSFT", allowed_stock_codes={"MSFT"})
    with market_read_scope():
        assert not _read(registry)[0]["cached"]
        assert not _read(registry, scope=aapl)[0]["cached"]
        assert _read(registry, scope=aapl)[0]["cached"]
        assert _read(other, scope=aapl)[1]["price"] == 2
        guarded, _ = _read(registry, scope=msft)
        assert guarded["guarded"] and not guarded["success"]


@pytest.mark.parametrize("value", [
    {"error": "unavailable"}, {"status": "partial"}, {"is_stale": True}, {"timeout": True},
    {"source": "db_cache_stale"}, {"partial_cache": True}, {"is_unverified_for_session": True},
    {"fundamental_context": {"status": "partial"}},
    {"success": False}, {"price": None}, {"data": "a" * 65537},
])
def test_rejected_reads_are_not_shared(value):
    replies = iter([{"price": 1, **value}, {"price": 2}])
    registry = _registry(lambda stock_code: next(replies))
    with market_read_scope():
        _read(registry)
        assert _read(registry)[1] == {"price": 2}


@pytest.mark.parametrize("name,changes", [
    ("search_stock_news", {}), ("get_portfolio", {}), ("get_memory", {}),
    ("get_realtime_quote", {"policy": replace(get_realtime_quote_tool.policy, permissions=["private:read"])}),
    ("get_realtime_quote", {"category": "action"}),
    ("get_realtime_quote", {"policy": replace(get_realtime_quote_tool.policy, read_only=False)}),
])
def test_nonmarket_tools_are_excluded(name, changes):
    replies = iter([1, 2])
    registry = _registry(lambda stock_code: {"price": next(replies)}, name=name, **changes)
    with market_read_scope():
        assert _read(registry, name=name)[1] == {"price": 1}
        assert _read(registry, name=name)[1] == {"price": 2}


def test_prompt_reuse_respects_scope_and_destination_permissions():
    calls = []

    def fetch(stock_code):
        calls.append(stock_code)
        return {"price": 22, "diagnostic": "unused"}

    registry = _registry(fetch)
    ctx = AgentContext(query="sample", stock_code="AAPL")
    fields = {"get_realtime_quote": "realtime_quote"}
    with market_read_scope():
        reads = current_market_reads.get()
        assert reads.prompt_inputs(registry, ctx, fields) == {}
        _read(registry)
        assert reads.prompt_inputs(registry, ctx, fields)["realtime_quote"]["price"] == 22
        assert not reads.prompt_inputs(ToolRegistry(), ctx, fields)
        assert not reads.prompt_inputs(registry, replace(ctx, stock_code="MSFT"), fields)
        assert not reads.prompt_inputs(registry, replace(ctx, data={"realtime_quote": {"price": 55}}), fields)
        assert not ctx.data and calls == ["AAPL"]


def test_quote_age_counts_from_start_and_does_not_refresh_on_hit(monkeypatch):
    now = [0]
    monkeypatch.setattr(market_reads, "time", type("Clock", (), {"monotonic": staticmethod(lambda: now[0])}))

    def fetch(stock_code):
        now[0] += 6
        return {"price": now[0]}

    registry = _registry(fetch)
    with market_read_scope():
        assert _read(registry)[1]["price"] == 6
        now[0] = 9
        assert _read(registry)[0]["cached"]
        now[0] = 10
        assert _read(registry)[1]["price"] == 16


def test_late_result_cannot_replace_accepted_retry():
    started, release, finished = Event(), Event(), Event()

    def fetch(stock_code):
        if not started.is_set():
            started.set()
            release.wait(4)
            finished.set()
            return {"price": 1}
        return {"price": 2}

    registry = _registry(fetch)
    with market_read_scope():
        try:
            assert _read(registry, timeout=0.15)[0]["timeout"]
            assert started.is_set()
            assert _read(registry, "retry")[1]["price"] == 2
        finally:
            release.set()
        assert finished.wait(2)
        assert _read(registry, "next")[1]["price"] == 2
