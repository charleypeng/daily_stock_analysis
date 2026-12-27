"""Common deterministic, long-only paper execution for bars and trade ticks.

This module never contacts a broker, maintains credentials or modifies the
portfolio ledger. Fill prices include adverse slippage on both sides.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol

from pydantic import Field

from data_provider.market_feed import Contract, Instant


class PaperCosts(Contract):
    capital: float = Field(default=100_000, ge=1, le=1e10)
    allocation_pct: float = Field(default=90, gt=0, le=100)
    fee_bps: float = Field(default=10, ge=0, le=500)
    slippage_bps: float = Field(default=5, ge=0, le=500)
    stop_loss_pct: float = Field(default=6, gt=0, le=90)
    max_drawdown_pct: float = Field(default=15, gt=0, le=95)


class Fill(Contract):
    time: Instant
    timing: Literal["open", "intrabar", "tick"]
    reason: Literal["signal", "stop", "drawdown"]
    side: Literal["buy", "sell"]
    price: float = Field(gt=0)
    quantity: float
    fee: float
    slippage: float
    realized_pnl: float | None
    cash: float


class ExecutionPort(Protocol):
    def target(self, long: bool, price: float, at: datetime, *, timing: str, reason: str = "signal") -> Fill | None: ...


class PaperAccount:
    """Single instrument, fractional units, flat or long. No leverage or shorting."""

    def __init__(self, costs: PaperCosts):
        self.costs = costs
        self.cash = self.peak = costs.capital
        self.quantity = self.entry_price = self.entry_cost = 0.0
        self.halted = False
        self.stopped = False
        self.fees = self.slippage = self.turnover = 0.0

    def equity(self, price: float) -> float:
        return self.cash + self.quantity * price

    def mark(self, price: float) -> float:
        value = self.equity(price)
        self.peak = max(self.peak, value)
        if value <= self.peak * (1 - self.costs.max_drawdown_pct / 100):
            self.halted = True
        return value

    @property
    def stop_price(self) -> float:
        return self.entry_price * (1 - self.costs.stop_loss_pct / 100)

    def target(self, long: bool, price: float, at: datetime, *, timing: str, reason: str = "signal") -> Fill | None:
        if self.halted:
            long, reason = False, "drawdown"
        if reason == "stop":
            self.stopped = True
        elif not long:
            # After a stop, require a flat signal before another entry.
            self.stopped = False
        if bool(self.quantity) == long or (long and self.stopped):
            return None
        executed = price * (1 + (1 if long else -1) * self.costs.slippage_bps / 10_000)
        rate = self.costs.fee_bps / 10_000
        realized = None
        if long:
            budget = self.cash * self.costs.allocation_pct / 100
            quantity = budget / (executed * (1 + rate))
            self.cash = max(0.0, self.cash - budget)
            self.quantity, self.entry_price, self.entry_cost = quantity, executed, budget
        else:
            quantity = self.quantity
            proceeds = quantity * executed * (1 - rate)
            self.cash += proceeds
            realized = proceeds - self.entry_cost
            self.quantity = self.entry_price = self.entry_cost = 0.0
        fee = quantity * executed * rate
        slippage = quantity * abs(executed - price)
        self.fees += fee
        self.slippage += slippage
        self.turnover += quantity * executed
        return Fill(
            time=at,
            timing=timing,
            reason=reason,
            side="buy" if long else "sell",
            price=executed,
            quantity=quantity,
            fee=fee,
            slippage=slippage,
            realized_pnl=realized,
            cash=self.cash,
        )
