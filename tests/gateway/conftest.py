"""Self-contained gateway with disposable accounts. No live provider calls."""

from __future__ import annotations

import base64
import json
import secrets
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from src.config import Config
from src.gateway.service import limiter
from src.services.portfolio_service import PortfolioService
from src.storage import DatabaseManager


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    from api.app import create_app
    from src.gateway import callbacks, delivery

    database = tmp_path / "ledger.db"
    env = tmp_path / "config.env"
    env.write_text(f"DATABASE_PATH={database}\n")
    path = tmp_path / "gateway.json"
    keys = {
        name: secrets.token_hex(20)
        for name in ("OWNER", "READER", "SIGN", "TG", "WA_APP", "WA_ACCESS", "WA_VERIFY", "WX_APP")
    }
    keys["WX_TOKEN"] = secrets.token_hex(14)
    keys["WX_ENCODING"] = base64.b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    settings = {
        "principals": [
            {
                "id": "owner",
                "token_env": "DSA_GATEWAY_OWNER",
                "signing_secret_env": "DSA_GATEWAY_SIGN",
                "accounts": [1],
                "contacts": {
                    "telegram": "12345",
                    "email": "owner@example.com",
                    "whatsapp": "15555550123",
                    "wechat": "test_openid",
                },
                "scopes": ["market:read", "portfolio:read", "ledger:write", "notify:send"],
                "destinations": ["email", "telegram", "whatsapp", "wechat"],
            },
            {"id": "reader", "token_env": "DSA_GATEWAY_READER"},
        ],
        "telegram": {"secret_env": "DSA_GATEWAY_TG"},
        "whatsapp": {
            "phone_number_id": "111111",
            "graph_version": "v20.0",
            "app_secret_env": "DSA_GATEWAY_WA_APP",
            "access_token_env": "DSA_GATEWAY_WA_ACCESS",
            "verify_token_env": "DSA_GATEWAY_WA_VERIFY",
        },
        "wechat": {
            "app_id": "test_app",
            "app_secret_env": "DSA_GATEWAY_WX_APP",
            "token_env": "DSA_GATEWAY_WX_TOKEN",
            "encoding_key_env": "DSA_GATEWAY_WX_ENCODING",
        },
        "email": {"imap_host": "imap.example.com", "folder": "DSA"},
    }
    path.write_text(json.dumps(settings))
    environ = {
        "AGENT_GATEWAY_CONFIG": str(path),
        "DATABASE_PATH": str(database),
        "ENV_FILE": str(env),
        "REPORT_LANGUAGE": "zh",
        **{f"DSA_GATEWAY_{k}": v for k, v in keys.items()},
    }
    for key, value in environ.items():
        monkeypatch.setenv(key, value)
    Config.reset_instance()
    DatabaseManager.reset_instance()
    limiter._history.clear()
    service = PortfolioService()
    service.create_account(name="Demo account", broker=None, market="us", base_currency="USD")
    outbox = MagicMock(return_value=True)
    monkeypatch.setattr(delivery, "send", outbox)
    monkeypatch.setattr(callbacks, "send", outbox)
    client = TestClient(create_app(static_dir=tmp_path / "static"))
    try:
        yield SimpleNamespace(
            settings=settings,
            keys=keys,
            path=path,
            environ=environ,
            client=client,
            outbox=outbox,
            portfolio=service,
            owner={"Authorization": "Bearer " + keys["OWNER"]},
            reader={"Authorization": "Bearer " + keys["READER"]},
        )
    finally:
        if hasattr(client, "close"):
            client.close()
        limiter._history.clear()
        DatabaseManager.reset_instance()
        Config.reset_instance()
