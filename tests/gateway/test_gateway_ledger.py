"""Real journal transactions on a disposable application database."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text

from src.config import Config
from src.gateway.commands import parse_message
from src.gateway.service import execute, limiter
from src.gateway.settings import GatewayError, Principal
from src.services.portfolio_service import PortfolioService
from src.storage import DatabaseManager

DAY = datetime(2025, 3, 20, 20, tzinfo=timezone.utc)


@pytest.fixture
def book(tmp_path, monkeypatch):
    database = tmp_path / "journal.db"
    env = tmp_path / "config.env"
    env.write_text(f"DATABASE_PATH={database}\n")
    monkeypatch.setenv("DATABASE_PATH", str(database))
    monkeypatch.setenv("ENV_FILE", str(env))
    Config.reset_instance()
    DatabaseManager.reset_instance()
    limiter._history.clear()
    service = PortfolioService()
    service.create_account(name="Demo account", broker=None, market="us", base_currency="USD")
    actor = Principal(
        id="operator",
        contacts={"telegram": "12345", "email": "owner@example.com"},
        accounts=[1],
        scopes=["market:read", "portfolio:read", "ledger:write", "notify:send"],
        destinations=["email"],
    )
    try:
        yield service, actor
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        limiter._history.clear()


def dispatch(book, message, key=None, *, now=DAY, channel="telegram", actor=None, deliver=None):
    service, principal = book
    return execute(
        actor or principal,
        channel,
        parse_message(message),
        event_id=key,
        portfolio=service,
        clock=lambda: now,
        deliver=deliver or MagicMock(return_value=True),
    )


def rows(book):
    with book[0].repo.db.get_session() as session:
        return session.execute(text("SELECT symbol, quantity, price, trade_uid FROM portfolio_trades")).all()


def test_journal_preview_has_no_trade_and_retries_are_idempotent(book):
    message = "买入 1 AAPL 5.5 100 2025-03-19 1.20 0"
    preview = dispatch(book, message, "1")
    assert preview["state"] == "pending" and preview["preview"]["fee"] == 1.2
    assert not rows(book)
    assert dispatch(book, message, "1") == {"state": "duplicate", "previous": "pending"}
    with pytest.raises(GatewayError, match="idempotency_conflict"):
        dispatch(book, message.replace("5.5", "6.5"), "1")
    confirm = "确认 " + preview["code"]
    result = dispatch(book, confirm, "2")
    assert result["state"] == "recorded" and result["account_id"] == 1
    assert dispatch(book, confirm, "2") == {"state": "duplicate", "previous": "recorded"}
    with pytest.raises(GatewayError, match="confirmation_invalid"):
        dispatch(book, confirm, "3")
    written = rows(book)
    assert len(written) == 1 and written[0][:3] == ("AAPL", 5.5, 100)
    assert written[0][3].startswith("gateway-")
    positions = dispatch(book, "持仓 1")
    assert positions["positions"][0]["total_cost"] == pytest.approx(551.2)
    sell = dispatch(book, "sell 1 AAPL 3 109 2025-03-20", "4")
    dispatch(book, "confirm " + sell["code"], "5")
    assert dispatch(book, "positions 1")["positions"][0]["quantity"] == 2.5


def test_confirm_rechecks_expiry_subject_account_scope_and_channel(book):
    preview = dispatch(book, "buy 1 MSFT 2 100 2025-03-19", "1")
    confirm = "confirm " + preview["code"]
    with pytest.raises(GatewayError, match="confirmation_invalid"):
        dispatch(book, confirm, "2", actor=book[1].model_copy(update={"id": "another"}))
    with pytest.raises(GatewayError, match="confirmation_invalid"):
        dispatch(book, confirm, "2", channel="email")
    with pytest.raises(GatewayError, match="forbidden"):
        dispatch(book, confirm, "3", actor=book[1].model_copy(update={"accounts": (2,)}))
    with pytest.raises(GatewayError, match="confirmation_invalid"):
        dispatch(book, confirm, "4", now=DAY + timedelta(seconds=300))
    assert not rows(book)


def test_parallel_confirms_never_double_book(book):
    preview = dispatch(book, "buy 1 AAPL 2 160 2025-03-19", "preview")

    def attempt(i):
        try:
            return dispatch(book, "confirm " + preview["code"], str(i))["state"]
        except GatewayError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=5) as pool:
        states = list(pool.map(attempt, range(5)))
    assert states.count("recorded") == 1 and states.count("confirmation_invalid") == 4
    assert len(rows(book)) == 1


def test_oversell_rolls_back_and_pending_can_be_cancelled(book):
    preview = dispatch(book, "sell 1 AAPL 8 150 2025-03-19", "a")
    with pytest.raises(GatewayError, match="ledger_conflict"):
        dispatch(book, "confirm " + preview["code"], "b")
    assert not rows(book)
    assert dispatch(book, "cancel " + preview["code"], "c")["state"] == "cancelled"
    with pytest.raises(GatewayError, match="confirmation_invalid"):
        dispatch(book, "confirm " + preview["code"], "b")


def test_notification_reservation_survives_unknown_delivery(book):
    send = MagicMock(return_value=False)
    preview = dispatch(book, "推送 email 测试内容", "abc", deliver=send)
    send.assert_not_called()
    assert dispatch(book, "confirm " + preview["code"], "def", deliver=send)["state"] == "delivery_unconfirmed"
    assert dispatch(book, "confirm " + preview["code"], "def", deliver=send)["state"] == "duplicate"
    send.assert_called_once_with(book[1], "email", "测试内容")
    with pytest.raises(GatewayError, match="forbidden"):
        dispatch(book, "notify whatsapp sample", "ghi", deliver=send)


@pytest.mark.parametrize(
    "raw,code",
    [
        ("buy 2 AAPL 2 13 2025-03-19", "forbidden"),
        ("sell 1 600519 3 10 2025-03-19", "account_market_mismatch"),
        ("buy 1 BTC-USD 1 100 2025-01-01", "invalid_command"),
        ("buy 1 AAPL 5 10 2025-03-22", "future_trade_date"),
        ("buy 1 AAPL 10 NaN 2025-03-20", "invalid_command"),
        ("positions 2", "forbidden"),
        ("confirm 1", "invalid_command"),
        ("notify email test\nconfirm", "invalid_command"),
    ],
)
def test_denied_commands_never_write(book, raw, code):
    with pytest.raises(GatewayError, match=code):
        dispatch(book, raw, "reject")
    assert not rows(book)


def test_ledger_identity_change_invalidates_confirmation(book):
    pending = dispatch(book, "buy 1 MSFT 2 160 2025-03-19", "preview")
    book[0].update_account(1, name="Replacement")
    with pytest.raises(GatewayError, match="account_changed"):
        dispatch(book, "confirm " + pending["code"], "approve")
    assert not rows(book)


def test_read_only_principal_cannot_prepare_or_confirm(book):
    reader = Principal(id="reader", token_env="DSA_GATEWAY_READER")
    assert "confirm" not in dispatch(book, "help", actor=reader)["actions"]
    with pytest.raises(GatewayError, match="forbidden"):
        dispatch(book, "buy 1 AAPL 1 100 2025-03-19", "request", actor=reader)
    with pytest.raises(GatewayError, match="idempotency_key_required"):
        dispatch(book, "buy 1 AAPL 1 100 2025-03-19")
    assert not rows(book)


def test_static_destination_cannot_change_during_confirmation(book):
    from src.config import get_config

    config = get_config()
    config.custom_webhook_urls = ["https://example.com/first"]
    actor = book[1].model_copy(update={"destinations": {"webhook"}})
    preview = dispatch(book, "notify webhook hello", "id-1", actor=actor)
    config.custom_webhook_urls = ["https://example.com/second"]
    send = MagicMock()
    with pytest.raises(GatewayError, match="destination_changed"):
        dispatch(book, "confirm " + preview["code"], "id-2", actor=actor, deliver=send)
    send.assert_not_called()
