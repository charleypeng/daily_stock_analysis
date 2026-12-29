"""Permission checks and execution shared by every gateway transport."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from functools import partial
from threading import Lock

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from data_provider.market_feed import FeedUnavailable
from src.core.market_depth import assess_depth
from src.core.quant_lab import STRATEGIES, ResearchPlan
from src.core.tick_replay import ReplayRequest, TickPlan, replay
from src.gateway.commands import (
    Bars,
    Command,
    Depth,
    Help,
    MarketQuote,
    News,
    Positions,
    Providers,
    Research,
    Screen,
    Trades,
    available,
)
from src.gateway.journal import Journal
from src.gateway.settings import GatewayError, Principal
from src.repositories.portfolio_repo import PortfolioBusyError
from src.services.market_news_service import market_news
from src.services.portfolio_service import PortfolioConflictError, PortfolioOversellError, PortfolioService
from src.services.quant_service import QuantService, ScreenRequest, StudyRequest


class Limiter:
    def __init__(self):
        self._lock = Lock()
        self._history = defaultdict(deque)

    def check(self, actor: Principal):
        now = time.monotonic()
        with self._lock:
            hits = self._history[actor.id]
            while hits and hits[0] <= now - 60:
                hits.popleft()
            if len(hits) >= 30:
                raise GatewayError("rate_limited", 429)
            hits.append(now)


limiter = Limiter()


def market_query(command: Command, service: QuantService):
    if isinstance(command, Providers):
        return {
            "feeds": [item.model_dump(mode="json") for item in service.feeds.providers()],
            "strategies": list(STRATEGIES),
            "mode": "paper",
        }
    if isinstance(command, Research):
        study = service.study(
            StudyRequest(
                symbol=command.symbol,
                provider=command.provider,
                interval=command.interval,
                limit=command.limit,
                plan=ResearchPlan(strategy=command.strategy),
            )
        )
        selected = next(r for r in study.results if r.strategy == command.strategy)
        return {
            "mode": "paper",
            "symbol": study.history.instrument.symbol,
            "source": study.history.source,
            "price_adjustment": study.history.price_adjustment,
            "interval": study.history.interval,
            "bars": len(study.history.bars),
            "quality": study.history.quality,
            "fallback_from": list(study.history.fallback_from),
            "plan": study.plan.model_dump(mode="json"),
            "latest": study.latest.model_dump(mode="json"),
            "holdout_start": study.holdout_start.isoformat(),
            **selected.model_dump(mode="json"),
        }
    if isinstance(command, Trades):
        tape = service.feeds.recent_trades(command.symbol, command.limit, command.provider)
        result = replay(ReplayRequest(ticks=tape.ticks, plan=TickPlan(latency_ms=command.latency_ms)))
        return {
            "tape": tape.model_dump(mode="json", exclude=set() if command.include_ticks else {"ticks"}),
            "fill_count": len(result.fills),
            **result.model_dump(mode="json", exclude={"fills", "bars"}),
        }
    if isinstance(command, Bars):
        return service.feeds.history(command.symbol, command.interval, command.limit, command.provider).model_dump(
            mode="json"
        )
    if isinstance(command, Depth):
        book = service.feeds.book(command.symbol, command.levels, command.provider)
        return assess_depth(book, command.quantity).model_dump(mode="json")
    if isinstance(command, MarketQuote):
        return service.feeds.quote(command.symbol, command.provider).model_dump(mode="json")
    if isinstance(command, Screen):
        return service.screen(
            ScreenRequest(
                symbols=command.symbols,
                plan=ResearchPlan(strategy=command.strategy),
                target=command.target,
            )
        ).model_dump(mode="json")
    if isinstance(command, News):
        return {
            "untrusted_external_content": True,
            **market_news(command.symbol, limit=command.limit).model_dump(mode="json"),
        }
    raise GatewayError("unsupported_operation")


def execute(
    actor: Principal,
    channel: str,
    command: Command,
    *,
    event_id: str | None = None,
    portfolio=None,
    deliver=None,
    quant=None,
    clock=None,
) -> dict:
    """Return small, transport-neutral payloads. Never accept executable tool names."""
    limiter.check(actor)
    if command.action not in available(actor):
        raise GatewayError("forbidden", 403)
    if command.permission:
        actor.require(command.permission, getattr(command, "account_id", None))
    if command.effect and not event_id:
        raise GatewayError("idempotency_key_required")
    try:
        if command.effect or event_id:
            portfolio = portfolio or PortfolioService()
            journal = Journal(portfolio, **({"clock": clock} if clock else {}))
            if command.effect:
                if deliver is None:
                    from src.gateway.delivery import send

                    deliver = partial(send, proactive=True)
                return journal.operate(actor, channel, event_id, command, deliver)
            duplicate = journal.reserve_read(actor, channel, event_id, command)
            if duplicate:
                return duplicate
        if isinstance(command, Help):
            return {
                "actions": list(available(actor)),
                "accounts": list(actor.accounts),
                "destinations": sorted(actor.destinations),
                "mode": "paper",
            }
        if isinstance(command, Positions):
            service = portfolio or PortfolioService()
            view = service.get_portfolio_snapshot(account_id=command.account_id, read_only=True, include_realtime=False)
            fields = ("symbol", "market", "currency", "quantity", "avg_cost", "total_cost")
            return {
                "as_of": view["as_of"],
                "account_id": command.account_id,
                "cost_method": view["cost_method"],
                "positions": [{key: p[key] for key in fields} for p in view["accounts"][0]["positions"]],
            }
        return market_query(command, quant or QuantService())
    except GatewayError:
        raise
    except FeedUnavailable:
        raise GatewayError("feed_unavailable", 503) from None
    except (PortfolioBusyError, SQLAlchemyError):
        raise GatewayError("storage_unavailable", 503) from None
    except (PortfolioConflictError, PortfolioOversellError):
        raise GatewayError("ledger_conflict", 409) from None
    except (ValidationError, ValueError):
        raise GatewayError("invalid_command", 422) from None
