"""Discovery and real JSON-RPC stdio against the optional MCP SDK."""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from src.gateway.mcp import GatewayMcpSurface
from src.gateway.settings import GatewayError
from src.mcp_server import _register_call_tool, main


def test_mcp_no_credentials_no_start(gateway, monkeypatch):
    monkeypatch.delenv("DSA_GATEWAY_CLIENT_KEY", raising=False)
    with pytest.raises(GatewayError):
        GatewayMcpSurface()
    with pytest.raises(SystemExit):
        main(["--gateway", "--include-macro"])


def test_mcp_discovery_omits_unavailable_tools_and_rechecks_scope(gateway, monkeypatch):
    monkeypatch.setenv("DSA_GATEWAY_CLIENT_KEY", gateway.keys["READER"])
    surface = GatewayMcpSurface()
    assert "dsa_confirm" not in {t["name"] for t in surface.list_tools()}
    assert surface.list_resources() == []
    reader = {item["name"]: item for item in surface.list_tools()}
    assert reader["dsa_quote"]["annotations"] == {"readOnlyHint": True, "openWorldHint": True}
    assert reader["dsa_providers"]["annotations"] == {"readOnlyHint": True, "openWorldHint": False}
    assert reader["dsa_quote"]["outputSchema"]["type"] == "object"
    assert surface.call_tool("dsa_positions", {"account_id": 1}) == {"ok": False, "error": "tool_not_allowed"}
    assert surface.call_tool("dsa_help", {"action": "positions"})["error"] == "invalid_command"
    assert surface.call_tool("dsa_providers", {})["result"]["mode"] == "paper"
    monkeypatch.setenv("DSA_GATEWAY_CLIENT_KEY", gateway.keys["OWNER"])
    owner = {item["name"]: item for item in surface.list_tools()}
    assert owner["dsa_confirm"]["annotations"] == {
        "readOnlyHint": False,
        "openWorldHint": True,
        "destructiveHint": True,
        "idempotentHint": True,
    }
    for tool in ("dsa_notify_preview", "dsa_trade_preview"):
        annotation = owner[tool]["annotations"]
        assert not annotation["readOnlyHint"] and not annotation["openWorldHint"]
        assert not annotation["destructiveHint"] and annotation["idempotentHint"]
    assert not owner["dsa_cancel"]["annotations"]["openWorldHint"]
    assert surface.call_tool("dsa_confirm", {"code": "0" * 16})["error"] == "invalid_command"
    preview = surface.call_tool(
        "dsa_notify_preview", {"destination": "email", "text": "Approval test", "request_id": "a1"}
    )
    assert preview["ok"] and preview["result"]["state"] == "pending"
    assert (
        surface.call_tool("dsa_cancel", {"code": preview["result"]["code"], "request_id": "a2"})["result"]["state"]
        == "cancelled"
    )
    monkeypatch.delenv("DSA_GATEWAY_OWNER")
    assert not surface.call_tool("dsa_providers")["ok"]
    gateway.outbox.assert_not_called()


def test_sdk_with_validate_input_and_iterable_result_wrapper_preserves_errors():
    # 1.15 exposes validate_input but its decorator treats typed results as
    # iterables, dropping the error flag and JSON. No version sniffing needed.
    class RewrappingServer:
        def __init__(self):
            self.request_handlers = {}

        def call_tool(self, *, validate_input=True):
            raise AssertionError("The SDK would re-wrap this typed result")

    server = RewrappingServer()
    types = SimpleNamespace(CallToolRequest=object(), ServerResult=lambda result: result)

    async def reply(name, arguments):
        assert name == "dsa_positions" and arguments == {}
        return SimpleNamespace(isError=True, structuredContent={"ok": False, "error": "tool_not_allowed"})

    _register_call_tool(server, reply, types)
    request = SimpleNamespace(params=SimpleNamespace(name="dsa_positions", arguments=None))
    result = asyncio.run(server.request_handlers[types.CallToolRequest](request))
    assert result.isError and result.structuredContent["error"] == "tool_not_allowed"


def test_sdk_stdio_discovery_and_paper_operations(gateway):
    mcp = pytest.importorskip("mcp")
    from mcp.client.stdio import stdio_client

    async def exchange():
        server = mcp.StdioServerParameters(
            command=sys.executable,
            args=["-m", "src.mcp_server", "--gateway"],
            env={**gateway.environ, "DSA_GATEWAY_CLIENT_KEY": gateway.keys["READER"], "PYTHONDONTWRITEBYTECODE": "1"},
        )
        async with stdio_client(server) as (read, write):
            async with mcp.ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = {tool.name for tool in tools.tools}
                assert "dsa_quote" in names and "dsa_trade_preview" not in names
                quote = next(tool for tool in tools.tools if tool.name == "dsa_quote")
                if "annotations" in type(quote).model_fields:
                    assert quote.annotations.readOnlyHint and quote.annotations.openWorldHint
                if "outputSchema" in type(quote).model_fields:
                    assert quote.outputSchema["type"] == "object"
                assert (await session.list_resources()).resources == []
                reply = await session.call_tool("dsa_providers", {})
                assert not reply.isError
                if "structuredContent" in type(reply).model_fields:
                    assert reply.structuredContent == json.loads(reply.content[0].text)
                result = json.loads(reply.content[0].text)["result"]
                assert result["mode"] == "paper" and "walk_forward" in result["strategies"]
                denied = await session.call_tool("dsa_positions", {"account_id": 1})
                assert denied.isError
                if "structuredContent" in type(denied).model_fields:
                    assert denied.structuredContent == {"ok": False, "error": "tool_not_allowed"}
                assert json.loads(denied.content[0].text)["error"] == "tool_not_allowed"

    asyncio.run(asyncio.wait_for(exchange(), timeout=45))
