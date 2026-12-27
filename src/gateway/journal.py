"""SQLite-backed request receipts and single-use, channel-bound previews.

Trade insertion and confirmation consumption use one PortfolioRepository
transaction. An external delivery is reserved before sending and never
automatically retried after an ambiguous outcome.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import Column, Float, Index, MetaData, String, Table, Text, select
from sqlalchemy.schema import CreateIndex, CreateTable

from data_provider.market_feed import instrument, utc_now
from src.core.trading_calendar import MARKET_TIMEZONE
from src.gateway.commands import COMMAND, Cancel, Confirm, NotifyPreview, TradePreview
from src.gateway.settings import GatewayError, Principal

_RECEIPTS = Table(
    "agent_gateway_receipts",
    MetaData(),
    Column("key", String(64), primary_key=True),
    Column("subject", String(64), nullable=False),
    Column("payload_hash", String(64), nullable=False),
    Column("state", String(24), nullable=False),
    Column("created", Float, nullable=False),
    Column("proof", String(64), unique=True),
    Column("pending", Text),
)
_BY_TIME = Index("ix_agent_gateway_created", _RECEIPTS.c.created)
TTL = 300


def _hash(*parts):
    value = json.dumps(parts, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(value.encode()).hexdigest()


def _authorize(actor, action):
    actor.require(action.permission, getattr(action, "account_id", None))
    if isinstance(action, NotifyPreview) and action.destination not in actor.destinations:
        raise GatewayError("forbidden", 403)


def _destination(actor, name):
    if name in {"webhook", "wecom"}:
        from src.config import get_config

        config = get_config()
        target = config.custom_webhook_urls if name == "webhook" else config.wecom_aibot_push_chat_id
    else:
        target = actor.contacts.get(name)
    if not target:
        raise GatewayError("destination_unavailable", 503)
    if name in {"whatsapp", "wechat"}:
        from src.gateway.settings import load_settings

        channel = getattr(load_settings(), name)
        if not channel:
            raise GatewayError("destination_unavailable", 503)
        return (target, channel.model_dump(mode="json"))
    return target


def _account(service, session, command, now: datetime):
    asset = instrument(command.symbol)
    row = service.repo.get_account_in_session(session=session, account_id=command.account_id)
    if not row or row.market != asset.market:
        raise GatewayError("account_market_mismatch", 409)
    today = now.astimezone(ZoneInfo(MARKET_TIMEZONE[asset.market])).date()
    if command.trade_date > today:
        raise GatewayError("future_trade_date")
    return _hash(row.id, row.name, row.broker, row.market, row.base_currency, str(row.created_at), str(row.updated_at))


class Journal:
    def __init__(self, portfolio, *, clock=utc_now):
        self.portfolio = portfolio
        self.clock = clock
        # This table is only created when the operator enables the gateway
        # and a command needs a durable receipt. It is part of SQLite backups.
        with portfolio.repo.db.session_scope() as db:
            db.execute(CreateTable(_RECEIPTS, if_not_exists=True))
            db.execute(CreateIndex(_BY_TIME, if_not_exists=True))

    def _claim(self, db, subject, event_id, command):
        key = _hash(subject, event_id)
        digest = _hash(command.model_dump(mode="json"))
        old = db.execute(select(_RECEIPTS).where(_RECEIPTS.c.key == key)).mappings().first()
        if old:
            if not secrets.compare_digest(old["payload_hash"], digest):
                raise GatewayError("idempotency_conflict", 409)
            return key, {"state": "duplicate", "previous": old["state"]}
        now = self.clock().timestamp()
        db.execute(
            _RECEIPTS.update()
            .where(_RECEIPTS.c.state == "pending", _RECEIPTS.c.created <= now - TTL)
            .values(state="expired", pending=None, proof=None)
        )
        db.execute(_RECEIPTS.delete().where(_RECEIPTS.c.state == "read", _RECEIPTS.c.created < now - 86400))
        db.execute(_RECEIPTS.insert().values(key=key, subject=subject, payload_hash=digest, created=now, state="read"))
        return key, None

    def reserve_read(self, actor, channel, event_id, command):
        subject = _hash(actor.id, channel, actor.contacts.get(channel))
        with self.portfolio.repo.db.session_scope() as db:
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            _, duplicate = self._claim(db, subject, event_id, command)
            return duplicate

    def operate(self, actor: Principal, channel: str, event_id: str, command, deliver):
        if not event_id:
            raise GatewayError("idempotency_key_required")
        subject = _hash(actor.id, channel, actor.contacts.get(channel))
        with self.portfolio.repo.portfolio_write_session() as db:
            key, duplicate = self._claim(db, subject, event_id, command)
            if duplicate:
                return duplicate
            record = _RECEIPTS.update().where(_RECEIPTS.c.key == key)
            if isinstance(command, (TradePreview, NotifyPreview)):
                _authorize(actor, command)
                account = (
                    _account(self.portfolio, db, command, self.clock()) if isinstance(command, TradePreview) else None
                )
                destination = _destination(actor, command.destination) if isinstance(command, NotifyPreview) else None
                code = secrets.token_hex(8)
                preview = command.model_dump(mode="json")
                db.execute(
                    record.values(
                        state="pending",
                        proof=_hash(subject, code),
                        pending=json.dumps({"command": preview, "account": account, "contact": _hash(destination)}),
                    )
                )
                return {"state": "pending", "preview": preview, "code": code, "expires_in": TTL}

            if not isinstance(command, Confirm):
                raise GatewayError("unsupported_operation")
            row = (
                db.execute(
                    select(_RECEIPTS).where(
                        _RECEIPTS.c.subject == subject,
                        _RECEIPTS.c.proof == _hash(subject, command.code),
                        _RECEIPTS.c.state == "pending",
                    )
                )
                .mappings()
                .first()
            )
            if not row or not 0 <= self.clock().timestamp() - row["created"] < TTL:
                raise GatewayError("confirmation_invalid", 409)
            pending = json.loads(row["pending"])
            action = COMMAND.validate_python(pending["command"])
            if not isinstance(action, (TradePreview, NotifyPreview)):
                raise GatewayError("confirmation_invalid", 409)
            _authorize(actor, action)
            both = _RECEIPTS.update().where(_RECEIPTS.c.key.in_([row["key"], key]))
            if isinstance(command, Cancel):
                db.execute(both.values(state="cancelled", pending=None, proof=None))
                return {"state": "cancelled"}
            if isinstance(action, TradePreview):
                if pending["account"] != _account(self.portfolio, db, action, self.clock()):
                    raise GatewayError("account_changed", 409)
                asset = instrument(action.symbol)
                result = self.portfolio.record_trade_in_session(
                    session=db,
                    **action.model_dump(exclude={"action"}),
                    market=asset.market,
                    currency=asset.currency,
                    trade_uid=f"gateway-{row['key']}",
                    note="Agent gateway",
                )
                db.execute(both.values(state="recorded", pending=None, proof=None))
                return {"state": "recorded", "trade_id": result["id"], "account_id": action.account_id}
            if pending["contact"] != _hash(_destination(actor, action.destination)):
                raise GatewayError("destination_changed", 409)
            db.execute(both.values(state="dispatching", pending=None, proof=None))

        # Never keep a SQLite write transaction open across an outbound request.
        delivered = deliver(actor, action.destination, action.text)
        state = "delivered" if delivered else "delivery_unconfirmed"
        with self.portfolio.repo.db.session_scope() as db:
            db.execute(both.values(state=state))
        return {"state": state, "destination": action.destination}
