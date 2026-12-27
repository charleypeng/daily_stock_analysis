"""Real FastAPI middleware, independently provisioned identities and webhook receipts."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from pathlib import Path

import pytest

from src.gateway.settings import GatewayError, load_settings

BASE = "/api/gateway/v1"
COMMAND = BASE + "/commands"


def test_default_off_and_browser_cookie_never_substitutes_for_token(gateway, monkeypatch):
    from api.middlewares import auth

    client = gateway.client
    monkeypatch.setattr(auth, "is_auth_enabled", lambda: True)
    assert client.get("/api/v1/quant/providers", headers=gateway.reader).status_code == 401
    assert client.get(BASE + "/tools", headers=gateway.reader).status_code == 200
    monkeypatch.setattr(auth, "verify_session", lambda value: True)
    client.cookies.set(auth.COOKIE_NAME, "test-session")
    assert client.get(BASE + "/tools").status_code == 401
    monkeypatch.delenv("AGENT_GATEWAY_CONFIG")
    for route in ["/tools", "/commands", "/webhook/owner", "/callbacks/whatsapp"]:
        response = client.get(BASE + route) if route == "/tools" else client.post(BASE + route, json={})
        assert response.status_code == 404 and response.json()["error"] == "gateway_disabled"


def test_tools_are_scoped_and_openapi_describes_commands(gateway):
    client = gateway.client
    reader = client.get(BASE + "/tools", headers=gateway.reader)
    assert reader.headers["cache-control"] == "no-store"
    names = {tool["name"] for tool in reader.json()["tools"]}
    assert {"dsa_quote", "dsa_research", "dsa_depth", "dsa_trades"} <= names and "dsa_positions" not in names
    assert names.isdisjoint({"dsa_notify_preview", "dsa_trade_preview", "dsa_confirm", "dsa_cancel"})
    owner = client.get(BASE + "/tools", headers=gateway.owner)
    tools = {item["name"]: item for item in owner.json()["tools"]}
    assert "dsa_positions" in tools and "request_id" in tools["dsa_confirm"]["inputSchema"]["required"]
    assert tools["dsa_confirm"]["annotations"]["destructiveHint"]
    assert tools["dsa_quote"]["annotations"]["readOnlyHint"]
    assert "result" in tools["dsa_quote"]["outputSchema"]["properties"]
    published = json.loads(
        (Path(__file__).resolve().parents[2] / "docs/architecture/api_spec.json").read_text(encoding="utf-8")
    )
    runtime = client.app.openapi()
    assert {k: v for k, v in published["paths"].items() if k.startswith(BASE)} == {
        k: v for k, v in runtime["paths"].items() if k.startswith(BASE)
    }
    for model in ("TradePreview", "NotifyPreview", "GatewayResult", "GatewayFailure"):
        assert published["components"]["schemas"][model] == runtime["components"]["schemas"][model]
    schema = runtime["paths"][COMMAND]["post"]
    assert schema["security"] and "requestBody" in schema
    assert not gateway.keys["OWNER"] in owner.text
    assert (
        client.post(COMMAND, headers=gateway.reader, json={"action": "providers"}).json()["result"]["mode"] == "paper"
    )
    assert (
        client.post(COMMAND, headers=gateway.reader, json={"action": "positions", "account_id": 1}).status_code == 403
    )
    assert client.post(COMMAND, headers=gateway.owner, json={"action": "positions", "account_id": 2}).status_code == 403


def test_preview_and_confirm_using_only_rest(gateway):
    order = dict(
        action="trade_preview",
        account_id=1,
        symbol="AAPL",
        side="buy",
        quantity=2,
        price=100.25,
        trade_date="2025-03-19",
    )
    client = gateway.client
    assert client.post(COMMAND, headers=gateway.owner, json=order).json()["error"] == "idempotency_key_required"
    preview = client.post(COMMAND, headers={**gateway.owner, "Idempotency-Key": "1"}, json=order).json()["result"]
    assert preview["state"] == "pending" and preview["expires_in"] == 300
    action = {"action": "confirm", "code": preview["code"]}
    headers = {**gateway.owner, "Idempotency-Key": "2"}
    assert client.post(COMMAND, headers=headers, json=action).json()["result"]["state"] == "recorded"
    assert client.post(COMMAND, headers=headers, json=action).json()["result"]["previous"] == "recorded"
    positions = client.post(COMMAND, headers=gateway.owner, json={"action": "positions", "account_id": 1}).json()[
        "result"
    ]
    assert positions["positions"][0]["total_cost"] == 200.5
    gateway.outbox.assert_not_called()


def test_malformed_inputs_are_bounded_and_private(gateway):
    for body in [
        {"action": "notify_preview", "text": "private", "destination": "friends"},
        {"action": "quote", "symbol": "BTC", "token": "private"},
        {"action": "confirm", "code": "private"},
        {"action": "buy", "symbol": "private"},
    ]:
        response = gateway.client.post(COMMAND, headers=gateway.owner, json=body)
        assert response.status_code == 422 and "private" not in response.text and "detail" not in response.text
    huge = gateway.client.post(COMMAND, headers=gateway.owner, json={"action": "help", "extra": "x" * 66000})
    assert huge.status_code == 413
    assert (
        gateway.client.post(COMMAND, json={"action": "help"}, headers={"Authorization": "Bearer invalid"}).status_code
        == 401
    )


def signed(gateway, *, body=b'{"action":"providers"}', when=None, key="sample.1"):
    timestamp = str(when or int(time.time()))
    digest = hmac.new(
        gateway.keys["SIGN"].encode(), f"owner.{timestamp}.{key}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return {"X-DSA-Timestamp": timestamp, "X-DSA-Signature": "sha256=" + digest, "Idempotency-Key": key}


def test_signed_webhook_exact_bytes_skew_and_idempotency(gateway):
    path = BASE + "/webhook/owner"
    client = gateway.client
    data = b'{"action":"providers"}'
    headers = signed(gateway)
    assert client.post(path, headers=headers, content=data + b" ").status_code == 401
    assert client.post(path, headers={**headers, "Idempotency-Key": "altered"}, content=data).status_code == 401
    assert client.post(path, headers=signed(gateway, when=int(time.time()) - 301), content=data).status_code == 401
    assert client.post(path, headers=headers, content=data).json()["result"]["mode"] == "paper"
    assert client.post(path, headers=headers, content=data).json()["result"]["state"] == "duplicate"
    changed = b'{"action":"help"}'
    assert client.post(path, headers=signed(gateway, body=changed), content=changed).status_code == 409
    assert client.post(BASE + "/webhook/reader", headers=headers, content=data).status_code == 401


def test_settings_validation_compartmentalizes_unavailable_credentials(gateway, monkeypatch):
    monkeypatch.delenv("DSA_GATEWAY_TG")
    monkeypatch.delenv("DSA_GATEWAY_OWNER")
    assert gateway.client.get(BASE + "/tools", headers=gateway.owner).status_code == 401
    assert gateway.client.get(BASE + "/tools", headers=gateway.reader).status_code == 200
    monkeypatch.setenv("DSA_GATEWAY_TG", gateway.keys["READER"])
    with pytest.raises(GatewayError, match="invalid_gateway_config"):
        load_settings()
    monkeypatch.delenv("DSA_GATEWAY_TG")
    principal = gateway.settings["principals"][1]
    for field, bad in [
        ("contacts", {"email": "OWNER@example.com"}),
        ("token_env", "DATABASE_PATH"),
        ("secret", "private"),
        ("scopes", ["ledger:write"]),
    ]:
        gateway.path.write_text(
            json.dumps(
                {**gateway.settings, "principals": [gateway.settings["principals"][0], {**principal, field: bad}]}
            )
        )
        with pytest.raises(GatewayError, match="invalid_gateway_config"):
            load_settings()


def test_rate_limit_is_per_identity(gateway):
    for _ in range(30):
        assert gateway.client.post(COMMAND, headers=gateway.reader, json={"action": "help"}).status_code == 200
    assert gateway.client.post(COMMAND, headers=gateway.reader, json={"action": "help"}).status_code == 429
    assert gateway.client.post(COMMAND, headers=gateway.owner, json={"action": "help"}).status_code == 200


def test_callback_access_log_drops_challenge_query(gateway):
    logger = logging.getLogger("uvicorn.access")
    record = logger.makeRecord(
        logger.name,
        logging.INFO,
        "",
        0,
        '%s "%s %s HTTP/%s" %d',
        ("client", "GET", BASE + "/callbacks/whatsapp?hub.verify_token=private", "1.1", 200),
        None,
    )
    assert logger.filter(record)
    assert "private" not in record.getMessage() and "whatsapp" in record.getMessage()


def test_scoped_machine_stream_bounds_session_and_reauthenticates(gateway, monkeypatch):
    async def sample(self, *args):
        yield "session", {"source": "kraken"}
        yield "tick", {"price": 10}

    path = BASE + "/stream"
    monkeypatch.setattr("api.v1.endpoints.quant.TickHub.events", sample)
    assert gateway.client.get(path, params={"symbol": "BTC"}).status_code == 401
    assert gateway.client.get(path, headers=gateway.reader, params={"symbol": "AAPL"}).status_code == 422
    request = dict(headers=gateway.reader, params={"symbol": "BTC", "provider": "kraken"})
    response = gateway.client.get(path, **request)
    assert response.headers["content-type"].startswith("text/event-stream") and "event: tick" in response.text
    from types import SimpleNamespace

    timer = iter([1, 2, 302])
    monkeypatch.setattr("api.v1.endpoints.quant.time", SimpleNamespace(monotonic=lambda: next(timer)))
    response = gateway.client.get(path, **request)
    assert "reauthenticate" in response.text and "event: tick" not in response.text
    gateway.settings["principals"][1]["scopes"] = []
    gateway.path.write_text(json.dumps(gateway.settings))
    assert gateway.client.get(path, **request).status_code == 403


def test_late_machine_subscription_receives_session_metadata():
    import asyncio
    from contextlib import aclosing

    from data_provider.bitcoin import Coinbase
    from src.core.tick_replay import TickPlan
    from src.services.market_feed_service import MarketFeedService
    from src.services.tick_stream_service import TickHub
    from tests.test_tick_replay import NOW, event

    async def scenario():
        cb = Coinbase()
        signal = asyncio.Event()

        async def trades(_):
            yield event(1)
            await signal.wait()
            yield event(2)
            await asyncio.Event().wait()

        cb.trades = trades
        hub = TickHub(MarketFeedService([cb]), clock=lambda: NOW)
        async with aclosing(hub.events("BTC", "auto", TickPlan())) as original:
            assert (await anext(original))[0] == "session"
            assert (await anext(original))[0] == "tick"
            async with aclosing(hub.events("BTC-USD", "auto", TickPlan())) as joined:
                name, meta = await anext(joined)
                assert name == "session" and meta["joined"] and meta["source"] == "coinbase"
                assert len(hub.rooms) == 1
        assert not hub.rooms

    asyncio.run(asyncio.wait_for(scenario(), timeout=3))


@pytest.mark.parametrize("name", ["agent-gateway.md", "agent-gateway_EN.md"])
def test_documented_permission_files_parse(name):
    from src.gateway.settings import GatewaySettings

    doc = (Path(__file__).resolve().parents[2] / "docs" / name).read_text(encoding="utf-8")
    examples = [s.split("```", 1)[0] for s in doc.split("```json\n")[1:]]
    assert len(examples) == 2
    reader, operator = (GatewaySettings.model_validate_json(section) for section in examples)
    assert reader.principals[0].scopes == {"market:read"}
    assert operator.principals[0].destinations == {"email", "telegram", "whatsapp", "wechat"}
