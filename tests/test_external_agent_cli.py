"""Linux process + DSA tool round trips with local, deterministic CLI fixtures."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import time

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from api.v1.endpoints import agent
from src.agent.external_cli import ExternalAgentCli, _decode_response
from src.agent.llm_adapter import LLMToolAdapter
from src.agent.runner import run_agent_loop
from src.agent.stock_scope import StockScope
from src.agent.tools.data_tools import get_realtime_quote_tool, get_stock_info_tool
from src.agent.tools.registry import ToolRegistry
from src.config import Config
from src.llm.backend_registry import EXTERNAL_AGENT_NAMES
from src.services.agent_chat_session_service import AgentChatSessionService
from src.storage import DatabaseManager

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Uses executable POSIX fixtures")

# Only the provider's executable is substituted. Use the real argv, stdin,
# output transport, permission policy, prompt, runner and child lifecycle.
_PROGRAM = r'''
import json, os, sys, time
from pathlib import Path
home = Path.home()
name = Path(sys.argv[0]).name
args = sys.argv[1:]
prompt = Path(args[args.index("--file")+1]).read_text() if name == "opencode" else sys.stdin.read()
task = json.loads(prompt.split("\n\n")[-1])
assert not any(k in os.environ for k in ("DSA_TEST_PRIVATE_KEY","OPENAI_API_KEY","ANTHROPIC_API_KEY"))
assert "HIDDEN_TRACE" not in prompt and "HIDDEN_TRACE" not in str(args)
assert "PAYLOAD_IN_STDIN" not in str(args)
if name == "codex":
    assert "--ignore-user-config" in args and "shell_tool" in args and "read-only" in args and "--ephemeral" in args
    assert "analytics.enabled=false" in args
elif name == "dsh":
    assert args[0] == "headless" and args[-1] == "-"
    denied = {row["id"] for row in json.loads(Path(args[2]).read_text()) if row.get("disabled")}
    assert {"tool-bash","tool-fs","tool-web","plugin-manager","tool-subagent"} <= denied
    assert os.environ["DEEPSEEK_API_KEY"] == "fixture-only"
    assert Path(os.environ["DSH_HOME"]).parent == Path.cwd()
elif name == "claude":
    assert "--safe-mode" in args and args[args.index("--tools")+1] == "" and "--no-session-persistence" in args
elif name == "opencode":
    assert "--standalone" in args and "--title" in args and "--archived" in args
    assert json.loads(Path("opencode.json").read_text())["permission"] == {"*":"deny"}
    assert Path(os.environ["OPENCODE_DB"]).parent == Path.cwd()
assert "DEEPSEEK_API_KEY" not in os.environ or name == "dsh"
tools = [tool["name"] for tool in task["tools"]]
assert "buy_stock" not in tools and "unknown_policy" not in tools
with (home / "runs").open("a") as f:
    f.write(json.dumps([name, str(Path.cwd()), os.getpid(), tools])+"\n")
plan = (home / "plan").read_text()
if plan == "login":
    print("Not logged in. PRIVATE_DETAILS",file=sys.stderr)
    sys.exit(1)
if plan == "block":
    time.sleep(20)
if plan == "broken":
    text = 'PRIVATE_DETAILS'
elif plan == "text":
    text = "text-only"
elif plan in {"mixed", "prefill", "parallel"}:
    symbol = "MSFT" if plan == "parallel" and "MSFT" in str(task["messages"]) else "AAPL"
    needed = {"dsh":["get_realtime_quote"], "opencode":["get_stock_info"],
              "claude":["get_stock_info","get_realtime_quote"],"codex":[]}[name]
    prefilled = plan in {"prefill", "parallel"} and name == "claude"
    if prefilled:
        assert "[Pre-fetched: realtime_quote]" in prompt and "[Pre-fetched: stock_info]" in prompt
        assert "31.5" in prompt
        if plan == "parallel":
            for field in ("realtime_quote", "stock_info"):
                data = next(m["content"] for m in task["messages"] if "[Pre-fetched: "+field+"]" in m["content"])
                assert json.JSONDecoder().raw_decode(data.split("[Pre-fetched: "+field+"]",1)[1].lstrip())[0]["code"] == symbol
    if needed and not prefilled and not any(m["role"] == "tool" for m in task["messages"]):
        text = json.dumps({"tool_calls":[{"name":t,"arguments":{"stock_code":symbol}} for t in needed]})
    elif needed:
        text = json.dumps({"final":{"signal":"hold","confidence":0.6,"risk_level":"low","risk_score":20,
                                    "veto_buy":False,"signal_adjustment":"none","flags":[],"reasoning":"fixture"}})
    else:
        text = json.dumps({"final":symbol if plan == "parallel" else "Synthetic multi-agent answer"})
elif plan == "tool" and not any(m["role"] == "tool" for m in task["messages"]):
    text = json.dumps({"tool_calls":[{"name":"get_realtime_quote","arguments":{"stock_code":"AAPL"}}]})
elif plan == "tool":
    assert task["messages"][-2]["tool_calls"][0]["id"] == task["messages"][-1]["tool_call_id"]
    text = json.dumps({"final":"received" if "31.5" in task["messages"][-1]["content"] else "guarded"})
else:
    text = json.dumps({"final":"Synthetic answer"})
if name == "codex":
    Path(args[args.index("--output-last-message")+1]).write_text(text)
elif name == "claude":
    print(json.dumps({"type":"result","subtype":"success","is_error":False,"result":text}))
elif name == "opencode":
    print(json.dumps({"type":"text","part":{"text":text}}))
    print(json.dumps({"type":"step_finish","part":{"reason":"stop"}}))
else:
    print(text)
'''


@pytest.fixture
def runtime(tmp_path: Path, monkeypatch):
    for exe in ("codex", "dsh", "opencode", "claude"):
        path = tmp_path / exe
        path.write_text(f"#!{sys.executable}\n" + _PROGRAM)
        path.chmod(0o700)
    (tmp_path / ".dsh").mkdir()
    (tmp_path / ".dsh/.env").write_text("DEEPSEEK_API_KEY=fixture-only\n")
    (tmp_path / "plan").write_text("tool")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("DSA_TEST_PRIVATE_KEY", "HIDDEN_TRACE")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "HIDDEN_TRACE")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "HIDDEN_TRACE")
    config = Config(stock_list=[], agent_backend="auto", generation_backend_timeout_seconds=5,
                    generation_backend_max_concurrency=2, local_cli_backend_max_concurrency=2)
    monkeypatch.setattr(agent, "get_config", lambda: config)
    fetches = []

    def fetch(stock_code):
        fetches.append(stock_code)
        return {"price": 31.5, "code": stock_code}

    registry = ToolRegistry()
    for tool in (get_realtime_quote_tool, get_stock_info_tool):
        registry.register(replace(tool, handler=fetch))
    registry.register(replace(get_stock_info_tool, name="buy_stock", category="action"))
    registry.register(replace(get_stock_info_tool, name="unknown_policy",
                              policy=replace(get_stock_info_tool.policy, policy_status="unknown")))
    monkeypatch.setattr("src.agent.factory.get_tool_registry", lambda config: registry)
    DatabaseManager.reset_instance()
    DatabaseManager(db_url=f"sqlite:///{tmp_path / 'agent.db'}")
    yield config, registry, fetches
    DatabaseManager.reset_instance()


def _runs():
    return [json.loads(line) for line in Path.home().joinpath("runs").read_text().splitlines()]


def _execute(config, registry, scope=None):
    return run_agent_loop(
        messages=[{"role": "system", "content": "test", "provider_blocks": ["HIDDEN_TRACE"]},
                  {"role": "user", "content": "PAYLOAD_IN_STDIN", "reasoning_content": "HIDDEN_TRACE"}],
        tool_registry=registry, llm_adapter=LLMToolAdapter(config), stock_scope=scope, max_steps=2,
        max_wall_clock_seconds=15,
    )


@pytest.mark.parametrize("backend", EXTERNAL_AGENT_NAMES)
def test_cli_round_trip_and_cleanup(runtime, backend):
    config, registry, fetches = runtime
    config.agent_backend = backend
    result = _execute(config, registry)
    assert result.success and result.provider == backend
    assert result.content == "received" and fetches == ["AAPL"]
    assert len(_runs()) == 2
    assert all(not Path(row[1]).exists() for row in _runs())


def test_stock_scope_guard_is_not_bypassed(runtime):
    config, registry, fetches = runtime
    config.agent_backend = "codex_cli"
    result = _execute(config, registry, StockScope(expected_stock_code="MSFT", allowed_stock_codes={"MSFT"}))
    assert result.success and result.content == "guarded"
    assert not fetches and result.tool_calls_log[0]["guarded"]


@pytest.mark.parametrize("raw", [
    "text", "[]", '{"final":""}', r'{"final":"\ud800"}', '{"final":"x","final":"y"}', '{"final":1e999}', '{"final":{"a":NaN}}',
    '{"final":"x","tool_calls":[]}', '{"tool_calls":[]}',
    '{"tool_calls":[{"name":"get_realtime_quote","arguments":{}}]}',
    '{"tool_calls":[{"name":"get_realtime_quote","arguments":{"stock_code":false}}]}',
    '{"tool_calls":[{"name":"get_realtime_quote","arguments":{"stock_code":"AAPL","other":1}}]}',
    '{"tool_calls":[{"name":"get_realtime_quote","arguments":{"stock_code":"AAPL"}},'
    '{"name":"buy_stock","arguments":{}}]}',
    json.dumps({"tool_calls": [{"name": "get_realtime_quote", "arguments": {"stock_code": "AAPL"}}] * 9}),
])
def test_invalid_protocol_rejects_whole_batch(raw):
    with pytest.raises(ValueError):
        _decode_response(raw, [get_realtime_quote_tool.to_openai_tool()["function"]], "codex_cli")


@pytest.mark.parametrize("plan,expected", [("login", "login_required"), ("broken", "protocol_error")])
def test_no_provider_fallback_or_stderr_exposure(runtime, plan, expected):
    config, registry, fetches = runtime
    Path.home().joinpath("plan").write_text(plan)
    config.agent_backend = "claude_code_cli"
    result = _execute(config, registry)
    assert not result.success and result.error_code == expected
    assert "PRIVATE_DETAILS" not in str(result) and not fetches
    assert len(_runs()) == 1


def test_agent_text_path_and_prompt_limit(runtime):
    config, *_ = runtime
    config.agent_backend = "dsh_cli"
    Path.home().joinpath("plan").write_text("text")
    adapter = LLMToolAdapter(config)
    assert adapter.call_text([{"role": "user", "content": "text"}]).content == "text-only"
    assert adapter.call_text([{"role": "user", "content": "x" * 2100000}]).error_code == "resource_limit_exceeded"
    assert len(_runs()) == 1


def test_queue_deadline_never_launches_late_child(runtime):
    config, *_ = runtime
    config.local_cli_backend_max_concurrency = 1
    Path.home().joinpath("plan").write_text("block")
    cli = ExternalAgentCli(config, "codex_cli")
    with ThreadPoolExecutor(max_workers=1) as worker:
        first = worker.submit(cli.complete, [], [], 1.0)
        for _ in range(100):
            if (Path.home() / "runs").exists():
                break
            time.sleep(0.005)
        assert not first.done()
        assert cli.complete([], [], 0.1).error_code == "timeout"
        assert first.result(timeout=4).error_code == "timeout"
    assert len(_runs()) == 1
    assert not Path(_runs()[0][1]).exists()


def test_http_catalog_and_overrides_are_request_local(runtime):
    config, *_ = runtime
    app = FastAPI()
    app.include_router(agent.router)
    client = TestClient(app)
    original = client.get("/status").json()
    response = client.get("/status?include_options=true")
    assert response.status_code == 200 and "options" not in original
    status = response.json()
    assert [row["backend"] for row in status["options"]] == ["litellm", *EXTERNAL_AGENT_NAMES]
    assert status["mode"] == "single" and status["cli_concurrency"] == 2
    assert not Path.home().joinpath("runs").exists()
    Path.home().joinpath("plan").write_text("plain")
    reply = client.post("/chat", json={"message": "Hello", "backend": "dsh_cli", "mode": "single"})
    assert reply.status_code == 200
    assert reply.json()["content"] == "Synthetic answer" and reply.json()["backend"] == "dsh_cli"
    assert reply.json()["duration_ms"] > 0 and reply.json()["reused_reads"] == 0
    assert config.agent_backend == "auto" and config.agent_arch == "single"


@pytest.mark.parametrize("options", [
    {"backend": "arbitrary"}, {"backend": "codex_app_server"}, {"mode": "arbitrary"},
    {"role_backends": {"fake": "dsh_cli"}}, {"role_backends": {"risk": "external"}},
])
def test_no_freeform_backends(options):
    with pytest.raises(ValidationError):
        agent.ChatRequest(message="AAPL", **options)


def test_rejects_unavailable_or_inactive_choices_before_acceptance(runtime):
    config, *_ = runtime
    Path.home().joinpath("dsh").unlink()
    for mode, code in (("full", "command_not_found"), ("quick", "inactive_role")):
        request = agent.ChatRequest(message="AAPL", backend="codex_cli", mode=mode, role_backends={"risk": "dsh_cli"})
        with pytest.raises(HTTPException) as caught:
            agent._resolve_chat_runtime(request)
        assert caught.value.detail["error"] == code
    config.agent_mode = False
    config._agent_mode_explicit = True
    with pytest.raises(HTTPException) as caught:
        agent._resolve_chat_runtime(agent.ChatRequest(message="AAPL", backend="codex_cli"))
    assert caught.value.detail["error"] == "agent_mode_disabled"
    assert not Path.home().joinpath("runs").exists()


@pytest.mark.parametrize("plan,calls", [("mixed", 7), ("prefill", 6)])
def test_wire_role_assignment_and_accepted_market_reads(runtime, plan, calls):
    config, _, fetches = runtime
    Path.home().joinpath("plan").write_text(plan)
    roles = {"technical": "dsh_cli", "intel": "opencode_cli", "risk": "claude_code_cli"}
    request = agent.ChatRequest(message="分析 AAPL", backend="codex_cli", mode="full", role_backends=roles)

    async def run():
        response = await agent.agent_chat_stream(request, session_service=AgentChatSessionService())
        return [json.loads(row.removeprefix("data: ")) async for row in response.body_iterator]

    events = asyncio.run(run())
    assert events[0]["type"] == "accepted" and events[0]["role_backends"] == roles
    assert events[0]["mode"] == "full"
    stages = {row["stage"]: row["backend"] for row in events if row["type"] == "stage_start"}
    assert stages == {**roles, "decision": "codex_cli"}
    assert events[-1]["success"] and events[-1]["content"] == "Synthetic multi-agent answer"
    assert events[-1]["duration_ms"] > 0 and events[-1]["reused_reads"] == 2
    assert fetches == ["AAPL", "AAPL"]
    assert len(_runs()) == calls and config.agent_role_backends == {} and config.agent_arch == "single"


def test_concurrent_stream_and_rest_keep_role_assignments_and_market_reads_separate(runtime):
    config, _, fetches = runtime
    Path.home().joinpath("plan").write_text("parallel")
    app = FastAPI()
    app.include_router(agent.router)
    roles = {"technical": "dsh_cli", "intel": "opencode_cli"}

    def ask(symbol):
        stream = symbol == "AAPL"
        main = "codex_cli" if stream else "claude_code_cli"
        overrides = {"risk": "claude_code_cli"} if stream else {"decision": "codex_cli"}
        with TestClient(app) as client:
            response = client.post("/chat/stream" if stream else "/chat", json={
                "session_id": symbol, "message": f"分析 {symbol}", "mode": "full",
                "backend": main, "role_backends": {**roles, **overrides},
            })
            assert response.status_code == 200
            if stream:
                events = [json.loads(row[6:]) for row in response.text.splitlines() if row.startswith("data: ")]
                assert events[0]["role_backends"] == {**roles, **overrides}
                result = events[-1]
            else:
                result = response.json()
                assert result["role_backends"] == {**roles, **overrides}
            assert result["success"] and result["backend"] == main and result["reused_reads"] == 2
            assert result["content"] == symbol
            messages = client.get(f"/chat/sessions/{symbol}").json()["messages"]
            assert len(messages) == 2 and messages[-1]["content"] == symbol

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(ask, ["AAPL", "MSFT"]))
    assert sorted(fetches) == ["AAPL", "AAPL", "MSFT", "MSFT"]
    assert not config.agent_role_backends and config.agent_arch == "single" and config.agent_backend == "auto"


def test_policy_cannot_be_dropped_or_pinned_model_redirected(runtime):
    config, *_ = runtime
    config.agent_arch = "multi"
    config.agent_orchestrator_mode = "full"
    config.agent_litellm_model = "openai/fixture"
    config.agent_role_policy = '{"max_calls":4,"intel":{"model":"openai/fixture"}}'
    assert not agent._chat_options(config).single_allowed
    for opts, code in (({"mode": "single"}, "role_policy_required"),
                       ({"role_backends": {"intel": "dsh_cli"}}, "role_model_pinned")):
        with pytest.raises(HTTPException) as caught:
            agent._resolve_chat_runtime(agent.ChatRequest(message="AAPL", backend="codex_cli", **opts))
        assert caught.value.detail["error"] == code
    assert not Path.home().joinpath("runs").exists()


def test_external_available_without_native_route(runtime):
    config, *_ = runtime
    config.agent_mode = True
    config._agent_mode_explicit = True
    status = agent._chat_options(config)
    assert not status.available and status.error_code == "capability_unsupported"
    assert all(option.available for option in status.options if option.backend in EXTERNAL_AGENT_NAMES)


@pytest.mark.parametrize(("mode", "workers"), [("single", 1), ("full", 2)])
def test_stream_disconnect_stops_children_without_persisting_a_failure(runtime, mode, workers):
    Path.home().joinpath("plan").write_text("block")
    request = agent.ChatRequest(message="分析 AAPL", session_id="stopped", backend="codex_cli", mode=mode)
    service = AgentChatSessionService()

    async def disconnect():
        response = await agent.agent_chat_stream(request, session_service=service)
        stream = response.body_iterator
        assert '"accepted"' in await anext(stream)
        await asyncio.wait_for(anext(stream), timeout=4)
        for _ in range(200):
            if Path.home().joinpath("runs").exists() and len(_runs()) == workers:
                break
            await asyncio.sleep(0.01)
        assert len(_runs()) == workers
        await asyncio.wait_for(stream.aclose(), timeout=3)

    asyncio.run(disconnect())
    for _, directory, pid, _ in _runs():
        assert not Path(directory).exists()
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    messages = service.get_session_detail("stopped", 10).messages
    assert [(row["role"], row["content"]) for row in messages] == [("user", "分析 AAPL")]
