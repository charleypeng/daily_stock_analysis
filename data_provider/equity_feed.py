"""Bridge the existing equity provider chain to the quant market contract."""

from __future__ import annotations

from datetime import datetime
from math import isfinite
from typing import AsyncIterator

import pandas as pd

from data_provider.base import DataFetcherManager, DataFetchError
from data_provider.market_feed import (
    Bar,
    FeedSpec,
    FeedUnavailable,
    History,
    Instrument,
    Interval,
    PriceAdjustment,
    Quote,
    Tick,
    utc_now,
)
from src.core.trading_calendar import (
    build_market_phase_context,
    get_exchange_sessions_in_range,
    get_session_open_close,
    resolve_pattern_closed_through,
)
from src.services.stock_code_utils import normalize_code


def _adjustment(frame: pd.DataFrame) -> PriceAdjustment:
    # Only propagate an explicit statement by the provider. No price conversion here.
    basis = frame.attrs.get("price_adjustment")
    if basis == "none":
        return "unadjusted"
    return basis if basis in ("unadjusted", "forward", "backward") else "unknown"


def _marked(row, attrs, field, mark):
    return any(
        isinstance(value, str) and value.strip().lower() == mark
        for value in (getattr(row, field, None), attrs.get(field))
    )


class EquityFeed:
    spec = FeedSpec(id="equities", kind="equity", intervals=("1d",), max_bars=1000, streaming=False)

    def __init__(self, *, manager=None, clock=utc_now):
        self._manager = manager
        self.clock = clock

    @property
    def manager(self):
        # Avoid constructing broker clients when only using crypto.
        if self._manager is None:
            self._manager = DataFetcherManager()
        return self._manager

    def quote(self, asset: Instrument) -> Quote:
        try:
            item = self.manager.get_realtime_quote(asset.symbol)
            if not item or item.data_quality == "unavailable" or normalize_code(item.code) != asset.symbol:
                raise FeedUnavailable("No verified quote for symbol")
            if item.currency and item.currency.upper() != asset.currency:
                raise FeedUnavailable("Quote currency mismatch")
            now = self.clock()
            timestamp = None
            quality = "stale" if item.is_stale else "unknown"
            if item.provider_timestamp:
                dt = datetime.fromisoformat(item.provider_timestamp.replace("Z", "+00:00"))
                if dt.tzinfo:
                    timestamp = dt
                    quality = "stale" if item.is_stale or (now - dt).total_seconds() > 60 else "current"
            return Quote(
                instrument=asset,
                source=item.source.value,
                fetched_at=now,
                price=item.price,
                volume=item.volume,
                volume_window="session",
                change_pct=item.change_pct,
                change_window="session",
                quality=quality,
                event_time=timestamp,
                fallback_from=(item.fallback_from,) if item.fallback_from else (),
            )
        except (DataFetchError, ValueError, OSError) as exc:
            raise FeedUnavailable("Equity quote unavailable") from exc

    @staticmethod
    def _completed(frame, market, through, limit):
        required = {"date", "open", "high", "low", "close"}
        if not isinstance(frame, pd.DataFrame) or not frame.columns.is_unique or not required.issubset(frame):
            raise FeedUnavailable("Incomplete daily history")
        dates = pd.to_datetime(frame["date"])
        if dates.isna().any() or not pd.api.types.is_datetime64_any_dtype(dates):
            raise FeedUnavailable("Missing or ambiguous session dates")
        daily = frame.assign(date=dates.dt.date)
        completed = daily.loc[daily.date <= through].sort_values("date")
        daily = completed.tail(limit)
        if daily.empty or completed.date.duplicated(keep=False).tail(limit).any():
            raise FeedUnavailable("No unambiguous completed sessions")

        # Some adapters provide numeric placeholders for display. They must not
        # become observed zero volume or an executable open / stop-loss price.
        attrs = frame.attrs
        missing = attrs.get("volume_missing_dates") or ()
        imputed = attrs.get("ohlc_imputed_dates") or ()
        bars = []
        for row in daily.itertuples():
            day = row.date.isoformat()
            if attrs.get("ohlc_synthesized") or day in imputed or _marked(row, attrs, "ohlc_provenance", "imputed"):
                raise FeedUnavailable("Daily ranges contain synthetic prices")
            start, end = get_session_open_close(market, row.date)
            if start is None or end is None:
                raise FeedUnavailable("Cannot confirm session")
            volume = getattr(row, "volume", None)
            if (
                attrs.get("volume_unavailable")
                or day in missing
                or _marked(row, attrs, "volume_provenance", "missing")
                or pd.isna(volume)
                or not isfinite(float(volume))
                or float(volume) < 0
            ):
                volume = None
            bars.append(
                Bar(
                    start=start,
                    end=end,
                    open=row.open,
                    high=row.high,
                    low=row.low,
                    close=row.close,
                    volume=volume,
                )
            )
        sessions = get_exchange_sessions_in_range(market, daily.date.iloc[0], daily.date.iloc[-1])
        return bars, None if sessions is None else len(sessions) - len(bars), daily.date.iloc[-1] == through

    def history(self, asset: Instrument, interval: Interval, limit: int) -> History:
        if interval != "1d" or not 1 <= limit <= self.spec.max_bars:
            raise ValueError("Unsupported range")
        market = asset.market
        phase = build_market_phase_context(market=market, current_time=self.clock())
        through = resolve_pattern_closed_through(phase)
        if through is None:
            raise FeedUnavailable("Cannot confirm latest session")
        try:
            frame, source = self.manager.get_daily_data(asset.symbol, days=limit + 1)
            bars, gaps, current = self._completed(frame, market, through, limit)
            return History(
                instrument=asset,
                source=source,
                fetched_at=self.clock(),
                interval=interval,
                price_adjustment=_adjustment(frame),
                requested=limit,
                bars=bars,
                missing_intervals=gaps,
                quality="current" if current else "stale",
            )
        except (DataFetchError, ValueError, KeyError, OSError, TypeError, OverflowError) as exc:
            raise FeedUnavailable("Equity daily history unavailable") from exc

    def trades(self, asset: Instrument) -> AsyncIterator[Tick]:
        raise ValueError("The equity provider chain does not supply normalized ticks")
