"""Deterministic exchange envelopes and independent, visible-only fill arithmetic."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.quant import get_feeds, router
from data_provider.bitcoin import Bitstamp, Coinbase, Kraken
from data_provider.market_feed import FeedUnavailable
from src.core.market_depth import assess_depth
from src.services.market_feed_service import MarketFeedService
from tests.test_market_feed import ASSET, NOW, client, clock

BIDS = [["99", "0.3", 4], ["98", "0.5", 2]]
ASKS = [["101", "0.1", 9], ["102", "0.2", 2]]


def cb(*, timestamp=NOW, **options):
    data = {"bids": BIDS, "asks": ASKS, "time": timestamp.isoformat(), **options}
    return Coinbase(get=client(data), clock=clock)


def test_aggregated_quantities_spread_and_sweep_impact():
    data = assess_depth(cb().book(ASSET, 2), 0.3)
    assert data.book.quality == "current"
    assert data.mid == 100 and data.spread == 2 and data.spread_bps == 200
    assert data.bid_size == 0.8 and data.ask_size == pytest.approx(0.3)
    assert data.imbalance == pytest.approx(0.5 / 1.1)
    assert data.buy.complete and data.buy.levels_used == 2 and data.buy.unfilled == 0
    assert data.buy.notional == 30.5 and data.buy.average_price == pytest.approx(30.5 / 0.3)
    assert data.buy.impact_bps == pytest.approx((30.5 / 0.3 - 101) / 101 * 10000)
    assert data.sell.average_price == 99 and data.sell.impact_bps == 0


def test_beyond_visible_levels_is_partial_and_not_a_price_quote():
    data = assess_depth(cb().book(ASSET, 2), 0.7)
    assert not data.buy.complete and data.buy.filled == 0.3 and data.buy.unfilled == 0.4
    assert data.buy.average_price is None and data.buy.impact_bps is None
    assert data.sell.complete and data.sell.levels_used == 2
    assert data.sell.average_price == pytest.approx((99 * 0.3 + 98 * 0.4) / 0.7)
    partial = assess_depth(cb().book(ASSET, 1), 0.3)
    assert partial.buy.unfilled == 0.2


@pytest.mark.parametrize(
    "overrides",
    [
        {"bids": []},
        {"asks": ASKS[::-1]},
        {"bids": BIDS[::-1]},
        {"bids": [["101", "1", 2]]},
        {"asks": [["102", "0", 0]]},
        {"asks": [ASKS[0], ASKS[0]]},
        {"auction_mode": True},
        {"bids": [["99", "NaN", 1]]},
        {"time": (NOW + timedelta(seconds=6)).isoformat()},
    ],
)
def test_invalid_ladders_and_auctions_are_not_continuous_markets(overrides):
    with pytest.raises(FeedUnavailable):
        cb(**overrides).book(ASSET, 10)


@pytest.mark.parametrize("quantity", [True, -1, 0, 1e-9, float("nan"), float("inf"), 1e7])
def test_invalid_sweep_size(quantity):
    with pytest.raises(ValueError):
        assess_depth(cb().book(ASSET, 2), quantity)


def test_snapshot_timestamps_never_come_from_individual_price_levels():
    result = {"XXBTZUSD": {"asks": ASKS, "bids": BIDS}}
    kr = Kraken(get=client({"error": [], "result": result}), clock=clock)
    ts = int(NOW.timestamp()) * 1_000_000 - 500
    stamp = Bitstamp(get=client({"microtimestamp": str(ts), "bids": BIDS, "asks": ASKS}), clock=clock)
    stale = cb(timestamp=NOW - timedelta(seconds=12))
    feeds = MarketFeedService([stale, kr, stamp])
    assert feeds.book("BTC", 2, "coinbase").quality == "stale"
    assert feeds.book("BTC", 2, "kraken").quality == "unknown"
    assert feeds.book("BTC", 2, "kraken").event_time is None
    best = feeds.book("BTC")
    assert best.source == "bitstamp" and best.fallback_from == ("coinbase", "kraken")
    assert best.event_time == NOW - timedelta(microseconds=500)
    assert best.quality == "current"


def test_public_depth_endpoint_honors_pinning_and_bounds():
    api = FastAPI()
    api.include_router(router)
    api.dependency_overrides[get_feeds] = lambda: MarketFeedService([cb()])
    web = TestClient(api)
    for params in ({"symbol": "AAPL"}, {"levels": 51}, {"quantity": 0}, {"provider": "kraken"}):
        assert web.get("/depth", params={"symbol": "BTC", **params}).status_code == 422
    result = web.get("/depth", params={"symbol": "BTC", "quantity": 0.1, "levels": 1}).json()
    assert result["mode"] == "paper" and result["buy"]["complete"] and result["buy"]["levels_used"] == 1
    assert result["book"]["source"] == "coinbase"


def test_published_quant_routes_and_auth_follow_runtime_schema():
    from api.app import create_app

    static = json.loads(
        (Path(__file__).resolve().parents[1] / "docs/architecture/api_spec.json").read_text(encoding="utf-8")
    )
    live = create_app().openapi()
    routes = {k: v for k, v in live["paths"].items() if k.startswith("/api/v1/quant/")}
    assert routes and routes == {k: v for k, v in static["paths"].items() if k.startswith("/api/v1/quant/")}
    for operations in routes.values():
        for operation in operations.values():
            assert operation["security"] == [{"AdminSessionCookie": []}]
            assert "401" in operation["responses"]
    for model in (
        "FeedSpec",
        "OrderBook",
        "DepthView",
        "Quote",
        "History",
        "Study",
        "ScreenResult",
        "ReplayRequest",
        "ReplayResult",
        "TradeTape",
        "ReplayMetrics",
    ):
        assert live["components"]["schemas"][model] == static["components"]["schemas"][model]


def test_custom_book_adapter_must_preserve_venue_and_requested_level_limit():
    broken = cb()
    other = broken.book(ASSET, 2)
    broken.book = lambda asset, count: other
    with pytest.raises(FeedUnavailable):
        MarketFeedService([broken]).book("BTC", 1)
    broken.book = lambda asset, count: other.model_copy(update={"source": "other"})
    with pytest.raises(FeedUnavailable):
        MarketFeedService([broken]).book("BTC", 2)
