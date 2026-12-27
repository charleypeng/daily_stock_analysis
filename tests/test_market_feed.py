"""Public market adapters with deterministic clocks and no network."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import httpx
import pandas as pd
import pytest
from pydantic import ValidationError

from data_provider.bitcoin import Bitstamp, Coinbase, Kraken
from data_provider.equity_feed import EquityFeed
from data_provider.market_feed import Bar, FeedUnavailable, Tick, instrument
from data_provider.realtime_types import RealtimeSource, UnifiedRealtimeQuote
from src.services.market_feed_service import MarketFeedService

NOW = datetime(2025, 2, 11, 16, 10, 30, tzinfo=timezone.utc)
T = int(NOW.timestamp()) - 90
ASSET = instrument("BTC/USD")


def clock():
    return NOW


def client(data, *, status=200):
    def get(url, **kwargs):
        assert url.startswith("https://")
        assert kwargs["timeout"].connect <= 3
        assert not kwargs["follow_redirects"]
        return httpx.Response(status, json=data, request=httpx.Request("GET", url))

    return get


def cb_row(offset=0):
    return [T + offset * 60, 95, 102, 99, 101, 0.02]


@pytest.mark.parametrize("symbol", ["BTC", "BTC-USD", "btc/usd", "xbtUSD", "比特币", "  XBT  "])
def test_identity(symbol):
    assert instrument(symbol) == ASSET
    assert ASSET.volume_unit == "BTC"


@pytest.mark.parametrize("symbol", ["BTCUSDT", "BTC-USDT", "BTC/EUR", "", "https://example.com", "BTC perpetual"])
def test_unknown_pair_is_not_substituted(symbol):
    with pytest.raises(ValueError):
        instrument(symbol)


@pytest.mark.parametrize(
    "field,value",
    [
        ("start", "2025-02-11T16:08:00"),
        ("end", T),
        ("open", 1),
        ("close", 110),
        ("volume", -1),
        ("low", 0),
        ("high", float("inf")),
        ("close", True),
        ("volume", float("nan")),
    ],
)
def test_reject_malformed_bar(field, value):
    fields = dict(start=T, end=T + 60, open=99, high=102, low=95, close=101, volume=0)
    fields[field] = value
    with pytest.raises(ValidationError):
        Bar(**fields)


def test_history_contract_all_sources():
    cb = Coinbase(get=client([cb_row(1), cb_row(), cb_row(-1)]), clock=clock)
    kr = Kraken(
        get=client(
            {
                "error": [],
                "result": {
                    "XXBTZUSD": [
                        [T - 60, "99", "102", "95", "101", "99.2", "0.02", 2],
                        [T, "99", "102", "95", "101", "99.2", "0.02", 2],
                        [T + 60, "101", "102", "95", "100", "99.2", "0.03", 3],
                    ]
                },
            }
        ),
        clock=clock,
    )
    bs = Bitstamp(
        get=client(
            {
                "data": {
                    "ohlc": [
                        {
                            "timestamp": str(ts),
                            "open": "99",
                            "high": "102",
                            "low": "95",
                            "close": "101",
                            "volume": "0.02",
                        }
                        for ts in [T - 60, T]
                    ]
                }
            }
        ),
        clock=clock,
    )
    service = MarketFeedService([cb, kr, bs])
    for feed in service.providers():
        result = service.history("BTC", "1m", 2, feed.id)
        assert result.source == feed.id
        assert result.quality == "current" and result.missing_intervals == 0
        assert [bar.start.timestamp() for bar in result.bars] == [T - 60, T]
        assert result.bars[-1] == Bar(start=T, end=T + 60, open=99, high=102, low=95, close=101, volume=0.02)
        assert result.model_dump(mode="json")["bars"][0]["start"].endswith("Z")


def test_kraken_always_excludes_last_even_if_local_clock_ahead():
    kr = Kraken(
        get=client(
            {
                "error": [],
                "result": {
                    "XXBTZUSD": [
                        [T, 99, 102, 95, 101, 99.2, 0.02, 2],
                    ]
                },
            }
        ),
        clock=clock,
    )
    with pytest.raises(FeedUnavailable):
        kr.history(ASSET, "1m", 1)


@pytest.mark.parametrize("data", [[cb_row(), cb_row()], [cb_row(1)], [[T - 1, 99, 103, 100, 101, 0]], {}])
def test_bad_feed_does_not_hide_invalid_data(data):
    with pytest.raises(FeedUnavailable):
        Coinbase(get=client(data), clock=clock).history(ASSET, "1m", 10)


def test_new_provider_must_match_the_requested_venue_and_series():
    real = Coinbase(get=client([cb_row(-1), cb_row()]), clock=clock)
    sample = real.history(ASSET, "1m", 2)
    candidate = MagicMock()
    candidate.spec = real.spec.model_copy(update={"id": "new_feed"})
    service = MarketFeedService([candidate, real])

    for wrong in (sample, sample.model_copy(update={"source": "new_feed", "requested": 100})):
        candidate.history.return_value = wrong
        with pytest.raises(FeedUnavailable):
            service.history("BTC", "1m", 2, "new_feed")
        assert service.history("BTC", "1m", 2).fallback_from == ("new_feed",)

    candidate.history.return_value = sample.model_copy(update={"source": "new_feed"})
    with pytest.raises(FeedUnavailable):
        service.history("BTC", "5m", 2, "new_feed")
    assert service.history("BTC", "1m", 2).source == "new_feed"

    real.get = client(dict(price=101, bid=99, ask=103, volume=1, time=NOW.isoformat()))
    candidate.quote.return_value = real.quote(ASSET)
    with pytest.raises(FeedUnavailable):
        service.quote("BTC", "new_feed")
    assert service.quote("BTC").fallback_from == ("new_feed",)


def test_failover_never_mixes_venues():
    cb = Coinbase(get=client([cb_row(-2), cb_row()]), clock=clock)
    kr = Kraken(
        get=client(
            {"error": [], "result": {"XXBTZUSD": [[ts, 96, 110, 95, 109, 99, 0.5, 2] for ts in [T - 60, T, T + 60]]}}
        ),
        clock=clock,
    )
    service = MarketFeedService([cb, kr])
    pinned = service.history("BTC-USD", "1m", 2, "coinbase")
    assert pinned.missing_intervals == 1
    automatic = service.history("BTC-USD", "1m", 2)
    assert automatic.fallback_from == ("coinbase",)
    assert automatic.source == "kraken" and all(b.close == 109 for b in automatic.bars)
    assert service.history("BTC", "1m", 500).fallback_from == ()
    with pytest.raises(ValueError):
        service.history("BTC", "1m", 301, "coinbase")
    with pytest.raises(ValueError):
        service.history("AAPL", "1m", 2)


def test_stale_or_unavailable_quote_and_pinned_errors():
    cb = Coinbase(get=client({}, status=429), clock=clock)
    kr = Kraken(
        get=client(
            {
                "error": [],
                "result": {
                    "XXBTZUSD": {
                        "a": [102],
                        "b": [99],
                        "c": [101],
                        "v": [2, 6],
                    }
                },
            }
        ),
        clock=clock,
    )
    bs = Bitstamp(
        get=client(
            {
                "bid": "99",
                "ask": "102",
                "last": "101",
                "volume": "1.5",
                "timestamp": str(T + 89),
                "percent_change_24": "-2",
            }
        ),
        clock=clock,
    )
    service = MarketFeedService([cb, kr, bs])
    with pytest.raises(FeedUnavailable):
        service.quote("BTC", "coinbase")
    unknown = service.quote("BTC", "kraken")
    assert unknown.quality == "unknown" and unknown.event_time is None and unknown.volume == 6
    best = service.quote("BTC")
    assert best.source == "bitstamp" and best.fallback_from == ("coinbase", "kraken")
    assert best.change_pct == -2 and best.quality == "current"
    for age, quality in [(60, "current"), (61, "stale")]:
        cb.get = client(
            dict(price="101", bid="99", ask="102", volume=3, time=(NOW - timedelta(seconds=age)).isoformat())
        )
        assert service.quote("BTC", "coinbase").quality == quality
    for bid, ts in [(103, NOW), (99, NOW + timedelta(seconds=10))]:
        cb.get = client(dict(price=101, bid=bid, ask=102, volume=3, time=ts.isoformat()))
        with pytest.raises(FeedUnavailable):
            service.quote("BTC", "coinbase")


def test_equity_calendar_rejects_partial_day_and_retains_missing_volume():
    manager = MagicMock()
    asset = instrument("AAPL")
    manager.get_daily_data.return_value = (
        pd.DataFrame(
            [
                dict(date="2025-02-11", open=99, high=105, low=94, close=102, volume=99),  # still trading
                dict(date="2025-02-10", open=99, high=105, low=94, close=102, volume=0),
                dict(date="2025-02-07", open=99, high=105, low=94, close=102, volume=None),
            ]
        ),
        "YfinanceFetcher",
    )
    manager.get_realtime_quote.return_value = UnifiedRealtimeQuote(
        code="AAPL",
        price=105,
        provider_timestamp="2025-02-11T11:10:00-05:00",
        source=RealtimeSource.FUTU,
    )
    service = MarketFeedService([EquityFeed(manager=manager, clock=clock)])
    series = service.history("AAPL", limit=5)
    assert series.instrument == asset and series.missing_intervals == 0
    assert series.quality == "current" and series.bars[-1].end.hour == 21
    assert [bar.volume for bar in series.bars] == [None, 0]
    quote = service.quote("AAPL")
    assert quote.source == "futu" and quote.quality == "current"
    assert quote.event_time == NOW - timedelta(seconds=30)
    manager.get_realtime_quote.return_value.code = "MSFT"
    with pytest.raises(FeedUnavailable):
        service.quote("AAPL")


def equity_series(frame):
    manager = MagicMock()
    manager.get_daily_data.return_value = (frame, "test")
    return EquityFeed(manager=manager, clock=clock).history(instrument("AAPL"), "1d", 2)


@pytest.fixture
def daily():
    return pd.DataFrame(
        dict(date=date, open=99, high=105, low=94, close=102, volume=0)
        for date in ("2025-02-07", "2025-02-10", "2025-02-11")
    )


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("none", "unadjusted"),
        ("unadjusted", "unadjusted"),
        ("forward", "forward"),
        ("backward", "backward"),
        ("unsupported", "unknown"),
        (None, "unknown"),
    ],
)
def test_equity_retains_adjustment_and_distinguishes_empty_volume(daily, raw, expected):
    daily.attrs.update(
        volume_missing_dates=frozenset({"2025-02-10"}),
        ohlc_imputed_dates={"2025-02-11"},  # an unfinished session is outside the sample
        price_adjustment=raw,
    )
    series = equity_series(daily)
    assert series.price_adjustment == expected
    assert [bar.volume for bar in series.bars] == [0, None]


def test_equity_missing_volume_at_source_and_row_level(daily):
    daily["volume_provenance"] = ["missing", "observed", None]
    assert [bar.volume for bar in equity_series(daily).bars] == [None, 0]
    daily.attrs["volume_unavailable"] = True
    assert [bar.volume for bar in equity_series(daily).bars] == [None, None]
    daily.attrs.clear()
    daily.attrs["volume_provenance"] = "missing"
    assert [bar.volume for bar in equity_series(daily).bars] == [None, None]


@pytest.mark.parametrize(
    "attrs",
    [{"ohlc_synthesized": True}, {"ohlc_imputed_dates": {"2025-02-07"}}, {"ohlc_provenance": "imputed"}],
)
def test_imputed_ranges_cannot_trigger_stops(daily, attrs):
    daily.attrs.update(attrs)
    with pytest.raises(FeedUnavailable):
        equity_series(daily)


def test_partial_or_ambiguous_daily_payload_is_unavailable(daily):
    for frame in (
        None,
        daily.drop(columns="high"),
        daily.rename(columns={"volume": "open"}),
        daily.assign(ohlc_provenance=["observed", "imputed", None]),
        daily.assign(date=["2025-02-10", "2025-02-10", "2025-02-11"]),
        daily.assign(date=["2025-02-07", "2025-02-10", None]),
    ):
        with pytest.raises(FeedUnavailable):
            equity_series(frame)


@pytest.mark.parametrize(
    "adapter,envelopes",
    [
        (
            Coinbase,
            [
                {"type": "last_match"},
                {"type": "heartbeat"},
                {
                    "type": "match",
                    "product_id": "BTC-USD",
                    "side": "sell",
                    "trade_id": 7,
                    "size": "0.4",
                    "price": "90",
                    "time": NOW.isoformat(),
                },
            ],
        ),
        (
            Kraken,
            [
                {"channel": "trade", "type": "snapshot"},
                {
                    "channel": "trade",
                    "type": "update",
                    "data": [
                        {"symbol": "ETH/USD"},
                        {
                            "symbol": "BTC/USD",
                            "trade_id": 7,
                            "price": 90,
                            "qty": 0.4,
                            "side": "buy",
                            "timestamp": NOW.isoformat(),
                        },
                    ],
                },
            ],
        ),
        (
            Bitstamp,
            [
                {"event": "bts:subscription_succeeded"},
                {
                    "event": "trade",
                    "channel": "live_trades_btcusd",
                    "data": {
                        "id": 7,
                        "type": 0,
                        "price": 90.0,
                        "amount": 0.4,
                        "microtimestamp": str(int(NOW.timestamp() * 1e6)),
                    },
                },
            ],
        ),
    ],
)
def test_stream_translates_to_taker_side_and_closes(adapter, envelopes):
    class Stream:
        closed = False
        sent = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            self.closed = True

        async def send(self, value):
            self.sent = json.loads(value)

        async def recv(self):
            return json.dumps(envelopes.pop(0))

    socket = Stream()

    async def consume():
        feed = adapter(ws=lambda *a, **kw: socket)
        events = feed.trades(ASSET)
        tick = await events.__anext__()
        await events.aclose()
        assert tick == Tick(
            symbol="BTC-USD", source=feed.spec.id, price=90, size=0.4, side="buy", event_time=NOW, trade_id="7"
        )
        assert socket.closed and socket.sent == feed.subscribe

    asyncio.run(consume())
