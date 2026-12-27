"""Bounded, event-time trade processing shared by replay and live paper streams."""

from __future__ import annotations

from collections import OrderedDict, deque
from datetime import datetime, timedelta, timezone
from typing import Literal, NamedTuple

from pydantic import Field

from data_provider.market_feed import Bar, Contract, Instant, Tick
from src.core.paper import Fill, PaperAccount, PaperCosts


class TickPlan(Contract):
    costs: PaperCosts = Field(default_factory=lambda: PaperCosts(allocation_pct=20))
    bucket_seconds: Literal[1, 5, 15, 60] = 5
    lookback: int = Field(default=30, ge=3, le=500)
    min_move_bps: float = Field(default=3, ge=0, le=10_000)
    min_imbalance: float = Field(default=0.25, ge=0, le=1)
    max_spread_bps: float = Field(default=20, gt=0, le=1000)
    latency_ms: int = Field(default=100, ge=0, le=10_000)
    cooldown_ms: int = Field(default=1000, ge=0, le=60_000)
    max_lag_ms: int = Field(default=5000, ge=100, le=60_000)
    max_entries_per_minute: int = Field(default=6, ge=1, le=60)


class TickStats(Contract):
    accepted: int
    duplicate: int
    late: int
    stale: int
    gaps: int
    blocked: int


class TickView(Contract):
    tick: Tick
    stats: TickStats
    lag_ms: float | None
    return_bps: float
    imbalance: float | None
    spread_bps: float | None
    vwap: float
    signal: Literal["warmup", "long", "flat", "hold", "halted"]
    pending: Literal["buy", "sell"] | None
    equity: float
    drawdown_pct: float
    quantity: float
    fees: float
    fill: Fill | None
    closed_bar: Bar | None


class ReplayRequest(Contract):
    ticks: tuple[Tick, ...] = Field(min_length=1, max_length=10_000)
    plan: TickPlan = Field(default_factory=TickPlan)


class ReplayMetrics(Contract):
    """Trade-to-trade marks. No annualization or extrapolation past the last print."""

    start: Instant
    end: Instant
    net_return_pct: float
    max_drawdown_pct: float
    slippage: float
    fees: float
    closed_trades: int
    buy_volume: float
    sell_volume: float
    unknown_volume: float
    quoted_ticks: int


class ReplayResult(Contract):
    mode: Literal["paper"] = "paper"
    plan: TickPlan
    latest: TickView
    metrics: ReplayMetrics
    bars: tuple[Bar, ...]
    fills: tuple[Fill, ...]


class _Flow(NamedTuple):
    notional: float
    volume: float
    bought: float
    sold: float

    def add(self, tick: Tick) -> _Flow:
        size = tick.size
        return _Flow(
            self.notional + tick.price * size,
            self.volume + size,
            self.bought + (size if tick.side == "buy" else 0),
            self.sold + (size if tick.side == "sell" else 0),
        )


_EMPTY_FLOW = _Flow(0.0, 0.0, 0.0, 0.0)


class TickEngine:
    """One asset and venue per engine. State is local to the simulation."""

    def __init__(self, plan: TickPlan):
        self.plan = plan
        self.account = PaperAccount(plan.costs)
        self._last: Tick | None = None
        self._seen = OrderedDict()
        self._window = deque()
        self._entries = deque()
        self._incoming = _EMPTY_FLOW
        self._suffixes: list[_Flow] = []
        self._pending: tuple[bool, datetime] | None = None
        self._last_fill: datetime | None = None
        self._bucket = None
        self._counts = dict.fromkeys(TickStats.model_fields, 0)
        self.latest = None

    @property
    def stats(self):
        return TickStats(**self._counts)

    def _advance_window(self, tick: Tick) -> tuple[float, float | None]:
        # The window consists of an expiring suffix and new arrivals. Build
        # suffix totals once per window, then expire one with each pop. This
        # avoids subtracting large prints from tiny lots or retaining phantom
        # signed volume after the last classified trade. Amortized O(1).
        if len(self._window) == self.plan.lookback:
            if not self._suffixes:
                suffix = _EMPTY_FLOW
                for trade in reversed(self._window):
                    suffix = suffix.add(trade)
                    self._suffixes.append(suffix)
                self._incoming = _EMPTY_FLOW
            self._suffixes.pop()
            self._window.popleft()
        self._window.append(tick)
        self._incoming = self._incoming.add(tick)
        old = self._suffixes[-1] if self._suffixes else _EMPTY_FLOW
        vwap = (old.notional + self._incoming.notional) / (old.volume + self._incoming.volume)
        buys = old.bought + self._incoming.bought
        sells = old.sold + self._incoming.sold
        imbalance = (buys - sells) / (buys + sells) if buys or sells else None
        return vwap, imbalance

    def _bucket_trade(self, tick):
        finished = None
        width = self.plan.bucket_seconds
        if self._bucket is None or tick.event_time >= self._bucket["end"]:
            if self._bucket is not None:
                finished = Bar(**self._bucket)
            stamp = int(tick.event_time.timestamp())
            start = datetime.fromtimestamp(stamp - stamp % width, timezone.utc)
            self._bucket = {
                "start": start,
                "end": start + timedelta(seconds=width),
                "open": tick.price,
                "low": tick.price,
                "high": tick.price,
                "close": tick.price,
                "volume": tick.size,
            }
        else:
            self._bucket["high"] = max(self._bucket["high"], tick.price)
            self._bucket["low"] = min(self._bucket["low"], tick.price)
            self._bucket["close"] = tick.price
            self._bucket["volume"] += tick.size
        return finished

    def _execute(self, tick, spread):
        """Only consume an earlier decision. Stops and drawdown exits take priority."""
        book = self.account
        now = tick.event_time
        while self._entries and self._entries[0] <= now - timedelta(minutes=1):
            self._entries.popleft()
        bid = tick.bid or tick.price
        book.mark(bid)
        if book.quantity and (book.halted or bid <= book.stop_price):
            self._pending = None
            return book.target(False, bid, now, timing="tick", reason="drawdown" if book.halted else "stop")
        if not self._pending or self._pending[1] > now:
            return None
        want_long = self._pending[0]
        self._pending = None
        if want_long and (
            (spread is not None and spread > self.plan.max_spread_bps)
            or len(self._entries) >= self.plan.max_entries_per_minute
            or book.halted
        ):
            self._counts["blocked"] += 1
            return None
        price = (tick.ask or tick.price) if want_long else bid
        fill = book.target(want_long, price, now, timing="tick")
        if fill and want_long:
            self._entries.append(now)
        return fill

    def on_trade(self, tick: Tick, *, received_at: datetime | None = None) -> TickView | None:
        if self._last and (tick.source, tick.symbol) != (self._last.source, self._last.symbol):
            raise ValueError("Cannot mix instruments or providers in one tick session")
        lag = (received_at - tick.event_time).total_seconds() * 1000 if received_at else None
        if tick.trade_id in self._seen:
            self._counts["duplicate"] += 1
            return None
        if self._last and tick.event_time < self._last.event_time:
            self._counts["late"] += 1
            return None
        if lag is not None and (lag < -1000 or lag > self.plan.max_lag_ms):
            self._counts["stale"] += 1
            return None
        if self._last and tick.event_time - self._last.event_time > timedelta(seconds=30):
            self._window.clear()
            self._suffixes.clear()
            self._incoming = _EMPTY_FLOW
            self._pending = None
            self._counts["gaps"] += 1
        self._seen[tick.trade_id] = None
        if len(self._seen) > 8192:
            self._seen.popitem(last=False)
        self._last = tick
        self._counts["accepted"] += 1
        vwap, imbalance = self._advance_window(tick)
        move = (tick.price / self._window[0].price - 1) * 10_000
        spread = None if tick.bid is None else 20_000 * (tick.ask - tick.bid) / (tick.ask + tick.bid)
        fill = self._execute(tick, spread)
        if fill:
            self._last_fill = tick.event_time
        book = self.account
        equity = book.mark(tick.bid or tick.price)
        signal = "hold"
        if book.halted:
            signal = "halted"
        elif len(self._window) < self.plan.lookback:
            signal = "warmup"
        elif move > self.plan.min_move_bps and imbalance is not None and imbalance >= self.plan.min_imbalance:
            signal = "long"
        elif move < -self.plan.min_move_bps or (imbalance is not None and imbalance < -self.plan.min_imbalance):
            signal = "flat"
            book.stopped = False
        if signal in ("long", "flat"):
            want_long = signal == "long"
            cooling = self._last_fill and tick.event_time < self._last_fill + timedelta(
                milliseconds=self.plan.cooldown_ms
            )
            if want_long == bool(book.quantity):
                self._pending = None
            elif not self._pending and not (want_long and (cooling or book.stopped)):
                self._pending = (want_long, tick.event_time + timedelta(milliseconds=self.plan.latency_ms))
        self.latest = TickView(
            tick=tick,
            stats=self.stats,
            lag_ms=lag,
            return_bps=move,
            imbalance=imbalance,
            vwap=vwap,
            spread_bps=spread,
            signal=signal,
            equity=equity,
            drawdown_pct=(equity / book.peak - 1) * 100,
            quantity=book.quantity,
            fees=book.fees,
            pending=("buy" if self._pending[0] else "sell") if self._pending else None,
            fill=fill,
            closed_bar=self._bucket_trade(tick),
        )
        return self.latest


def replay(request: ReplayRequest) -> ReplayResult:
    engine = TickEngine(request.plan)
    bars, fills = [], []
    worst, quoted = 0.0, 0
    volume = dict.fromkeys(("buy", "sell", "unknown"), 0.0)
    for tick in request.ticks:
        view = engine.on_trade(tick)
        if view is None:
            continue
        worst = min(worst, view.drawdown_pct)
        volume[tick.side] += tick.size
        quoted += int(tick.bid is not None)
        if view.closed_bar:
            bars.append(view.closed_bar)
        if view.fill:
            fills.append(view.fill)
    # Include rejects at the end of the trace in the returned counters.
    latest = engine.latest.model_copy(update={"stats": engine.stats})
    metrics = ReplayMetrics(
        start=request.ticks[0].event_time,
        end=latest.tick.event_time,
        net_return_pct=100 * (latest.equity / request.plan.costs.capital - 1),
        max_drawdown_pct=worst,
        slippage=engine.account.slippage,
        fees=engine.account.fees,
        closed_trades=sum(fill.realized_pnl is not None for fill in fills),
        buy_volume=volume["buy"],
        sell_volume=volume["sell"],
        unknown_volume=volume["unknown"],
        quoted_ticks=quoted,
    )
    return ReplayResult(plan=request.plan, latest=latest, metrics=metrics, bars=bars, fills=fills)
