"""Check units at the provider boundary, including shared quote DataFrames."""

import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

from data_provider import akshare_fetcher as ak
from data_provider import efinance_fetcher as ef
from data_provider.base import cn_lots_to_shares
from data_provider.tickflow_fetcher import TickFlowFetcher
from data_provider.tickplus_fetcher import TickPlusFetcher


@pytest.fixture(params=[ak, ef], ids=["akshare", "efinance"])
def eastmoney(request, monkeypatch):
    module = request.param
    monkeypatch.setattr(module, "get_config", lambda: SimpleNamespace(enable_eastmoney_patch=False))
    cls = ak.AkshareFetcher if module is ak else ef.EfinanceFetcher
    fetcher = cls(sleep_min=0, sleep_max=0)
    monkeypatch.setattr(fetcher, "_set_random_user_agent", lambda: None)
    monkeypatch.setattr(fetcher, "_enforce_rate_limit", lambda: None)
    return module, fetcher


@pytest.mark.parametrize("code", ["600519", "513050"])
def test_eastmoney_history_converts_cn_lots_once(eastmoney, code, monkeypatch):
    module, fetcher = eastmoney
    raw = pd.DataFrame(
        {
            "日期": ["2025-03-03", "2025-03-04"],
            "开盘": [10.0, 10.0],
            "收盘": [10.0, 10.0],
            "最高": [10.0, 10.0],
            "最低": [10.0, 10.0],
            "成交量": ["123", "0"],
            "成交额": [123000.0, 0.0],
        }
    )
    call = MagicMock(return_value=raw)
    if module is ak:
        monkeypatch.setitem(
            sys.modules, "akshare", SimpleNamespace(stock_zh_a_hist=call, fund_etf_hist_em=call)
        )
    else:
        stock = SimpleNamespace(get_quote_history=call)
        monkeypatch.setitem(sys.modules, "efinance", SimpleNamespace(stock=stock))
    data = fetcher.get_daily_data(code, start_date="2025-03-03", end_date="2025-03-04")
    assert data["volume"].tolist() == [12300, 0]
    assert data["amount"].tolist() == [123000.0, 0.0]
    assert raw["成交量"].tolist() == ["123", "0"]


@pytest.mark.parametrize("code", ["600519", "513050"])
@pytest.mark.parametrize(
    ("lots", "expected"),
    [
        ("12961671", 1296167100),
        ("0", 0),
        ("-", None),
        (None, None),
    ],
)
def test_eastmoney_live_quotes_do_not_rescale_cached_rows(eastmoney, code, lots, expected, monkeypatch):
    module, fetcher = eastmoney
    cache_name = "_etf_realtime_cache" if code == "513050" else "_realtime_cache"
    prefix = "股票" if module is ef else ""
    # The ETF example in efinance.stock.get_realtime_quotes has a unit price near 1.444 yuan.
    raw = pd.DataFrame(
        [
            {
                prefix + "代码": code,
                prefix + "名称": "demo",
                "最新价": 1.444,
                "成交量": lots,
                "成交额": 1870845984.0,
                "量比": 0.92,
            }
        ]
    )
    monkeypatch.setattr(module, cache_name, {"data": raw, "timestamp": time.time(), "ttl": 60})
    for _ in range(2):
        quote = fetcher.get_realtime_quote(code)
        assert quote.volume == expected
        assert quote.amount == 1870845984.0
        if code == "600519":
            assert quote.volume_ratio == 0.92
        if expected:
            assert 1.433 <= quote.amount / quote.volume <= 1.455
    assert raw.iloc[0]["成交量"] == lots


@pytest.mark.parametrize(
    ("source", "method"),
    [("stock_zh_a_daily", "_fetch_stock_data_sina"), ("stock_zh_a_hist_tx", "_fetch_stock_data_tx")],
)
def test_other_akshare_branches_keep_share_units(source, method, monkeypatch):
    raw = pd.DataFrame(
        [
            {
                "date": "2025-03-03",
                "open": 10,
                "close": 10,
                "high": 10,
                "low": 10,
                "volume": 1057,
                "amount": 10570,
            }
        ]
    )
    monkeypatch.setitem(sys.modules, "akshare", SimpleNamespace(**{source: MagicMock(return_value=raw)}))
    monkeypatch.setattr(ak, "get_config", lambda: SimpleNamespace(enable_eastmoney_patch=False))
    monkeypatch.setattr(ak, "_akshare_call_with_timeout", lambda call, **kwargs: call())
    instance = ak.AkshareFetcher(sleep_min=0, sleep_max=0)
    monkeypatch.setattr(instance, "_set_random_user_agent", lambda: None)
    monkeypatch.setattr(instance, "_enforce_rate_limit", lambda: None)
    actual = getattr(instance, method)("600519", "2025-03-03", "2025-03-03")
    assert instance._normalize_data(actual, "600519")["volume"].tolist() == [1057]


@pytest.mark.parametrize(
    ("lots", "expected"),
    [("1.15", 115), (12.5, 1250), (0, 0), ("--", None), (None, None), (-1, None), (float("inf"), None)],
)
def test_daily_and_snapshot_units_agree(lots, expected):
    value = cn_lots_to_shares(pd.Series([lots])).iloc[0]
    assert pd.isna(value) if expected is None else value == expected
    tickflow = TickFlowFetcher(api_key="test")._quote_to_unified_quote(
        "600519", {"last_price": 10, "volume": lots}
    )
    tickplus = TickPlusFetcher("test")._quote_from_row(
        {"c": 10, "pc": 9.9, "v": lots}, "600519", "600519.SH", factor=False
    )
    assert tickflow.volume == tickplus.volume == expected


def test_efinance_already_normalized_volume_is_not_converted_twice(monkeypatch):
    raw = pd.DataFrame([{"code": "600519", "name": "demo", "price": 10, "volume": 1057}])
    monkeypatch.setattr(ef, "get_config", lambda: SimpleNamespace(enable_eastmoney_patch=False))
    monkeypatch.setattr(ef, "_realtime_cache", {"data": raw, "timestamp": time.time(), "ttl": 60})
    assert ef.EfinanceFetcher().get_realtime_quote("600519").volume == 1057
