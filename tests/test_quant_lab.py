"""Causality, cost accounting and risk constraints for the strategy lab."""

import math
from datetime import datetime, timedelta, timezone

import pytest

from data_provider.market_feed import SECONDS, Bar, History, instrument
from src.core.paper import PaperAccount, PaperCosts
from src.core.quant_lab import STRATEGIES, ResearchPlan, _simulate, research

ORIGIN = datetime(2024, 1, 1, tzinfo=timezone.utc)


def series(n=240, *, price=lambda i: 100 + 11 * math.sin(i / 11), interval="1d", quality="current"):
    step = timedelta(seconds=SECONDS[interval])
    bars = [
        Bar(
            start=ORIGIN + step * i,
            end=ORIGIN + step * (i + 1),
            open=price(max(i - 1, 0)),
            high=max(price(max(i - 1, 0)), price(i)) + 1,
            low=min(price(max(i - 1, 0)), price(i)) - 1,
            close=price(i),
            volume=30.5,
        )
        for i in range(n)
    ]
    return History(
        instrument=instrument("BTC"),
        source="fixture",
        interval=interval,
        requested=n,
        bars=bars,
        fetched_at=bars[-1].end,
        missing_intervals=0,
        quality=quality,
    )


def test_costs_and_cash_conserve_with_round_trip():
    account = PaperAccount(PaperCosts(capital=1_000, allocation_pct=100, fee_bps=10, slippage_bps=20))
    buy = account.target(True, 100, ORIGIN, timing="tick")
    assert buy.price == pytest.approx(100.2)
    assert buy.cash == 0
    assert buy.quantity * buy.price + buy.fee == pytest.approx(1000)
    assert account.target(True, 100, ORIGIN, timing="tick") is None
    sell = account.target(False, 100, ORIGIN, timing="tick")
    assert sell.price == pytest.approx(99.8)
    assert sell.realized_pnl == pytest.approx(-account.fees - account.slippage)
    assert sell.cash == pytest.approx(1000 + sell.realized_pnl)
    assert account.quantity == 0


def test_first_fill_open_after_signal_and_stop_gap_at_worse_price():
    bars = list(series(6, price=lambda _: 100).bars)
    bars[3] = bars[3].model_copy(update={"open": 75, "low": 70, "close": 75})
    costs = PaperCosts(fee_bps=0, slippage_bps=0, allocation_pct=100, stop_loss_pct=4, max_drawdown_pct=15)
    run = _simulate(tuple(bars), [False, True, True, True, True, True], 1, 6, costs)
    buy, sell = run.fills
    assert buy.time == bars[2].start and buy.side == "buy"
    assert sell.price == 75 and sell.time == bars[3].start and sell.reason == "stop"
    assert run.account.halted and run.values[-1] == 75_000


def test_intrabar_stop_and_reentry_require_fresh_signal():
    bars = list(series(6, price=lambda _: 100).bars)
    bars[1] = bars[1].model_copy(update={"low": 93})
    run = _simulate(
        tuple(bars), [True, True, True, False, True, True], 1, 6, PaperCosts(fee_bps=0, slippage_bps=0, stop_loss_pct=5)
    )
    _, stop, reentry = run.fills
    assert stop.price == 95 and stop.timing == "intrabar" and stop.time == bars[1].end
    assert reentry.time == bars[5].start


def test_zero_volume_does_not_rearm_a_stopped_long_signal():
    bars = list(series(7, price=lambda _: 100).bars)
    bars[1] = bars[1].model_copy(update={"low": 93})
    bars[2] = bars[2].model_copy(update={"volume": 0})
    costs = PaperCosts(fee_bps=0, slippage_bps=0, stop_loss_pct=5)
    run = _simulate(tuple(bars), [True] * 7, 1, 7, costs)
    assert [fill.reason for fill in run.fills] == ["signal", "stop"]
    assert run.account.stopped and run.account.quantity == 0
    reset = _simulate(tuple(bars), [True] * 4 + [False, True, True], 1, 7, costs)
    assert reset.fills[-1].time == bars[6].start and reset.fills[-1].side == "buy"


def test_drawdown_closes_at_next_open_and_never_restarts():
    bars = series(6, price=lambda i: [100, 90, 89, 90, 99, 105][i]).bars
    costs = PaperCosts(fee_bps=0, slippage_bps=0, allocation_pct=100, stop_loss_pct=25, max_drawdown_pct=5)
    run = _simulate(bars, [True] * 6, 1, 6, costs)
    assert [fill.reason for fill in run.fills] == ["signal", "drawdown"]
    assert run.fills[-1].time == bars[2].start
    assert run.values[-1] == pytest.approx(90_000)


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_future_shock_cannot_change_earlier_fills_or_walk_forward_selection(strategy):
    def price(i):
        return 100 + 11 * math.sin(i / 11) if i < 173 else 69 + (i - 173) * 0.5

    plan = ResearchPlan(strategy=strategy)
    original = research(series(), plan)
    shocked = research(series(price=price), plan)
    until = original.history.bars[173].start
    assert [p for p in original.curve if p.time <= until] == [p for p in shocked.curve if p.time <= until]
    assert [t for t in original.fills if t.time < until] == [t for t in shocked.fills if t.time < until]
    assert [f for f in original.folds if f.trained_through <= until] == [
        f for f in shocked.folds if f.trained_through <= until
    ]
    assert original.latest.as_of == original.history.bars[-1].end
    assert original.latest.factors["prior_high"] == max(b.high for b in original.history.bars[-31:-1])
    assert original.model_dump_json()


@pytest.mark.parametrize("length", [111, 112, 131, 175, 240, 360, 500])
def test_walk_forward_history_is_prefix_stable(length):
    plan = ResearchPlan(strategy="walk_forward")
    small = research(series(length), plan)
    large = research(series(length + 18), plan)
    assert small.curve == large.curve[: len(small.curve)]
    assert small.folds[-1].strategy == large.folds[len(small.folds) - 1].strategy
    assert all(f.test_start is None or f.trained_through <= f.test_start for f in small.folds)
    assert small.curve[0].time == small.first_execution
    assert small.first_execution < small.holdout_start < small.curve[-1].time
    assert len(small.results) == 5
    assert small.results[-1].full.end_equity == small.curve[-1].equity


def test_holdout_starts_flat_and_costs_reduce_simulated_pnl():
    history = series(price=lambda i: 100 + i)
    study = research(history, ResearchPlan(costs=PaperCosts(fee_bps=0, slippage_bps=0, allocation_pct=100)))
    metrics = study.results[0]
    assert metrics.full.net_return_pct == pytest.approx(metrics.full.benchmark_return_pct)
    assert metrics.holdout.net_return_pct == pytest.approx(metrics.holdout.benchmark_return_pct)
    assert metrics.holdout.net_return_pct < metrics.full.net_return_pct
    assert metrics.full.closed_trades == 0 and metrics.full.open_quantity > 0
    costly = research(history, ResearchPlan(costs=PaperCosts(allocation_pct=100)))
    assert costly.results[0].full.net_return_pct < metrics.full.net_return_pct


def test_flat_or_short_samples_do_not_invent_ratios():
    for data in (series(price=lambda _: 100), series(interval="1m")):
        result = research(data, ResearchPlan()).results[0].full
        assert result.sharpe is result.sortino is result.cagr_pct is result.calmar is None
        if data.interval == "1d":
            assert result.profit_factor is result.win_rate_pct is None
            assert result.net_return_pct == 0 and result.closed_trades == 0


def test_incomplete_data_cannot_issue_a_target():
    assert research(series(quality="stale"), ResearchPlan()).latest.target == "unavailable"
    with pytest.raises(ValueError, match="continuous"):
        research(series().model_copy(update={"missing_intervals": 1}), ResearchPlan())
    with pytest.raises(ValueError, match="completed bars"):
        research(series(110), ResearchPlan())
    with pytest.raises(ValueError):
        ResearchPlan(fast=20, slow=20)
