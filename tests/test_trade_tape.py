"""Public spot trade snapshots must be replayable without another network request."""

from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.quant import get_feeds, router
from data_provider.bitcoin import Bitstamp, Coinbase, Kraken
from data_provider.market_feed import FeedUnavailable, TradeTape
from src.core.paper import PaperCosts
from src.core.tick_replay import ReplayRequest, TickPlan, replay
from src.services.market_feed_service import MarketFeedService
from tests.test_market_feed import ASSET, NOW, client, clock
from tests.test_tick_replay import event


def coin(tid=10, **fields):
    return {"trade_id": tid, "side": "buy", "price": "102.50", "size": "0.7", "time": NOW.isoformat(), **fields}


def kraken(rows):
    return Kraken(clock=clock, get=client({"error": [], "result": {"XXBTZUSD": rows, "last": "11"}}))


def stamp(tid):
    return {"tid": str(tid), "type": "1", "date": str(int(NOW.timestamp())), "amount": "1", "price": "109"}


def test_envelopes_preserve_event_order_aggressor_and_precision():
    feeds = [
        Coinbase(get=client([coin(), coin(9, side="sell"), coin()]), clock=clock),
        kraken([["105", "1.2", NOW.timestamp() - 0.123456, "b", "l", "", 8]]),
        Bitstamp(get=client([stamp(11), stamp(10), stamp(9)]), clock=clock),
    ]
    service = MarketFeedService(feeds)
    assert all(s.max_trades == 1000 for s in service.providers())
    cb = service.recent_trades("BTC", 2, "coinbase")
    assert cb.quality == "current" and cb.resolution == "us"
    assert [(t.trade_id, t.side) for t in cb.ticks] == [("9", "buy"), ("10", "sell")]
    assert cb.ticks[-1].price == 102.5 and cb.ticks[-1].size == 0.7 and cb.ticks[-1].bid is None
    kr = service.recent_trades("BTC", 1, "kraken")
    assert kr.ticks[0].side == "buy" and kr.event_time == NOW - timedelta(microseconds=123456)
    bs = service.recent_trades("BTC", 2, "bitstamp")
    assert bs.resolution == "s" and bs.ticks[-1].side == "sell"
    assert [t.trade_id for t in bs.ticks] == ["10", "11"]
    assert bs.ticks[0].event_time == bs.ticks[1].event_time == NOW
    assert TradeTape.model_validate_json(cb.model_dump_json()) == cb


def test_stale_or_partial_result_is_not_spliced_into_the_fallback():
    older = Coinbase(get=client([coin(time=(NOW - timedelta(minutes=2)).isoformat())]), clock=clock)
    partial = kraken([["105", "1.2", NOW.timestamp(), "s", "m", "", 8]])
    complete = Bitstamp(get=client([stamp(11), stamp(10)]), clock=clock)
    service = MarketFeedService([older, partial, complete])
    result = service.recent_trades("BTC", 2)
    assert result.fallback_from == ("coinbase", "kraken")
    assert {t.source for t in result.ticks} == {"bitstamp"}
    assert service.recent_trades("BTC", 2, "coinbase").quality == "stale"
    assert service.recent_trades("BTC", 2, "kraken").ticks[0].side == "sell"
    with pytest.raises(ValueError):
        service.recent_trades("AAPL", 2)


@pytest.mark.parametrize(
    "data",
    [
        [],
        {},
        [None],
        [coin(None)],
        [coin(0)],
        [coin(True)],
        [coin(9, side="offer")],
        [coin(9, size=-1)],
        [coin(9, time=(NOW + timedelta(seconds=8)).isoformat())],
        [coin(2), coin(2, price=99)],
    ],
)
def test_invalid_print_cannot_be_silently_relabelled(data):
    feed = Coinbase(get=client(data), clock=clock)
    with pytest.raises(FeedUnavailable):
        feed.recent_trades(ASSET, 8)


def test_contract_and_provider_limits_are_enforced_for_external_adapters():
    raw = Coinbase(get=client([coin(10), coin(9, time=(NOW - timedelta(seconds=1)).isoformat())]), clock=clock)
    data = raw.recent_trades(ASSET, 2)
    for patch in (
        {"ticks": data.ticks[::-1]},
        {"ticks": (data.ticks[0], data.ticks[0])},
        {"source": "kraken"},
        {"requested": 1},
    ):
        with pytest.raises(ValueError):
            TradeTape.model_validate({**data.model_dump(), **patch})
    raw.recent_trades = lambda asset, limit: data
    with pytest.raises(FeedUnavailable):
        MarketFeedService([raw]).recent_trades("BTC", 1)
    raw.recent_trades = None
    with pytest.raises(ValueError):
        MarketFeedService([raw])


def test_replay_metrics_use_only_accepted_ticks_and_include_costs():
    ticks = [
        event(1),
        event(2),
        event(3),
        event(4, bid=103.95, ask=104.05),
        event(4),
        event(0),
        event(5, 96, side="sell"),
        event(6, 100, side="unknown"),
    ]
    result = replay(
        ReplayRequest(
            ticks=ticks,
            plan=TickPlan(
                lookback=3,
                latency_ms=100,
                costs=PaperCosts(fee_bps=20, slippage_bps=10),
            ),
        )
    )
    stats, m = result.latest.stats, result.metrics
    assert (stats.accepted, stats.duplicate, stats.late) == (6, 1, 1)
    assert (m.buy_volume, m.sell_volume, m.unknown_volume, m.quoted_ticks) == (4, 1, 1, 1)
    assert m.start == ticks[0].event_time and m.end == ticks[-1].event_time
    assert m.closed_trades == 1 and len(result.fills) == 2
    assert m.fees == pytest.approx(sum(f.fee for f in result.fills))
    assert m.slippage == pytest.approx(sum(f.slippage for f in result.fills))
    assert m.net_return_pct == pytest.approx(result.fills[-1].realized_pnl / 1000)
    assert m.max_drawdown_pct <= m.net_return_pct < 0


def test_pinned_tape_and_pure_replay_round_trip():
    app = FastAPI()
    app.include_router(router)
    feed = Coinbase(get=client([coin(9), coin(1, side="sell")]), clock=clock)
    app.dependency_overrides[get_feeds] = lambda: MarketFeedService([feed])
    web = TestClient(app)
    for params in ({"limit": 0}, {"limit": 1001}, {"provider": "kraken"}, {"symbol": "AAPL"}):
        assert web.get("/trades", params={"symbol": "BTC", **params}).status_code == 422
    data = web.get("/trades", params={"symbol": "BTC", "limit": 2}).json()
    feed.get = lambda *_a, **_kw: pytest.fail("Replay cannot fetch market data")
    body = {"ticks": data["ticks"]}
    first = web.post("/replay", json=body).json()
    assert first["metrics"]["sell_volume"] == 0.7 and first["metrics"]["quoted_ticks"] == 0
    assert first["latest"]["stats"]["accepted"] == 2
    assert web.post("/replay", json=body).json() == first
