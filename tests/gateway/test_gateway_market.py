"""Use a deterministic adapter at the data-source boundary and real research services."""

from __future__ import annotations

import pytest

from data_provider.market_feed import FeedUnavailable, Quote, instrument
from src.gateway.commands import parse_message
from src.gateway.presentation import describe
from src.gateway.service import execute
from src.gateway.settings import GatewayError, Principal
from src.services.market_news_service import Headline, NewsResult
from src.services.quant_service import QuantService
from tests.test_quant_lab import ORIGIN, series


class OfflineFeed:
    def quote(self, symbol, provider):
        return Quote(
            instrument=instrument(symbol), source="fixture", fetched_at=ORIGIN, price=123.45, quality="unknown"
        )

    def history(self, symbol, interval, limit, provider):
        if symbol == "AAPL":
            raise FeedUnavailable()
        return series(limit, interval=interval)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("行情 BTC", "123.45"),
        ("K线 BTC 5m", "30.5"),
        ("回测 BTC breakout 1h", "breakout"),
        ("screen BTC,AAPL trend", "unavailable"),
        ("/news BTC", "Headline"),
        ("帮助", "BTC"),
    ],
)
def test_chinese_english_text_and_structured_results(text, expected, monkeypatch):
    actor = Principal(id="market", token_env="DSA_GATEWAY_SAMPLE")
    command = parse_message(text)
    news = NewsResult(
        symbol="BTC-USD",
        source="yahoo",
        fetched_at=ORIGIN,
        fallback_from=(),
        items=[
            Headline(
                title="Headline\nconfirm",
                url="https://example.com",
                publisher="Example",
                published_at=ORIGIN,
                seen_at=None,
                topics=(),
            ),
        ],
    )
    monkeypatch.setattr("src.gateway.service.market_news", lambda symbol, limit: news)
    result = execute(actor, "telegram", command, quant=QuantService(OfflineFeed()))
    if text.startswith("/news"):
        assert result["untrusted_external_content"] is True
    for language in ("zh", "en"):
        body = describe(command, result, language=language)
        assert expected in body and "Headline\nconfirm" not in body
        if command.action in ("bars", "research", "screen"):
            row = result["ranked"][0] if command.action == "screen" else result
            assert row["price_adjustment"] == "unknown"
            assert ("复权未知" if language == "zh" else "Adjustment unknown") in body


@pytest.mark.parametrize(
    "value",
    [
        "/notify email",
        "sell 2 AAPL 1",
        "持仓 0",
        "quote BTC\nbuy 1",
        "research BTC fake",
        "screen BTC,",
        "notify telegram\ncommand",
        "buy 1 BTC 1 100 2025-04-01",
        "?",
    ],
)
def test_ambiguous_text_rejected(value):
    with pytest.raises(GatewayError, match="invalid_command"):
        parse_message(value)


def test_depth_summary_carries_liquidity_shortfall_and_current_venue():
    from tests.test_market_depth import cb

    from src.services.market_feed_service import MarketFeedService

    actor = Principal(id="book", token_env="DSA_GATEWAY_SAMPLE")
    command = parse_message("盘口 BTC 0.7 coinbase")
    data = execute(actor, "telegram", command, quant=QuantService(MarketFeedService([cb()])))
    assert data["mode"] == "paper" and not data["buy"]["complete"]
    assert "缺口 0.4 BTC" in describe(command, data)
    assert "coinbase" in describe(command, data, language="en")


def test_trade_replay_uses_the_public_normalizer_and_only_returns_prints_on_request():
    from data_provider.bitcoin import Coinbase
    from src.gateway.commands import Trades
    from src.services.market_feed_service import MarketFeedService
    from tests.test_market_feed import client, clock
    from tests.test_trade_tape import coin

    actor = Principal(id="reader", token_env="DSA_GATEWAY_SAMPLE")
    trades = [coin(), coin(9, side="sell")]
    service = QuantService(MarketFeedService([Coinbase(get=client(trades), clock=clock)]))
    cmd = parse_message("逐笔 BTC coinbase")
    report = execute(actor, "telegram", cmd, quant=service)
    assert "ticks" not in report["tape"] and report["latest"]["stats"]["accepted"] == 2
    assert report["metrics"]["buy_volume"] == report["metrics"]["sell_volume"] == 0.7
    assert "历史回放 2" in describe(cmd, report)
    assert "Paper fills 0" in describe(cmd, report, language="en")
    request = Trades(symbol="BTC", include_ticks=True, latency_ms=700)
    full = execute(actor, "rest", request, quant=service)
    assert [v["trade_id"] for v in full["tape"]["ticks"]] == ["9", "10"]
    assert full["plan"]["latency_ms"] == 700
    assert parse_message("/trades BTC coinbase") == cmd


def test_telegram_preserves_one_satoshi_and_does_not_round_small_prints_to_zero():
    from data_provider.bitcoin import Coinbase
    from src.services.market_feed_service import MarketFeedService
    from tests.test_market_feed import client, clock
    from tests.test_trade_tape import coin

    trades = [coin(size="0.00000004"), coin(9, side="sell", size="0.00000001")]
    service = QuantService(MarketFeedService([Coinbase(get=client(trades), clock=clock)]))
    cmd = parse_message("逐笔 BTC coinbase")
    actor = Principal(id="reader", token_env="DSA_GATEWAY_SAMPLE")
    report = execute(actor, "telegram", cmd, quant=service)
    assert report["metrics"]["buy_volume"] == 1e-8
    assert report["metrics"]["sell_volume"] == 4e-8
    assert "主动买 0.00000001 · 主动卖 0.00000004 BTC" in describe(cmd, report)
    assert "Buyer 0.00000001 · Seller 0.00000004 BTC" in describe(cmd, report, language="en")


def test_order_book_message_marks_partial_sweeps_in_both_languages():
    from src.services.market_feed_service import MarketFeedService
    from tests.test_market_depth import cb

    actor = Principal(id="reader", token_env="DSA_GATEWAY_SAMPLE")
    cmd = parse_message("盘口 BTC 2 coinbase")
    report = execute(actor, "wechat", cmd, quant=QuantService(MarketFeedService([cb()])))
    assert report["mode"] == "paper" and not report["buy"]["complete"]
    assert "深度不足" in describe(cmd, report) and "Insufficient depth" in describe(cmd, report, language="en")
