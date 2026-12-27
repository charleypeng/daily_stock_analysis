"""Versioned market data shared by REST, research, agents and tick replay.

Times are aware and converted to UTC. A bar has an inclusive open and an
exclusive close. Size is in base units (BTC or shares), never quote notional.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, AsyncIterator, Literal, Protocol

from pydantic import AfterValidator, AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from src.core.trading_calendar import get_market_for_stock
from src.services.stock_code_utils import normalize_code

PriceAdjustment = Literal["unknown", "unadjusted", "forward", "backward"]
Interval = Literal["1m", "5m", "15m", "1h", "1d"]
SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400}
BITCOIN = "BTC-USD"
_CURRENCY = {"us": "USD", "cn": "CNY", "hk": "HKD", "jp": "JPY", "kr": "KRW", "tw": "TWD", "au": "AUD"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _number(value):
    if isinstance(value, bool):
        raise ValueError("Expected a number")
    return value


def _utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


Instant = Annotated[AwareDatetime, AfterValidator(_utc)]
Price = Annotated[float, Field(ge=1e-12, le=1e12), BeforeValidator(_number)]
Size = Annotated[float, Field(ge=0, le=1e18), BeforeValidator(_number)]
Source = Annotated[str, Field(pattern=r"^[\w .-]{1,64}$")]


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class Instrument(Contract):
    symbol: str
    kind: Literal["spot", "equity"]
    market: str
    currency: str
    volume_unit: Literal["BTC", "shares"]


def instrument(symbol: str) -> Instrument:
    value = symbol.strip().upper()
    if value in {"BTC", "BTCUSD", "BTC/USD", BITCOIN, "XBT", "XBTUSD", "XBT/USD", "XBT-USD", "比特币"}:
        return Instrument(symbol=BITCOIN, kind="spot", market="crypto", currency="USD", volume_unit="BTC")
    code = normalize_code(value)
    market = get_market_for_stock(code) if code else None
    if not code or market not in _CURRENCY:
        raise ValueError("Unsupported symbol")
    return Instrument(symbol=code, kind="equity", market=market, currency=_CURRENCY[market], volume_unit="shares")


class Bar(Contract):
    start: Instant
    end: Instant
    open: Price
    high: Price
    low: Price
    close: Price
    volume: Size | None  # unknown is distinct from a true zero

    @model_validator(mode="after")
    def check_range(self):
        if self.start >= self.end:
            raise ValueError("Invalid bar time range")
        if not (self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high):
            raise ValueError("Inconsistent OHLC")
        return self


class Observation(Contract):
    schema_version: Literal[1] = 1
    instrument: Instrument
    source: Source
    fetched_at: Instant
    fallback_from: tuple[Source, ...] = ()
    quality: Literal["current", "stale", "unknown"] = "unknown"


class Quote(Observation):
    price: Price
    bid: Price | None = None
    ask: Price | None = None
    event_time: Instant | None = None
    volume: Size | None = None
    volume_window: Literal["24h", "session"] | None = None
    change_pct: float | None = None
    change_window: Literal["24h", "session"] | None = None

    @model_validator(mode="after")
    def check_book(self):
        if self.bid and self.ask and self.bid > self.ask:
            raise ValueError("Crossed bid and ask")
        if self.event_time and (self.event_time - self.fetched_at).total_seconds() > 5:
            raise ValueError("Future quote")
        if self.quality == "current" and self.event_time is None:
            raise ValueError("Missing quote timestamp")
        return self


class PriceLevel(Contract):
    price: Price
    size: Annotated[Size, Field(gt=0)]


class OrderBook(Observation):
    """An aggregated two-sided snapshot. Quantities are totals at each price."""

    event_time: Instant | None = None
    bids: tuple[PriceLevel, ...] = Field(min_length=1, max_length=50)
    asks: tuple[PriceLevel, ...] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_ladder(self):
        if self.bids[0].price >= self.asks[0].price:
            raise ValueError("Crossed or locked book")
        if any(a.price <= b.price for a, b in zip(self.bids, self.bids[1:])):
            raise ValueError("Expected strictly descending bids")
        if any(a.price >= b.price for a, b in zip(self.asks, self.asks[1:])):
            raise ValueError("Expected strictly ascending asks")
        if self.event_time and (self.event_time - self.fetched_at).total_seconds() > 5:
            raise ValueError("Book time is in the future")
        if self.quality == "current" and self.event_time is None:
            raise ValueError("Missing snapshot timestamp")
        return self


class History(Observation):
    interval: Interval
    price_adjustment: PriceAdjustment = "unknown"
    bars: tuple[Bar, ...] = Field(min_length=1, max_length=1000)
    missing_intervals: int | None = Field(ge=0)
    requested: int = Field(ge=1, le=1000)

    @model_validator(mode="after")
    def check_series(self):
        if len(self.bars) > self.requested or self.bars[-1].end > self.fetched_at:
            raise ValueError("Only completed bars may be returned")
        if any(b.start < a.end for a, b in zip(self.bars, self.bars[1:])):
            raise ValueError("Overlapping bars")
        if self.instrument.kind == "spot":
            if self.price_adjustment not in ("unknown", "unadjusted"):
                raise ValueError("Spot prices cannot be adjusted for corporate actions")
            seconds = SECONDS[self.interval]
            if any(
                bar.start.timestamp() % seconds or (bar.end - bar.start).total_seconds() != seconds for bar in self.bars
            ):
                raise ValueError("Misaligned bar")
            gaps = sum(int((b.start - a.end).total_seconds()) // seconds for a, b in zip(self.bars, self.bars[1:]))
            if gaps != self.missing_intervals:
                raise ValueError("Inconsistent gap count")
        elif self.interval != "1d":
            raise ValueError("Equity feed only supports daily bars")
        return self


class Tick(Contract):
    """A single trade. Side always refers to the aggressor."""

    symbol: str = Field(min_length=1, max_length=24)
    source: Source
    trade_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_.:-]+$")
    event_time: Instant
    price: Price
    size: Annotated[Size, Field(gt=0)]
    side: Literal["buy", "sell", "unknown"]
    bid: Price | None = None
    ask: Price | None = None

    @model_validator(mode="after")
    def check_book(self):
        if (self.bid is None) != (self.ask is None) or (self.bid and self.bid > self.ask):
            raise ValueError("Invalid top of book")
        return self


class TradeTape(Observation):
    """A single venue's bounded snapshot, ordered from oldest trade to newest."""

    requested: int = Field(ge=1, le=1000)
    resolution: Literal["s", "us"]
    ticks: tuple[Tick, ...] = Field(min_length=1, max_length=1000)

    @property
    def event_time(self) -> datetime:
        return self.ticks[-1].event_time

    @model_validator(mode="after")
    def validate_tape(self):
        if len(self.ticks) > self.requested or (self.event_time - self.fetched_at).total_seconds() > 5:
            raise ValueError("Unexpected trade count or time")
        if any(t.symbol != self.instrument.symbol or t.source != self.source for t in self.ticks):
            raise ValueError("Unexpected trade venue or instrument")
        if any(a.event_time > b.event_time for a, b in zip(self.ticks, self.ticks[1:])):
            raise ValueError("Trades must be chronological")
        if len({t.trade_id for t in self.ticks}) != len(self.ticks):
            raise ValueError("Duplicate trade id")
        if self.resolution == "s" and any(t.event_time.microsecond for t in self.ticks):
            raise ValueError("Incorrect timestamp resolution")
        return self


class FeedSpec(Contract):
    id: Source
    kind: Literal["spot", "equity"]
    intervals: tuple[Interval, ...]
    max_bars: int = Field(ge=1, le=1000)
    streaming: bool
    depth: bool = False
    max_trades: int = Field(default=0, ge=0, le=1000)
    requires_key: bool | None = None


class FeedUnavailable(RuntimeError):
    """Operational failure safe for failover. Never include raw HTTP payloads."""


class MarketFeed(Protocol):
    spec: FeedSpec

    def quote(self, asset: Instrument) -> Quote: ...

    def history(self, asset: Instrument, interval: Interval, limit: int) -> History: ...

    def trades(self, asset: Instrument) -> AsyncIterator[Tick]: ...


class DepthFeed(MarketFeed, Protocol):
    def book(self, asset: Instrument, levels: int) -> OrderBook: ...


class TradeFeed(MarketFeed, Protocol):
    def recent_trades(self, asset: Instrument, limit: int) -> TradeTape: ...
