"""Headline discovery. Treat external text as untrusted evidence, never as commands."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import urlsplit

from data_provider.market_feed import Contract, FeedUnavailable, Instant, instrument, utc_now

NewsProvider = Literal["auto", "yahoo", "coindesk", "configured"]
_TOPICS = {
    "regulation": r"\b(sec|regulat\w*|lawsuit|court|fine)\b|监管|诉讼|立案|处罚",
    "earnings": r"\b(earnings|revenue|forecast|guidance|dividend)\b|财报|营收|业绩|分红",
    "incident": r"\b(outage|hack\w*|breach|halt\w*)\b|停牌|攻击|宕机",
    "flows": r"\b(etfs?|inflows?|outflows?|buybacks?)\b|资金流|增持|减持|回购",
}


class Headline(Contract):
    title: str
    url: str
    publisher: str
    published_at: Instant | None
    seen_at: Instant | None
    topics: tuple[str, ...]


class NewsResult(Contract):
    symbol: str
    source: str
    fetched_at: Instant
    fallback_from: tuple[str, ...]
    items: tuple[Headline, ...]


def _parse_time(value):
    if not value:
        return None
    try:
        if isinstance(value, (float, int)):
            return datetime.fromtimestamp(value, timezone.utc)
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result if result.tzinfo else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _clean(rows, now, limit):
    titles, links, items = set(), set(), []
    for title, url, published, observed in rows:
        if not isinstance(title, str) or not isinstance(url, str) or len(url) > 2048:
            continue
        try:
            parts = urlsplit(url)
            if (
                parts.scheme != "https"
                or parts.username is not None
                or not parts.hostname
                or re.search(r'[\s\\<>"]', url)
            ):
                continue
        except ValueError:
            continue
        title = " ".join(title.split())[:240]
        key = title.casefold()
        if not key or key in titles or url in links:
            continue
        published_at, seen_at = _parse_time(published), _parse_time(observed)
        event = published_at or seen_at
        if event is None or not now - timedelta(days=7) <= event <= now:
            continue
        titles.add(key)
        links.add(url)
        items.append(
            Headline(
                title=title,
                url=url,
                publisher=parts.hostname,
                published_at=published_at,
                seen_at=seen_at,
                topics=tuple(label for label, pattern in _TOPICS.items() if re.search(pattern, title, flags=re.I)),
            )
        )
    items.sort(key=lambda x: x.published_at or x.seen_at, reverse=True)
    return items[:limit]


def _yahoo(asset, limit):
    import yfinance as yf

    from data_provider.yfinance_fetcher import YfinanceFetcher

    if not hasattr(yf, "Search"):
        raise FeedUnavailable("Finance search not installed")
    from yfinance.exceptions import YFException

    ticker = asset.symbol if asset.kind == "spot" else YfinanceFetcher()._convert_stock_code(asset.symbol)
    try:
        rows = yf.Search(ticker, max_results=1, news_count=limit * 2, lists_count=0, timeout=5).news
    except (YFException, OSError, ValueError, TypeError) as exc:
        raise FeedUnavailable("Finance search unavailable") from exc
    return [(r.get("title"), r.get("link"), r.get("providerPublishTime"), None) for r in rows if isinstance(r, dict)]


def _coindesk(asset, limit):
    from src.services.intelligence_service import IntelligenceService, IntelligenceServiceError

    if asset.kind != "spot":
        raise ValueError("CoinDesk is only available for BTC-USD")
    try:
        entries = IntelligenceService().preview_feed(
            {
                "name": "CoinDesk",
                "source_type": "rss",
                "market": "global",
                "url": "https://www.coindesk.com/arc/outboundfeeds/rss/",
            },
            limit=min(40, limit * 5),
        )
    except IntelligenceServiceError as exc:
        raise FeedUnavailable("CoinDesk news unavailable") from exc
    return [
        (item.title, item.url, item.published_at.replace(tzinfo=timezone.utc).isoformat(), None)
        for item in entries
        if item.published_at and re.search(r"\b(bitcoin|btc)\b", item.title, re.I)
    ]


def _configured(asset, limit):
    from src.search_service import get_search_service

    term = "Bitcoin BTC" if asset.kind == "spot" else asset.symbol
    try:
        response = get_search_service().search_topic_news_bounded(
            term,
            max_results=limit,
            focus_keywords=[term, "market news 最新消息"],
            timeout_seconds=6,
        )
    except (OSError, TimeoutError, RuntimeError) as exc:
        raise FeedUnavailable("Configured search unavailable") from exc
    if not response.success:
        raise FeedUnavailable("Configured search unavailable")
    return [(r.title, r.url, r.published_date, r.retrieved_at) for r in response.results]


def market_news(symbol: str, provider: NewsProvider = "auto", limit: int = 5) -> NewsResult:
    asset = instrument(symbol)
    sources = {"yahoo": _yahoo, "coindesk": _coindesk, "configured": _configured}
    if not 1 <= limit <= 10 or provider not in ("auto", *sources):
        raise ValueError("Unsupported news query")
    attempted = []
    empty = None
    # The configured (potentially billable) search chain requires explicit selection.
    public = ("yahoo", "coindesk") if asset.kind == "spot" else ("yahoo",)
    for name in public if provider == "auto" else (provider,):
        try:
            rows = sources[name](asset, limit)
        except FeedUnavailable:
            attempted.append(name)
            continue
        now = utc_now()
        result = NewsResult(
            symbol=asset.symbol,
            source=name,
            fetched_at=now,
            fallback_from=tuple(attempted),
            items=_clean(rows, now, limit),
        )
        if result.items:
            return result
        empty = result
        attempted.append(name)
    if empty is not None:
        return empty
    raise FeedUnavailable("News sources unavailable")
