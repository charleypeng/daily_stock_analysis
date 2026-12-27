"""Bridge the existing equity provider chain to the quant market contract."""

from __future__ import annotations

from datetime import datetime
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
        daily = frame.assign(date=pd.to_datetime(frame["date"]).dt.date)
        daily = daily.loc[daily.date <= through].sort_values("date").tail(limit)
        if daily.empty or daily.date.duplicated().any():
            raise FeedUnavailable("No unambiguous completed sessions")
        bars = []
        for row in daily.itertuples():
            start, end = get_session_open_close(market, row.date)
            if start is None or end is None:
                raise FeedUnavailable("Cannot confirm session")
            volume = getattr(row, "volume", None)
            bars.append(
                Bar(
                    start=start,
                    end=end,
                    open=row.open,
                    high=row.high,
                    low=row.low,
                    close=row.close,
                    volume=None if pd.isna(volume) else volume,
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
                requested=limit,
                bars=bars,
                missing_intervals=gaps,
                quality="current" if current else "stale",
            )
        except (DataFetchError, ValueError, KeyError, OSError) as exc:
            raise FeedUnavailable("Equity daily history unavailable") from exc

    def trades(self, asset: Instrument) -> AsyncIterator[Tick]:
        raise ValueError("The equity provider chain does not supply normalized ticks")
