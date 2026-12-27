"""Tick chronology, cancellation, bounded reconnection and trade risk checks."""

import asyncio
import math
from contextlib import aclosing
from datetime import datetime, timedelta, timezone

import pytest

from data_provider.bitcoin import Coinbase, Kraken
from data_provider.market_feed import FeedUnavailable, Tick
from src.core.paper import PaperCosts
from src.core.tick_replay import ReplayRequest, TickEngine, TickPlan, replay
from src.services.market_feed_service import MarketFeedService
from src.services.tick_stream_service import TickHub

NOW = datetime(2025, 1, 1, tzinfo=timezone.utc)


def event(i, price=None, *, source="coinbase", side="buy", ms=None, **overrides):
    return Tick(
        symbol="BTC-USD",
        source=source,
        trade_id=str(i),
        event_time=NOW + timedelta(milliseconds=i * 100 if ms is None else ms),
        price=100 + i if price is None else price,
        size=1,
        side=side,
        **overrides,
    )


def test_signal_executes_next_eligible_tick_and_stop_sells_at_bid():
    plan = TickPlan(lookback=3, latency_ms=200, costs=PaperCosts(slippage_bps=0, fee_bps=0))
    engine = TickEngine(plan)
    assert engine.on_trade(event(0)).signal == "warmup"
    assert engine.on_trade(event(1)).signal == "warmup"
    last = engine.on_trade(event(2))
    assert last.vwap == 101 and last.pending == "buy" and not last.fill
    assert not engine.on_trade(event(3)).fill
    buy = engine.on_trade(event(4, ask=104.05, bid=103.95))
    assert buy.fill.side == "buy" and buy.fill.price == 104.05
    stop = engine.on_trade(event(5, 97, ask=97.01, bid=96.99))
    assert stop.fill.price == 96.99 and stop.fill.reason == "stop" and stop.quantity == 0


def test_rejections_cannot_move_clock_or_mutate_book():
    engine = TickEngine(TickPlan(lookback=3))
    first = engine.on_trade(event(1), received_at=NOW)
    assert engine.on_trade(event(1, 123)) is None
    assert engine.on_trade(event(0)) is None
    assert engine.on_trade(event(2), received_at=NOW + timedelta(seconds=10)) is None
    assert engine.on_trade(event(99), received_at=NOW) is None
    assert engine.latest == first and engine.stats.accepted == 1
    assert engine.stats.stale == 2 and engine.stats.duplicate == 1 and engine.stats.late == 1
    assert engine.on_trade(event(2)).vwap == 101.5
    with pytest.raises(ValueError):
        engine.on_trade(event(3, source="kraken"))


def test_gap_clears_pending_order_and_never_invents_empty_bars():
    result = replay(
        ReplayRequest(
            ticks=[event(0), event(1), event(2), event(400), event(400)], plan=TickPlan(lookback=3, bucket_seconds=1)
        )
    )
    assert not result.fills and len(result.bars) == 1
    assert result.latest.stats.duplicate == 1 and result.latest.stats.gaps == 1
    assert result.latest.signal == "warmup" and result.latest.pending is None
    bar = result.bars[0]
    assert (bar.open, bar.high, bar.low, bar.close, bar.volume) == (100, 102, 100, 102, 3)


def test_spread_unknown_side_and_latency_guards():
    engine = TickEngine(TickPlan(lookback=3, latency_ms=0))
    for i in range(3):
        view = engine.on_trade(event(i, side="unknown"))
    assert view.imbalance is None and not view.pending
    assert engine.on_trade(event(3)).pending == "buy"
    view = engine.on_trade(event(4, bid=101, ask=108))
    assert view.stats.blocked == 1 and not view.fill
    assert engine.on_trade(event(5)).fill.side == "buy"


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_fractional_volume_leaving_an_unknown_window_cannot_signal(side):
    plan = TickPlan(lookback=3, latency_ms=50)
    ticks = [
        event(i, price, side=side if i < 2 else "unknown").model_copy(update={"size": volume})
        for i, (price, volume) in enumerate([(100, 0.1), (100, 0.2), (100, 1), (100, 1), (101, 1), (102, 1)])
    ]
    engine = TickEngine(plan)
    views = [engine.on_trade(tick) for tick in ticks]
    assert views[3].imbalance == (1 if side == "buy" else -1)
    assert all(view.imbalance is None and view.signal == "hold" and not view.pending for view in views[4:])
    result = replay(ReplayRequest(ticks=ticks, plan=plan))
    assert not result.fills and result.latest.imbalance is None and result.metrics.unknown_volume == 4
    assert engine.on_trade(event(6, price=102, side="sell")).imbalance == -1


@pytest.mark.parametrize("width", [3, 30, 500])
def test_volume_and_flow_depend_only_on_current_window_even_after_large_prints(width):
    engine = TickEngine(TickPlan(lookback=width))
    for cycle in range(3):
        start = (width + 1) * cycle
        engine.on_trade(event(start, 70000).model_copy(update={"size": 3.7}))
        small = []
        for offset in range(1, width + 1):
            small.append(
                event(start + offset, 60000 + offset, side="buy" if offset % 3 else "sell").model_copy(
                    update={"size": 1e-8}
                )
            )
            view = engine.on_trade(small[-1])
        assert view.vwap == pytest.approx(math.fsum(t.price for t in small) / width, abs=1e-8)
        assert view.imbalance == pytest.approx((width - 2 * (width // 3)) / width, abs=1e-12)
    # A gap must clear both parts of the rolling aggregate, including when only
    # one new print has been accepted after the interruption.
    resumed = engine.on_trade(event(10000, 25000, side="unknown"))
    assert resumed.vwap == 25000 and resumed.imbalance is None and resumed.stats.gaps == 1


def test_long_running_queues_are_bounded():
    engine = TickEngine(TickPlan(lookback=5))
    for i in range(9000):
        engine.on_trade(event(i, price=100))
    assert len(engine._window) == 5 and len(engine._suffixes) < 5 and len(engine._seen) == 8192
    assert engine.latest.vwap == pytest.approx(100)


def test_stream_fanout_close_and_retry():
    connections = []

    async def unavailable(_):
        connections.append("coinbase")
        raise FeedUnavailable("test")
        yield

    closed = []

    async def healthy(_):
        connections.append("kraken")
        try:
            yield event(1, source="kraken")
            await asyncio.Event().wait()
        finally:
            closed.append(True)

    async def run():
        cb, kr = Coinbase(), Kraken()
        cb.trades, kr.trades = unavailable, healthy
        hub = TickHub(MarketFeedService([cb, kr]), clock=lambda: NOW, wait=lambda _: asyncio.sleep(0))
        plan = TickPlan()

        async def client():
            names = []
            async with aclosing(hub.events("BTC", "auto", plan)) as messages:
                async for name, data in messages:
                    names.append(name)
                    if name == "tick":
                        assert data["tick"]["source"] == "kraken"
                        break
            return names

        results = await asyncio.wait_for(asyncio.gather(client(), client()), 2)
        assert all(result == ["session", "reconnecting", "session", "tick"] for result in results)
        assert connections == ["coinbase", "kraken"] and not hub.rooms and closed == [True]

    asyncio.run(run())


def test_pinned_outage_ends_after_bounded_attempts():
    attempts = []

    async def fail(_):
        attempts.append(1)
        raise FeedUnavailable("offline")
        yield

    async def run():
        cb = Coinbase()
        cb.trades = fail
        hub = TickHub(MarketFeedService([cb]), clock=lambda: NOW, wait=lambda _: asyncio.sleep(0))
        events = [name async for name, _ in hub.events("BTC", "coinbase", TickPlan())]
        assert events[-1] == "end" and len(attempts) == 6
        assert not hub.rooms

    asyncio.run(run())


def test_lagging_subscriber_cannot_keep_an_exhausted_room_alive():
    async def scenario():
        cb = Coinbase()
        start = asyncio.Event()
        now = NOW
        connections = []

        async def trades(_):
            nonlocal now
            connections.append(True)
            await start.wait()
            for i in range(130):
                now = NOW + timedelta(seconds=i)
                yield event(i, price=100, ms=i * 1000)
            await asyncio.Event().wait()

        cb.trades = trades
        hub = TickHub(MarketFeedService([cb]), clock=lambda: now)
        plan = TickPlan(bucket_seconds=1)
        async with aclosing(hub.events("BTC", "auto", plan)) as slow:
            assert (await anext(slow))[0] == "session"
            async with aclosing(hub.events("BTC-USD", "auto", plan)) as joined:
                name, data = await anext(joined)
                assert name == "session" and data["joined"] and data["source"] == "coinbase"
                assert len(hub.rooms) == 1
            # One emitted view per second fills the bounded queue. The client has
            # not read its terminal event yet when the next subscriber arrives.
            old = next(iter(hub.rooms.values()))
            start.set()
            await asyncio.shield(old.task)
            assert not hub.rooms
            start.clear()
            async with aclosing(hub.events("BTC", "auto", plan)) as fresh:
                name, data = await anext(fresh)
                assert name == "session" and "joined" not in data
                assert await anext(slow) == ("end", {"reason": "slow_consumer"})
                await slow.aclose()
                assert len(hub.rooms) == 1
                start.set()
                assert (await anext(fresh))[0] == "tick"
                assert len(connections) == 2
        assert not hub.rooms

    asyncio.run(asyncio.wait_for(scenario(), timeout=3))
