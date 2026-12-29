"""Market data and paper-only research. Uses the regular v1 session policy."""

from __future__ import annotations

import json
import time
from contextlib import aclosing, contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Security
from fastapi.responses import StreamingResponse

from api.middlewares.auth import admin_session_cookie
from api.v1.schemas.common import ErrorResponse
from data_provider.market_feed import FeedSpec, FeedUnavailable, History, Interval, Quote, TradeTape, instrument
from src.core.market_depth import DepthView, assess_depth
from src.core.quant_lab import STRATEGIES, ResearchPlan, Study, research
from src.core.tick_replay import ReplayRequest, ReplayResult, TickPlan, replay
from src.services.market_feed_service import MarketFeedService
from src.services.market_news_service import NewsProvider, NewsResult, market_news
from src.services.quant_service import QuantService, ScreenRequest, ScreenResult, StudyRequest
from src.services.tick_stream_service import TickHub

router = APIRouter(
    dependencies=[Security(admin_session_cookie)],
    responses={401: {"model": ErrorResponse, "description": "Administrator session required if ADMIN_AUTH_ENABLED=true"}},
)
Symbol = Annotated[str, Query(min_length=1, max_length=24)]
Provider = Annotated[str, Query(min_length=1, max_length=32)]


def get_feeds() -> MarketFeedService:
    return MarketFeedService()


Feeds = Annotated[MarketFeedService, Depends(get_feeds)]


@contextmanager
def _translate():
    try:
        yield
    except FeedUnavailable as exc:
        raise HTTPException(503, detail={"error": "feed_unavailable", "message": "Market data unavailable"}) from exc
    except ValueError as exc:
        raise HTTPException(
            422, detail={"error": "invalid_request", "message": "Unsupported input or incomplete history"}
        ) from exc


@router.get("/providers")
def providers(feeds: Feeds) -> list[FeedSpec]:
    return feeds.providers()


@router.get("/strategies")
def strategies() -> dict:
    return {"strategies": STRATEGIES, "default_plan": ResearchPlan(), "tick_plan": TickPlan(), "mode": "paper"}


@router.get("/quote")
def quote(symbol: Symbol, feeds: Feeds, provider: Provider = "auto") -> Quote:
    with _translate():
        return feeds.quote(symbol, provider)


@router.get("/trades")
def recent_trades(
    symbol: Symbol,
    feeds: Feeds,
    provider: Provider = "auto",
    limit: int = Query(300, ge=1, le=1000),
) -> TradeTape:
    """Fetch a single venue's recent prints for historical replay."""
    with _translate():
        return feeds.recent_trades(symbol, limit, provider)


@router.get("/depth")
def depth(
    symbol: Symbol,
    feeds: Feeds,
    provider: Provider = "auto",
    levels: int = Query(10, ge=1, le=50),
    quantity: float = Query(0.1, ge=1e-8, le=1e6),
) -> DepthView:
    """Inspect visible liquidity. No order is routed or persisted."""
    with _translate():
        return assess_depth(feeds.book(symbol, levels, provider), quantity)


@router.get("/bars")
def bars(
    symbol: Symbol,
    feeds: Feeds,
    provider: Provider = "auto",
    interval: Interval = "1d",
    limit: int = Query(240, ge=1, le=1000),
) -> History:
    with _translate():
        return feeds.history(symbol, interval, limit, provider)


@router.get("/news")
def headlines(symbol: Symbol, provider: NewsProvider = "auto", limit: int = Query(5, ge=1, le=10)) -> NewsResult:
    with _translate():
        return market_news(symbol, provider, limit)


@router.post("/research")
def study(body: StudyRequest, feeds: Feeds) -> Study:
    with _translate():
        return QuantService(feeds).study(body)


@router.post("/research/replay")
def study_history(history: History, plan: ResearchPlan) -> Study:
    """Evaluate an already normalized history. No exchange or portfolio access."""
    with _translate():
        return research(history, plan)


@router.post("/screen")
def screen(body: ScreenRequest, feeds: Feeds) -> ScreenResult:
    return QuantService(feeds).screen(body)


@router.post("/replay")
def replay_trades(body: ReplayRequest) -> ReplayResult:
    with _translate():
        return replay(body)


@router.get("/stream", response_class=StreamingResponse, responses={200: {"content": {"text/event-stream": {}}}})
async def trades(
    request: Request,
    symbol: Symbol,
    feeds: Feeds,
    provider: Provider = "auto",
    bucket_seconds: Literal["1", "5", "15", "60"] = "5",
):
    """Stream trade/flow snapshots, simulated fills, bar closes and session boundaries."""
    return trade_stream(request, symbol, feeds, provider, bucket_seconds)


def trade_stream(
    request: Request,
    symbol: str,
    feeds: MarketFeedService,
    provider: str,
    bucket_seconds: str,
    *,
    duration_seconds: int | None = None,
) -> StreamingResponse:
    """One shared producer for browser and separately authorized machine clients."""
    with _translate():
        feeds.select(instrument(symbol), provider, streaming=True)
    if not hasattr(request.app.state, "quant_ticks"):
        request.app.state.quant_ticks = TickHub(feeds)
    plan = TickPlan(bucket_seconds=int(bucket_seconds))
    hub = request.app.state.quant_ticks

    async def messages():
        deadline = time.monotonic() + duration_seconds if duration_seconds else None
        async with aclosing(hub.events(symbol, provider, plan)) as events:
            async for event, data in events:
                if await request.is_disconnected():
                    return
                if deadline is not None and time.monotonic() >= deadline:
                    yield 'event: end\ndata: {"reason": "reauthenticate"}\n\n'
                    return
                yield f"event: {event}\ndata: {json.dumps(data, allow_nan=False)}\n\n"

    return StreamingResponse(
        messages(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    )
