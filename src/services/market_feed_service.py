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
    instrument,
)


class MarketFeedService:
    def __init__(self, feeds: Iterable[MarketFeed] | None = None):
        self.feeds = tuple(feeds) if feeds is not None else (Coinbase(), Kraken(), Bitstamp(), EquityFeed())
        if any(feed.spec.depth and not callable(getattr(feed, "book", None)) for feed in self.feeds):
            raise ValueError("Depth requires a book adapter")
        names = [f.spec.id for f in self.feeds]
        if len(set(names)) != len(names) or "auto" in names:
            raise ValueError("Provider ids must be unique")

    def providers(self) -> list[FeedSpec]:
        return [feed.spec for feed in self.feeds]

    def select(self, asset, provider, *, interval=None, limit=None, streaming=False, depth=False):
        candidates = [
            feed
            for feed in self.feeds
            if feed.spec.kind == asset.kind
            and provider in ("auto", feed.spec.id)
            and (interval is None or interval in feed.spec.intervals)
            and (limit is None or 1 <= limit <= feed.spec.max_bars)
            and (not streaming or feed.spec.streaming)
            and (not depth or feed.spec.depth)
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

    def book(self, symbol: str, levels: int = 10, provider: str = "auto") -> OrderBook:
        asset = instrument(symbol)
        if not 1 <= levels <= 50:
            raise ValueError("Invalid depth")
        feeds = self.select(asset, provider, depth=True)

        def read_book(feed):
            book = feed.book(asset, levels)
            if book.source != feed.spec.id or max(len(book.asks), len(book.bids)) > levels:
                raise FeedUnavailable("Unexpected order book venue or size")
            return book

        return self._fetch(asset, feeds, read_book)

    def quote(self, symbol: str, provider: str = "auto") -> Quote:
        asset = instrument(symbol)
        return self._fetch(asset, self.select(asset, provider), lambda feed: feed.quote(asset))

    def history(self, symbol: str, interval: Interval = "1d", limit: int = 240, provider: str = "auto") -> History:
        asset = instrument(symbol)
        feeds = self.select(asset, provider, interval=interval, limit=limit)
        return self._fetch(asset, feeds, lambda feed: feed.history(asset, interval, limit))
