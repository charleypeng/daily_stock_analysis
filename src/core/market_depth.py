"""Hypothetical sweeps of one visible order book. Never infer hidden liquidity."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Literal

from data_provider.market_feed import Contract, OrderBook, PriceLevel


class Sweep(Contract):
    filled: float
    unfilled: float
    notional: float
    levels_used: int
    complete: bool
    average_price: float | None
    impact_bps: float | None


class DepthView(Contract):
    mode: Literal["paper"] = "paper"
    book: OrderBook
    mid: float
    spread: float
    spread_bps: float
    bid_size: float
    ask_size: float
    imbalance: float
    quantity: float
    buy: Sweep
    sell: Sweep


def _sweep(levels: tuple[PriceLevel, ...], requested: Decimal) -> Sweep:
    remaining = requested
    notional = Decimal(0)
    best = Decimal(str(levels[0].price))
    for index, level in enumerate(levels, start=1):
        take = min(remaining, Decimal(str(level.size)))
        notional += take * Decimal(str(level.price))
        remaining -= take
        if not remaining:
            break
    # Partial depth has no valid full-size VWAP. Report quantities for inspection.
    average = notional / requested if not remaining else None
    return Sweep(
        filled=float(requested - remaining),
        unfilled=float(remaining),
        notional=float(notional),
        levels_used=index,
        complete=not remaining,
        average_price=float(average) if average is not None else None,
        impact_bps=float(abs(average - best) / best * 10000) if average is not None else None,
    )


def assess_depth(book: OrderBook, quantity: float) -> DepthView:
    if isinstance(quantity, bool) or not math.isfinite(quantity) or not 1e-8 <= quantity <= 1e6:
        raise ValueError("Invalid base quantity")
    requested = Decimal(str(quantity))
    ask, bid = Decimal(str(book.asks[0].price)), Decimal(str(book.bids[0].price))
    mid = (ask + bid) / 2
    bids = math.fsum(level.size for level in book.bids)
    asks = math.fsum(level.size for level in book.asks)
    return DepthView(
        book=book,
        mid=float(mid),
        spread=float(ask - bid),
        spread_bps=float(10000 * (ask - bid) / mid),
        bid_size=bids,
        ask_size=asks,
        imbalance=(bids - asks) / (bids + asks),
        quantity=quantity,
        buy=_sweep(book.asks, requested),
        sell=_sweep(book.bids, requested),
    )
