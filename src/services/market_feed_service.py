"""Select a provider by capability. Never concatenate series across venues."""

from __future__ import annotations

from typing import Iterable

from data_provider.bitcoin import Bitstamp, Coinbase, Kraken
from data_provider.equity_feed import EquityFeed
from data_provider.market_feed import (
    FeedSpec,
    FeedUnavailable,
    History,
    Interval,
    MarketFeed,
    OrderBook,
    Quote,
    TradeTape,
    instrument,
)


class MarketFeedService:
    def __init__(self, feeds: Iterable[MarketFeed] | None = None):
        self.feeds = tuple(feeds) if feeds is not None else (Coinbase(), Kraken(), Bitstamp(), EquityFeed())
        if any(feed.spec.depth and not callable(getattr(feed, "book", None)) for feed in self.feeds):
            raise ValueError("Depth requires a book adapter")
        if any(feed.spec.max_trades and not callable(getattr(feed, "recent_trades", None)) for feed in self.feeds):
            raise ValueError("Trade history requires a recent_trades adapter")
        names = [f.spec.id for f in self.feeds]
        if len(set(names)) != len(names) or "auto" in names:
            raise ValueError("Provider ids must be unique")

    def providers(self) -> list[FeedSpec]:
        return [feed.spec for feed in self.feeds]

    def select(
        self,
        asset,
        provider,
        *,
        interval=None,
        limit=None,
        streaming=False,
        depth=False,
        trade_limit=None,
    ):
        candidates = [
            feed
            for feed in self.feeds
            if feed.spec.kind == asset.kind
            and provider in ("auto", feed.spec.id)
            and (interval is None or interval in feed.spec.intervals)
            and (limit is None or 1 <= limit <= feed.spec.max_bars)
            and (not streaming or feed.spec.streaming)
            and (not depth or feed.spec.depth)
            and (trade_limit is None or 1 <= trade_limit <= feed.spec.max_trades)
        ]
        if not candidates:
            raise ValueError("Unsupported provider, symbol, interval or limit")
        return candidates

    @staticmethod
    def _fetch(asset, feeds, request):
        attempted = []
        best = None
        best_score = None
        for feed in feeds:
            try:
                data = request(feed)
                if data.instrument != asset:
                    raise FeedUnavailable("Unexpected instrument")
                # The equity adapter can report a specific upstream vendor.
                # Spot observations must always belong to the chosen venue.
                if asset.kind == "spot" and data.source != feed.spec.id:
                    raise FeedUnavailable("Unexpected spot venue")
            except FeedUnavailable:
                attempted.append(feed.spec.id)
                continue
            if attempted:
                data = data.model_copy(update={"fallback_from": tuple(attempted) + data.fallback_from})
            current = data.quality == "current"
            if isinstance(data, History):
                complete = data.missing_intervals == 0
                if complete and current and len(data.bars) == data.requested:
                    return data
                score = (complete, current, len(data.bars), data.bars[-1].end)
            elif isinstance(data, TradeTape):
                if current and len(data.ticks) == data.requested:
                    return data
                score = (current, len(data.ticks), data.event_time)
            else:
                if current:
                    return data
                score = (data.quality != "stale", data.event_time or data.fetched_at)
            if best is None or score > best_score:
                best, best_score = data, score
            attempted.append(feed.spec.id)
        if best is not None:
            return best
        raise FeedUnavailable("All eligible providers failed")

    def recent_trades(self, symbol: str, limit: int = 300, provider: str = "auto") -> TradeTape:
        asset = instrument(symbol)
        feeds = self.select(asset, provider, trade_limit=limit)

        def read_tape(feed):
            tape = feed.recent_trades(asset, limit)
            if not isinstance(tape, TradeTape) or tape.source != feed.spec.id or tape.requested != limit:
                raise FeedUnavailable("Unexpected trade venue or limit")
            return tape

        return self._fetch(asset, feeds, read_tape)

    def book(self, symbol: str, levels: int = 10, provider: str = "auto") -> OrderBook:
        asset = instrument(symbol)
        if not 1 <= levels <= 50:
            raise ValueError("Invalid depth")
        feeds = self.select(asset, provider, depth=True)

        def read_book(feed):
            book = feed.book(asset, levels)
            if (
                not isinstance(book, OrderBook)
                or book.source != feed.spec.id
                or max(len(book.asks), len(book.bids)) > levels
            ):
                raise FeedUnavailable("Unexpected order book venue or size")
            return book

        return self._fetch(asset, feeds, read_book)

    def quote(self, symbol: str, provider: str = "auto") -> Quote:
        asset = instrument(symbol)

        def read_quote(feed):
            quote = feed.quote(asset)
            if not isinstance(quote, Quote):
                raise FeedUnavailable("Invalid quote response")
            return quote

        return self._fetch(asset, self.select(asset, provider), read_quote)

    def history(
        self,
        symbol: str,
        interval: Interval = "1d",
        limit: int = 240,
        provider: str = "auto",
    ) -> History:
        asset = instrument(symbol)
        feeds = self.select(asset, provider, interval=interval, limit=limit)

        def read_history(feed):
            series = feed.history(asset, interval, limit)
            if not isinstance(series, History) or series.interval != interval or series.requested != limit:
                raise FeedUnavailable("Unexpected history interval or limit")
            return series

        return self._fetch(asset, feeds, read_history)
