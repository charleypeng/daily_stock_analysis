"""Closed-bar strategy research. Decisions at t can first trade at open[t+1]."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import Field, model_validator

from data_provider.market_feed import SECONDS, Bar, Contract, History, Instant
from src.core.paper import Fill, PaperAccount, PaperCosts
from src.quant_factors import compute_quant_factors

Strategy = Literal["trend", "breakout", "reversion", "momentum", "walk_forward"]
STRATEGIES = ("trend", "breakout", "reversion", "momentum", "walk_forward")
TRAIN_BARS = 60
TEST_BARS = 20


class ResearchPlan(Contract):
    strategy: Strategy = "trend"
    fast: int = Field(default=10, ge=2, le=60)
    slow: int = Field(default=30, ge=10, le=120)
    costs: PaperCosts = Field(default_factory=PaperCosts)

    @model_validator(mode="after")
    def order_windows(self):
        if self.fast >= self.slow:
            raise ValueError("fast must be less than slow")
        return self

    @property
    def warmup(self) -> int:
        return max(20, self.slow) + 1


class Performance(Contract):
    net_return_pct: float
    benchmark_return_pct: float
    excess_pct: float
    max_drawdown_pct: float
    exposure_pct: float
    annual_volatility_pct: float | None
    sharpe: float | None
    sortino: float | None
    cagr_pct: float | None
    calmar: float | None
    expected_shortfall_95_pct: float | None
    closed_trades: int
    win_rate_pct: float | None
    profit_factor: float | None
    fees: float
    slippage: float
    turnover: float
    end_equity: float
    open_quantity: float
    halted: bool


class CurvePoint(Contract):
    time: Instant
    equity: float
    benchmark: float
    drawdown_pct: float


class Fold(Contract):
    trained_through: Instant
    train_bars: int
    strategy: Strategy
    test_start: Instant | None
    test_end: Instant | None
    training_score: float


class Comparison(Contract):
    strategy: Strategy
    full: Performance
    holdout: Performance


class Decision(Contract):
    as_of: Instant
    active_strategy: Strategy
    target: Literal["long", "flat", "unavailable"]
    reason: Literal["signal", "stale", "drawdown", "stop", "no_volume"]
    factors: dict[str, float | None]


class Study(Contract):
    plan: ResearchPlan
    history: History
    first_execution: Instant
    holdout_start: Instant
    periods_per_year: float
    latest: Decision
    results: tuple[Comparison, ...]
    curve: tuple[CurvePoint, ...]
    fills: tuple[Fill, ...]
    folds: tuple[Fold, ...]


def _latch(entry, exit_):
    active = False
    targets = []
    for enter, leave in zip(entry, exit_):
        active = False if leave else (active or bool(enter))
        targets.append(active)
    return targets


def _signals(bars, plan):
    frame = pd.DataFrame([{k: getattr(bar, k) for k in ("open", "high", "low", "close", "volume")} for bar in bars])
    c = frame.close
    fast = c.rolling(plan.fast).mean()
    slow = c.rolling(plan.slow).mean()
    deviation = c.rolling(plan.slow).std(ddof=0)
    upper = frame.high.shift(1).rolling(plan.slow).max()
    lower = frame.low.shift(1).rolling(plan.fast).min()
    momentum = c.pct_change(plan.slow, fill_method=None)
    returns = c.pct_change(fill_method=None)
    noise = returns.rolling(plan.slow).std(ddof=0) * math.sqrt(plan.slow)
    signals = {
        "trend": (fast > slow).tolist(),
        "breakout": _latch(c > upper, c < lower),
        "reversion": _latch(c < slow - 2 * deviation, c >= slow),
        "momentum": _latch(momentum > noise, momentum <= 0),
    }
    # Keep existing technical-factor semantics; no daily annualization for intraday inputs.
    factors = compute_quant_factors(frame, code="research")
    snapshot = {
        "close": float(c.iloc[-1]),
        "fast_ma": float(fast.iloc[-1]),
        "slow_ma": float(slow.iloc[-1]),
        "prior_high": float(upper.iloc[-1]),
        "prior_low": float(lower.iloc[-1]),
        "lower_band": float((slow - 2 * deviation).iloc[-1]),
        "momentum_pct": float(momentum.iloc[-1] * 100),
        "noise_pct": float(noise.iloc[-1] * 100),
        "atr_14": factors.atr_14,
        "adx_14": factors.adx_14,
        "boll_pct_b": factors.boll_pct_b,
    }
    return signals, snapshot


@dataclass
class _Run:
    account: PaperAccount
    fills: list[Fill]
    values: list[float]
    benchmark: list[float]
    exposed: int = 0


def _simulate(bars: tuple[Bar, ...], targets: list[bool], start: int, end: int, costs: PaperCosts) -> _Run:
    """Half-open evaluation window [start,end). Always start flat with full cash."""
    book = PaperAccount(costs)
    run = _Run(book, [], [costs.capital], [costs.capital])
    reference = costs.capital / (bars[start].open * (1 + costs.slippage_bps / 1e4) * (1 + costs.fee_bps / 1e4))
    for i in range(start, end):
        bar = bars[i]
        # Do not use high, low, close or final volume when deciding at the open.
        gap_stop = book.quantity > 0 and bar.open <= book.stop_price
        target = targets[i - 1]
        # Zero volume blocks entry. It is not a flat signal that can rearm a stopped strategy.
        blocked_entry = target and not book.quantity and bars[i - 1].volume == 0
        if not blocked_entry:
            fill = book.target(
                target and not gap_stop, bar.open, bar.start, timing="open", reason="stop" if gap_stop else "signal"
            )
            if fill:
                run.fills.append(fill)
        if book.quantity:
            run.exposed += 1
            if bar.low <= book.stop_price:
                # Intrabar crossing time is unknown. Timestamp the observation at bar end.
                fill = book.target(False, book.stop_price, bar.end, timing="intrabar", reason="stop")
                run.fills.append(fill)
        run.values.append(book.mark(bar.close))
        run.benchmark.append(reference * bar.close)
    return run


def _drawdowns(values):
    data = np.array(values)
    return data / np.maximum.accumulate(data) - 1


def _performance(run, frequency, days):
    values = np.array(run.values)
    returns = np.diff(values) / values[:-1]
    total = values[-1] / values[0] - 1
    benchmark = run.benchmark[-1] / values[0] - 1
    drawdown = float(_drawdowns(values).min())
    pnl = [f.realized_pnl for f in run.fills if f.realized_pnl is not None]
    gains = sum(p for p in pnl if p > 0)
    losses = -sum(p for p in pnl if p < 0)
    vol = sharpe = sortino = cagr = tail = None
    # A few minutes of data are not a meaningful estimate of annual performance.
    if days >= 30 and len(returns) >= 30:
        sigma = returns.std(ddof=1)
        downside = np.sqrt(np.mean(np.minimum(0, returns) ** 2))
        vol = sigma * math.sqrt(frequency)
        if sigma > 1e-12:
            sharpe = returns.mean() / sigma * math.sqrt(frequency)
        if downside > 1e-12:
            sortino = returns.mean() / downside * math.sqrt(frequency)
    if days >= 365 and values[-1] > 0:
        cagr = (values[-1] / values[0]) ** (365.25 / days) - 1
    if len(returns) >= 20:
        tail = float(np.sort(returns)[: math.ceil(len(returns) * 0.05)].mean())
    return Performance(
        net_return_pct=100 * total,
        benchmark_return_pct=100 * benchmark,
        excess_pct=100 * (total - benchmark),
        max_drawdown_pct=100 * drawdown,
        exposure_pct=100 * run.exposed / len(returns),
        annual_volatility_pct=100 * vol if vol is not None else None,
        sharpe=sharpe,
        sortino=sortino,
        cagr_pct=100 * cagr if cagr is not None else None,
        calmar=cagr / abs(drawdown) if cagr is not None and drawdown < -1e-12 else None,
        expected_shortfall_95_pct=100 * tail if tail is not None else None,
        closed_trades=len(pnl),
        win_rate_pct=100 * sum(p > 0 for p in pnl) / len(pnl) if pnl else None,
        profit_factor=gains / losses if losses > 0 else None,
        fees=run.account.fees,
        slippage=run.account.slippage,
        turnover=run.account.turnover / values[0],
        end_equity=values[-1],
        open_quantity=run.account.quantity,
        halted=run.account.halted,
    )


def _walk_forward(bars, signals, start, costs):
    """Select on trailing net return plus (negative) drawdown. Freeze for 20 bars."""
    targets = [False] * len(bars)
    folds = []
    for boundary in range(start, len(bars) + 1, TEST_BARS):
        scores = {}
        for name, vector in signals.items():
            train = _simulate(bars, vector, boundary - TRAIN_BARS, boundary, costs)
            net = train.values[-1] / train.values[0] - 1
            scores[name] = net + float(_drawdowns(train.values).min())
        winner = max(scores, key=scores.get)
        # Decide at the last training close, never with the first test price.
        stop = min(boundary + TEST_BARS, len(bars) + 1)
        targets[boundary - 1 : stop - 1] = signals[winner][boundary - 1 : stop - 1]
        folds.append(
            Fold(
                trained_through=bars[boundary - 1].end,
                train_bars=TRAIN_BARS,
                strategy=winner,
                test_start=bars[boundary].start if boundary < len(bars) else None,
                test_end=bars[min(stop, len(bars)) - 1].end if boundary < len(bars) else None,
                training_score=scores[winner],
            )
        )
    return targets, folds


def research(history: History, plan: ResearchPlan) -> Study:
    """Compare all strategies on identical dates and retain the selected trade ledger."""
    bars = history.bars
    if history.missing_intervals != 0:
        raise ValueError("Research requires continuous, verified bars")
    start = plan.warmup + TRAIN_BARS
    if len(bars) < start + TEST_BARS:
        raise ValueError(f"At least {start + TEST_BARS} completed bars required")
    holdout = len(bars) - max(10, math.ceil((len(bars) - start) * 0.25))
    frequency = 365.25 * 86400 / SECONDS[history.interval] if history.instrument.kind == "spot" else 252
    signals, factors = _signals(bars, plan)
    signals["walk_forward"], folds = _walk_forward(bars, signals, start, plan.costs)
    comparisons = []
    selected = None
    for name, vector in signals.items():
        full = _simulate(bars, vector, start, len(bars), plan.costs)
        unseen = _simulate(bars, vector, holdout, len(bars), plan.costs)
        comparisons.append(
            Comparison(
                strategy=name,
                full=_performance(full, frequency, (bars[-1].end - bars[start].start).total_seconds() / 86400),
                holdout=_performance(unseen, frequency, (bars[-1].end - bars[holdout].start).total_seconds() / 86400),
            )
        )
        if plan.strategy == name:
            selected = full
    drawdowns = _drawdowns(selected.values)
    curve = [
        CurvePoint(time=bars[start].start, equity=plan.costs.capital, benchmark=plan.costs.capital, drawdown_pct=0)
    ]
    for i, bar in enumerate(bars[start:], start=1):
        curve.append(
            CurvePoint(
                time=bar.end,
                equity=selected.values[i],
                benchmark=selected.benchmark[i],
                drawdown_pct=100 * drawdowns[i],
            )
        )
    target = "long" if signals[plan.strategy][-1] else "flat"
    reason = "signal"
    if history.quality != "current":
        target, reason = "unavailable", "stale"
    elif selected.account.halted:
        target, reason = "flat", "drawdown"
    elif target == "long" and selected.account.stopped:
        target, reason = "flat", "stop"
    elif target == "long" and not selected.account.quantity and bars[-1].volume == 0:
        target, reason = "flat", "no_volume"
    return Study(
        plan=plan,
        history=history,
        first_execution=bars[start].start,
        holdout_start=bars[holdout].start,
        periods_per_year=frequency,
        latest=Decision(
            as_of=bars[-1].end,
            active_strategy=folds[-1].strategy if plan.strategy == "walk_forward" else plan.strategy,
            target=target,
            reason=reason,
            factors=factors,
        ),
        results=comparisons,
        curve=curve,
        fills=selected.fills,
        folds=folds,
    )
