"""Keyless spot adapters. A request or stream uses exactly one exchange."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from data_provider.market_feed import (
    BITCOIN,
    SECONDS,
    Bar,
    FeedSpec,
    FeedUnavailable,
    History,
    Instrument,
    Interval,
    OrderBook,
    PriceLevel,
    Quote,
    Tick,
    TradeTape,
    utc_now,
)


def _spec(name: str, limit: int) -> FeedSpec:
    return FeedSpec(
        id=name,
        kind="spot",
        intervals=tuple(SECONDS),
        max_bars=limit,
        streaming=True,
        depth=True,
        max_trades=1000,
        requires_key=False,
    )


def _time(epoch) -> datetime:
    return datetime.fromtimestamp(int(epoch), timezone.utc)


def _bar(interval, timestamp, opening, high, low, close, volume) -> Bar:
    start = _time(timestamp)
    return Bar(
        start=start,
        end=start + timedelta(seconds=SECONDS[interval]),
        open=opening,
        high=high,
        low=low,
        close=close,
        volume=volume,
    )


class BitcoinFeed:
    spec: FeedSpec
    endpoint: str
    stream_url: str
    subscribe: dict

    def __init__(self, *, get=httpx.get, clock=utc_now, ws=connect):
        self.get = get
        self.clock = clock
        self.ws = ws

    def _read(self, path, **params):
        try:
            response = self.get(
                self.endpoint + path,
                params=params,
                timeout=httpx.Timeout(4.0, connect=2.0),
                headers={"Accept": "application/json"},
                follow_redirects=False,
            )
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise FeedUnavailable("Exchange request failed") from exc

    def _recent(self, limit: int):
        raise NotImplementedError

    def recent_trades(self, asset: Instrument, limit: int) -> TradeTape:
        self._validate(asset)
        if not 1 <= limit <= self.spec.max_trades:
            raise ValueError("Unsupported trade limit")
        try:
            resolution, rows = self._recent(limit)
            # These three venues use numerical trade identifiers. Seconds alone
            # cannot order simultaneous prints. Preserve their exchange order.
            ordered = {}
            for key, stamp, price, size, side in rows:
                identifier = str(key)
                if not identifier.isascii() or not identifier.isdecimal() or not int(identifier):
                    raise ValueError("Invalid trade id")
                tick = Tick(
                    symbol=asset.symbol,
                    source=self.spec.id,
                    trade_id=identifier,
                    event_time=stamp,
                    price=price,
                    size=size,
                    side=side,
                )
                if tick != ordered.setdefault(identifier, tick):
                    raise ValueError("Conflicting trade data")
            ticks = sorted(ordered.values(), key=lambda t: (t.event_time, int(t.trade_id)))[-limit:]
            now = self.clock()
            return TradeTape(
                instrument=asset,
                source=self.spec.id,
                fetched_at=now,
                requested=limit,
                resolution=resolution,
                ticks=ticks,
                quality="current" if (now - ticks[-1].event_time).total_seconds() <= 30 else "stale",
            )
        except (
            KeyError,
            IndexError,
            ValueError,
            TypeError,
            OverflowError,
            OSError,
        ) as exc:
            raise FeedUnavailable("Invalid trade history") from exc

    def _depth(self, levels: int):
        raise NotImplementedError

    def book(self, asset: Instrument, levels: int) -> OrderBook:
        self._validate(asset)
        if not 1 <= levels <= 50:
            raise ValueError("Invalid depth")
        try:
            bids, asks, timestamp = self._depth(levels)

            def ladder(rows):
                return tuple(PriceLevel(price=price, size=size) for price, size, *_ in rows[:levels])

            book = OrderBook(
                instrument=asset,
                source=self.spec.id,
                fetched_at=self.clock(),
                event_time=timestamp,
                bids=ladder(bids),
                asks=ladder(asks),
            )
            if book.event_time is None:
                return book
            lag = (book.fetched_at - book.event_time).total_seconds()
            return book.model_copy(update={"quality": "stale" if lag > 10 else "current"})
        except (ValueError, KeyError, IndexError, TypeError, OverflowError, OSError) as exc:
            raise FeedUnavailable("Invalid order book") from exc

    def _ticker(self) -> dict:
        raise NotImplementedError

    def _bars(self, interval: Interval, limit: int) -> list[Bar]:
        raise NotImplementedError

    def _ticks(self, message: dict) -> list[Tick]:
        raise NotImplementedError

    @staticmethod
    def _validate(asset):
        if asset.symbol != BITCOIN or asset.kind != "spot" or asset.currency != "USD":
            raise ValueError("Expected BTC-USD spot")

    def quote(self, asset: Instrument) -> Quote:
        self._validate(asset)
        try:
            data = self._ticker()
            now = self.clock()
            quote = Quote(instrument=asset, source=self.spec.id, fetched_at=now, volume_window="24h", **data)
            # A fetch time is not a trade timestamp. Kraken REST ticker lacks the latter.
            if quote.event_time is not None:
                status = "stale" if (now - quote.event_time).total_seconds() > 60 else "current"
                quote = quote.model_copy(update={"quality": status})
            return quote
        except (ValueError, KeyError, IndexError, TypeError, OverflowError, OSError) as exc:
            raise FeedUnavailable("Invalid spot quote") from exc

    def history(self, asset: Instrument, interval: Interval, limit: int) -> History:
        self._validate(asset)
        if interval not in self.spec.intervals or not 1 <= limit <= self.spec.max_bars:
            raise ValueError("Unsupported range")
        try:
            cutoff = self.clock()
            result = self._bars(interval, limit)
            bars = sorted((bar for bar in result if bar.end <= cutoff), key=lambda b: b.start)[-limit:]
            if not bars:
                raise FeedUnavailable("No completed bars")
            step = SECONDS[interval]
            missing = sum(int((b.start - a.end).total_seconds()) // step for a, b in zip(bars, bars[1:]))
            stale = (cutoff - bars[-1].end).total_seconds() >= step
            return History(
                instrument=asset,
                source=self.spec.id,
                fetched_at=self.clock(),
                interval=interval,
                price_adjustment="unadjusted",
                requested=limit,
                bars=bars,
                missing_intervals=missing,
                quality="stale" if stale else "current",
            )
        except (ValueError, KeyError, IndexError, TypeError, OverflowError, OSError) as exc:
            raise FeedUnavailable("Invalid spot history") from exc

    async def trades(self, asset: Instrument) -> AsyncIterator[Tick]:
        self._validate(asset)
        try:
            async with self.ws(
                self.stream_url,
                open_timeout=5,
                close_timeout=2,
                ping_interval=15,
                ping_timeout=10,
                max_size=1 << 20,
                max_queue=32,
            ) as stream:
                await stream.send(json.dumps(self.subscribe))
                while True:
                    message = json.loads(await asyncio.wait_for(stream.recv(), timeout=30))
                    if not isinstance(message, dict):
                        raise FeedUnavailable("Invalid trade envelope")
                    for tick in self._ticks(message):
                        yield tick
        except (
            WebSocketException,
            OSError,
            asyncio.TimeoutError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            OverflowError,
        ) as exc:
            raise FeedUnavailable("Trade feed interrupted") from exc


class Coinbase(BitcoinFeed):
    spec = _spec("coinbase", 300)
    endpoint = "https://api.exchange.coinbase.com/products/BTC-USD"
    stream_url = "wss://ws-feed.exchange.coinbase.com"
    subscribe = {"type": "subscribe", "product_ids": [BITCOIN], "channels": ["matches", "heartbeat"]}

    def _recent(self, limit):
        rows = self._read("/trades", limit=limit)
        # As on the match channel, side is the resting order.
        return "us", (
            (
                t["trade_id"],
                t["time"],
                t["price"],
                t["size"],
                self._aggressor(t["side"]),
            )
            for t in rows
        )

    @staticmethod
    def _aggressor(maker):
        return {"buy": "sell", "sell": "buy"}[maker]

    def _depth(self, levels):
        data = self._read("/book", level=2)
        if data.get("auction_mode"):
            raise FeedUnavailable("Market in auction")
        # Level 2 sizes are already aggregated. Do not multiply by order count.
        return data["bids"], data["asks"], data.get("time")

    def _ticker(self):
        data = self._read("/ticker")
        return dict(
            price=data["price"], bid=data["bid"], ask=data["ask"], volume=data["volume"], event_time=data["time"]
        )

    def _bars(self, interval, limit):
        # Make both bounds explicit. Coinbase may include candles before start.
        step = SECONDS[interval]
        end = int(self.clock().timestamp()) // step * step
        data = self._read(
            "/candles", granularity=step, start=_time(end - limit * step).isoformat(), end=_time(end).isoformat()
        )
        return [_bar(interval, ts, o, h, low, c, v) for ts, low, h, o, c, v in data]

    def _ticks(self, message):
        if message.get("type") == "error":
            raise FeedUnavailable("Subscription rejected")
        # last_match on subscribe is a snapshot. The exchange reports maker side.
        if message.get("type") != "match" or message.get("product_id") != BITCOIN:
            return []
        return [
            Tick(
                symbol=BITCOIN,
                source=self.spec.id,
                trade_id=str(message["trade_id"]),
                event_time=message["time"],
                price=message["price"],
                size=message["size"],
                side=self._aggressor(message["side"]),
            )
        ]


class Kraken(BitcoinFeed):
    spec = _spec("kraken", 719)
    endpoint = "https://api.kraken.com/0/public"
    stream_url = "wss://ws.kraken.com/v2"
    subscribe = {"method": "subscribe", "params": {"channel": "trade", "symbol": ["BTC/USD"], "snapshot": False}}

    def _result(self, path, **params):
        response = self._read(path, pair="XBTUSD", **params)
        if response["error"]:
            raise FeedUnavailable("Kraken request rejected")
        return response["result"]["XXBTZUSD"]

    def _recent(self, limit):
        rows = self._result("/Trades", count=limit)
        return "us", (
            (
                t[6],
                datetime.fromtimestamp(float(t[2]), timezone.utc),
                t[0],
                t[1],
                {"b": "buy", "s": "sell"}[t[3]],
            )
            for t in rows
        )

    def _depth(self, levels):
        data = self._result("/Depth", count=levels)
        # Per-level update times do not describe the time of the whole snapshot.
        return data["bids"], data["asks"], None

    def _ticker(self):
        data = self._result("/Ticker")
        return dict(price=data["c"][0], bid=data["b"][0], ask=data["a"][0], volume=data["v"][1])

    def _bars(self, interval, limit):
        # The last entry is always the in-progress interval, including on clock skew.
        data = self._result("/OHLC", interval=SECONDS[interval] // 60)
        return [_bar(interval, ts, o, h, low, c, v) for ts, o, h, low, c, _, v, _ in data[:-1]]

    def _ticks(self, message):
        if message.get("success") is False:
            raise FeedUnavailable("Subscription rejected")
        if message.get("channel") != "trade" or message.get("type") != "update":
            return []
        return [
            Tick(
                symbol=BITCOIN,
                source=self.spec.id,
                trade_id=str(t["trade_id"]),
                event_time=t["timestamp"],
                price=t["price"],
                size=t["qty"],
                side=t["side"],
            )
            for t in message["data"]
            if t["symbol"] == "BTC/USD"
        ]


class Bitstamp(BitcoinFeed):
    spec = _spec("bitstamp", 1000)
    endpoint = "https://www.bitstamp.net/api/v2"
    stream_url = "wss://ws.bitstamp.net"
    subscribe = {"event": "bts:subscribe", "data": {"channel": "live_trades_btcusd"}}

    def _recent(self, limit):
        # Public transactions use whole seconds. Never interpolate subsecond times.
        rows = self._read("/transactions/btcusd/", time="hour")
        return "s", (
            (
                t["tid"],
                _time(t["date"]),
                t["price"],
                t["amount"],
                {"0": "buy", "1": "sell"}[str(t["type"])],
            )
            for t in rows
        )

    def _depth(self, levels):
        data = self._read("/order_book/btcusd/", group=1)
        seconds, micros = divmod(int(data["microtimestamp"]), 1_000_000)
        return data["bids"], data["asks"], _time(seconds).replace(microsecond=micros)

    def _ticker(self):
        data = self._read("/ticker/btcusd/")
        return dict(
            price=data["last"],
            bid=data["bid"],
            ask=data["ask"],
            volume=data["volume"],
            event_time=_time(data["timestamp"]),
            change_pct=data.get("percent_change_24"),
            change_window="24h" if data.get("percent_change_24") is not None else None,
        )

    def _bars(self, interval, limit):
        data = self._read("/ohlc/btcusd/", step=SECONDS[interval], limit=limit, exclude_current_candle="true")
        return [
            _bar(interval, r["timestamp"], r["open"], r["high"], r["low"], r["close"], r["volume"])
            for r in data["data"]["ohlc"]
        ]

    def _ticks(self, message):
        if message.get("event") in ("bts:error", "bts:request_reconnect"):
            raise FeedUnavailable("Stream reset")
        if message.get("event") != "trade" or message.get("channel") != "live_trades_btcusd":
            return []
        trade = message["data"]
        seconds, micros = divmod(int(trade["microtimestamp"]), 1_000_000)
        return [
            Tick(
                symbol=BITCOIN,
                source=self.spec.id,
                trade_id=str(trade["id"]),
                event_time=_time(seconds).replace(microsecond=micros),
                price=trade["price"],
                size=trade["amount"],
                side={0: "buy", 1: "sell"}[trade["type"]],
            )
        ]
