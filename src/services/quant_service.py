"""Bounded research and screening facade shared by human and machine clients."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from data_provider.market_feed import Contract, FeedUnavailable, Instant, Interval, PriceAdjustment, Source, instrument
from src.core.quant_lab import TEST_BARS, TRAIN_BARS, Decision, Performance, ResearchPlan, Study, research
from src.services.market_feed_service import MarketFeedService

Symbol = Annotated[str, Field(min_length=1, max_length=24)]


class ResearchRequest(Contract):
    limit: int = Field(default=240, ge=101, le=1000)
    plan: ResearchPlan = Field(default_factory=ResearchPlan)

    @model_validator(mode="after")
    def validate_history_length(self):
        if self.limit < self.plan.warmup + TRAIN_BARS + TEST_BARS:
            raise ValueError("Not enough bars for training and evaluation")
        return self


class StudyRequest(ResearchRequest):
    symbol: Symbol
    provider: Source = "auto"
    interval: Interval = "1d"


class ScreenRequest(ResearchRequest):
    symbols: tuple[Symbol, ...] = Field(min_length=1, max_length=10)
    target: Literal["long", "flat", "all"] = "all"

    @model_validator(mode="after")
    def unique(self):
        if len({instrument(s).symbol for s in self.symbols}) != len(self.symbols):
            raise ValueError("Duplicate symbols")
        return self


class Selection(Contract):
    symbol: str
    source: str
    price_adjustment: PriceAdjustment
    holdout_start: Instant
    latest: Decision
    holdout: Performance


class Exclusion(Contract):
    symbol: str
    reason: Literal["unavailable", "history", "stale", "target"]


class ScreenResult(Contract):
    ranked: tuple[Selection, ...]
    excluded: tuple[Exclusion, ...]
    ranking: Literal["holdout_excess_pct"] = "holdout_excess_pct"


class QuantService:
    def __init__(self, feeds: MarketFeedService | None = None):
        self.feeds = feeds or MarketFeedService()

    def study(self, request: StudyRequest) -> Study:
        series = self.feeds.history(request.symbol, request.interval, request.limit, request.provider)
        return research(series, request.plan)

    def screen(self, request: ScreenRequest) -> ScreenResult:
        ranked = []
        excluded = []
        for value in request.symbols:
            symbol = instrument(value).symbol
            try:
                study = self.study(StudyRequest(symbol=value, limit=request.limit, plan=request.plan))
            except FeedUnavailable:
                excluded.append(Exclusion(symbol=symbol, reason="unavailable"))
                continue
            except ValueError:
                excluded.append(Exclusion(symbol=symbol, reason="history"))
                continue
            if study.latest.target == "unavailable":
                excluded.append(Exclusion(symbol=symbol, reason="stale"))
            elif request.target not in ("all", study.latest.target):
                excluded.append(Exclusion(symbol=symbol, reason="target"))
            else:
                selected = next(r for r in study.results if r.strategy == request.plan.strategy)
                ranked.append(
                    Selection(
                        symbol=symbol,
                        source=study.history.source,
                        price_adjustment=study.history.price_adjustment,
                        holdout_start=study.holdout_start,
                        latest=study.latest,
                        holdout=selected.holdout,
                    )
                )
        ranked.sort(key=lambda item: (-item.holdout.excess_pct, item.symbol))
        return ScreenResult(ranked=ranked, excluded=excluded)
