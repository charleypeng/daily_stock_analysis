"""Quant API round trip with real calculations over controlled HTTP responses."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.quant import get_feeds, router
from data_provider.bitcoin import Coinbase
from data_provider.market_feed import FeedUnavailable
from src.services import market_news_service as news
from src.services.market_feed_service import MarketFeedService

NOW = datetime(2025, 7, 1, 12, 5, tzinfo=timezone.utc)


def get(url, **kwargs):
    base = NOW.replace(hour=0, minute=0)
    data = [
        [int((base - timedelta(days=i)).timestamp()), 599 - i, 602 - i, 600 - i, 601 - i, 100]
        for i in range(240, 0, -1)
    ]
    if url.endswith("/ticker"):
        data = dict(bid=599, ask=601, price=600, volume=123, time=NOW.isoformat())
    return httpx.Response(200, json=data, request=httpx.Request("GET", url))


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router, prefix="/quant")
    app.dependency_overrides[get_feeds] = lambda: MarketFeedService([Coinbase(get=get, clock=lambda: NOW)])
    with TestClient(app) as connection:
        yield connection


def test_discovery_and_replay_identical_to_study(client):
    assert "/quant/research" in client.get("/openapi.json").json()["paths"]
    assert client.get("/quant/providers").json()[0]["streaming"]
    assert client.get("/quant/strategies").json()["mode"] == "paper"
    assert client.get("/quant/quote", params={"symbol": "BTC"}).json()["price"] == 600
    data = client.get("/quant/bars", params={"symbol": "BTC"}).json()
    response = client.post("/quant/research", json={"symbol": "BTC"})
    assert response.status_code == 200 and response.json()["latest"]["target"] == "long"
    assert response.json()["history"] == data
    assert data["price_adjustment"] == "unadjusted"
    offline = client.post("/quant/research/replay", json={"history": data, "plan": {}})
    assert offline.json() == response.json()
    invalid = {**data, "price_adjustment": "forward"}
    assert client.post("/quant/research/replay", json={"history": invalid, "plan": {}}).status_code == 422
    data.pop("price_adjustment")
    legacy = client.post("/quant/research/replay", json={"history": data, "plan": {}})
    assert legacy.json()["history"]["price_adjustment"] == "unknown"
    assert len(response.json()["results"]) == 5
    assert response.json()["fills"][0]["reason"] == "signal"


def test_screen_discloses_why_symbols_were_excluded(client):
    result = client.post("/quant/screen", json={"symbols": ["BTC", "AAPL"]}).json()
    assert result["ranked"][0]["symbol"] == "BTC-USD"
    assert result["ranked"][0]["price_adjustment"] == "unadjusted"
    assert result["excluded"] == [{"symbol": "AAPL", "reason": "history"}]
    result = client.post("/quant/screen", json={"symbols": ["BTC"], "target": "flat"}).json()
    assert result["ranked"] == [] and result["excluded"][0]["reason"] == "target"
    assert client.post("/quant/screen", json={"symbols": ["BTC", "BTC-USD"]}).status_code == 422
    assert client.post("/quant/screen", json={"symbols": ["ABC"] * 11}).status_code == 422


def test_validation_and_provider_failure_are_distinct(client):
    for params in (
        {"symbol": "BTCUSDT"},
        {"symbol": "BTC", "provider": "localhost"},
        {"symbol": "BTC", "limit": 1001},
        {"symbol": "BTC", "interval": "60s"},
    ):
        assert client.get("/quant/bars", params=params).status_code == 422
    assert client.get("/quant/stream", params={"symbol": "AAPL"}).status_code == 422
    assert client.post("/quant/research", json={"symbol": "BTC", "plan": {"strategy": "eval"}}).status_code == 422
    assert client.post("/quant/research", json={"symbol": "BTC", "broker": "live"}).status_code == 422
    with patch.object(Coinbase, "quote", side_effect=FeedUnavailable("provider internals")):
        response = client.get("/quant/quote", params={"symbol": "BTC"})
    assert response.status_code == 503 and "provider internals" not in response.text


def test_tick_input_and_trace(client):
    tick = dict(
        symbol="BTC-USD", source="local", trade_id="1", event_time=NOW.isoformat(), price=100, size=1, side="buy"
    )
    response = client.post("/quant/replay", json={"ticks": [tick, tick]})
    assert response.json()["latest"]["stats"]["duplicate"] == 1
    for patch_ in ({"size": 0}, {"price": "NaN"}, {"side": "short"}, {"ask": 100}):
        assert client.post("/quant/replay", json={"ticks": [{**tick, **patch_}]}).status_code == 422


def test_malformed_or_duplicate_headlines_are_filtered_and_times_remain_distinct(client, monkeypatch):
    monkeypatch.setattr(news, "utc_now", lambda: NOW)
    monkeypatch.setattr(news, "_yahoo", MagicMock(side_effect=FeedUnavailable("offline")))
    monkeypatch.setattr(
        news,
        "_coindesk",
        lambda *_: [
            ("SEC news", "https://example.com/1", None, "2025-07-01T12:00:00Z"),
            ("sec news", "https://example.com/2", None, "2025-07-01T12:00:00Z"),
            ("New ETA", "https://example.com/1", None, "2025-07-01T12:00:00Z"),
            ("A headline", "https://example.com/3", NOW.timestamp(), None),
            ("Old", "https://example.com/4", "2024-06-30T00:00:01Z", None),
            ("Unknown date", "https://example.com/5", None, None),
            ("Bad link", "javascript:void(0)", None, "2025-07-01T12:00:00Z"),
        ],
    )
    configured = MagicMock()
    monkeypatch.setattr(news, "_configured", configured)
    data = client.get("/quant/news", params={"symbol": "BTC"}).json()
    assert data["fallback_from"] == ["yahoo"]
    assert [row["title"] for row in data["items"]] == ["A headline", "SEC news"]
    assert data["items"][1]["published_at"] is None
    assert data["items"][1]["topics"] == ["regulation"]
    configured.assert_not_called()


def test_sse_frames_are_finite_json_and_cleanup(client, monkeypatch):
    async def fake_events(self, *args):
        yield "tick", {"price": 11}
        yield "end", {"reason": "feed_unavailable"}

    monkeypatch.setattr("api.v1.endpoints.quant.TickHub.events", fake_events)
    response = client.get("/quant/stream", params={"symbol": "BTC"})
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.startswith('event: tick\ndata: {"price": 11}\n\n')
    assert "event: end" in response.text


def test_coindesk_preview_uses_validated_feed_and_explicit_bitcoin_titles(monkeypatch):
    from types import SimpleNamespace

    from src.services.intelligence_service import IntelligenceService

    monkeypatch.setattr(news, "utc_now", lambda: NOW)
    preview = MagicMock(
        return_value=[
            SimpleNamespace(title=title, url=f"https://www.coindesk.com/{i}", published_at=NOW.replace(tzinfo=None))
            for i, title in enumerate(("BTC spot ETF", "Other assets", "Bitcoin news"))
        ]
    )
    service = MagicMock(spec=IntelligenceService)
    service.preview_feed = preview
    with patch("src.services.intelligence_service.IntelligenceService", return_value=service):
        result = news.market_news("BTC", "coindesk")
        assert [i.title for i in result.items] == ["BTC spot ETF", "Bitcoin news"]
        assert result.items[0].published_at == NOW
        with pytest.raises(ValueError):
            news.market_news("AAPL", "coindesk")
    assert preview.call_count == 1
