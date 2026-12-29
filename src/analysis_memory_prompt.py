# -*- coding: utf-8 -*-
"""Render compact prior-analysis memory for the stock analysis prompt.

Only structured fields (date, score, whitelisted action enums, numeric price
levels) are injected so a previous LLM narrative cannot anchor or leak into the
new analysis.
"""

from __future__ import annotations

import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator, List, Optional

logger = logging.getLogger(__name__)

DEFAULT_DAYS = 30
DEFAULT_LIMIT = 3

# Set only by the daily pipeline. Chat payloads cannot supply the cutoff or
# remove the current-query exclusion in a fallback role.
_MEMORY_WINDOW: ContextVar[tuple[Optional[datetime], Optional[str]]] = ContextVar(
    "analysis_memory_window", default=(None, None)
)


@contextmanager
def analysis_memory_window(as_of: datetime, exclude_query_id: Optional[str]) -> Iterator[None]:
    token = _MEMORY_WINDOW.set((as_of, exclude_query_id))
    try:
        yield
    finally:
        _MEMORY_WINDOW.reset(token)


def current_memory_window() -> tuple[Optional[datetime], Optional[str]]:
    return _MEMORY_WINDOW.get()


_STOCK_ACTIONS = frozenset({"buy", "add", "hold", "reduce", "sell", "watch", "avoid", "alert"})
_INDEX_FORM_RE = re.compile(
    r"^(?:(?:sh|sz|csi)\d{6}|\d{6}\.(?:sh|sz|csi))$",
    re.IGNORECASE,
)


def _fmt_price(value: Any) -> Optional[str]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return f"{number:.6f}".rstrip("0").rstrip(".")


def valid_memory_action(value: Any) -> bool:
    return isinstance(value, str) and value in _STOCK_ACTIONS


def structured_advice(record: Any) -> Optional[str]:
    """Return only a whitelisted action enum from stored JSON, never model prose."""
    raw = getattr(record, "raw_result", None)
    if isinstance(raw, str) and raw:
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raw = None
    if not isinstance(raw, dict):
        return None
    for key in ("action", "decision_type"):
        value = str(raw.get(key) or "").strip().lower()
        if key == "action" and valid_memory_action(value):
            return value
        if key == "decision_type" and value in {"buy", "hold", "sell"}:
            return value
    return None


def _record_line(record: Any, language: str) -> str:
    created_at = getattr(record, "created_at", None)
    date_text = created_at.strftime("%Y-%m-%d") if hasattr(created_at, "strftime") else "unknown"
    parts: List[str] = [date_text]
    score = getattr(record, "sentiment_score", None)
    if score is not None:
        parts.append(f"score={score}")
    advice = structured_advice(record)
    if advice:
        parts.append(f"advice={advice}")
    for label, attr in (("buy", "ideal_buy"), ("stop", "stop_loss"), ("target", "take_profit")):
        price = _fmt_price(getattr(record, attr, None))
        if price is not None:
            parts.append(f"{label}={price}")
    return "- " + " | ".join(parts)


def _section_text(lines: List[str], count: int, days: int, language: str) -> str:
    body = "\n".join(lines)
    if language in ("en", "ko"):
        return (
            f"\n\n## 🧠 Prior Analysis Memory\n"
            f"Most recent {count} saved analyses for this stock within {days} days "
            f"(structured fields only):\n\n{body}\n\n"
            "Rules:\n"
            "- Prior analyses are continuity context only, not a buy/sell basis; "
            "base this decision on the latest data.\n"
            "- Do not describe or justify changes from prior advice in the report; "
            "the report must stand on the latest data only.\n"
        )
    return (
        f"\n\n## 🧠 历史分析参考\n"
        f"以下为该股票近 {days} 天内最近 {count} 次已保存分析（仅结构化字段）：\n\n{body}\n\n"
        "使用规则：\n"
        "- 历史记录仅作连续性参考，不构成买卖依据；本次判断必须基于最新数据。\n"
        "- 请勿在报告正文中描述或解释本次与历史建议的变化，报告结论仅基于最新数据。\n"
    )


def stock_subject(code: str, market: Optional[str] = None) -> str:
    """Resolve the same fully qualified identity for analysis and portfolio rows."""
    from src.services.stock_code_utils import resolve_daily_stock_identity
    from src.services.stock_list_parser import ParseStatus, parse_analysis_target

    target = parse_analysis_target(code)
    if target.asset_type == ParseStatus.INDEX and not market:
        return f"index:{target.canonical_id}"
    identity = resolve_daily_stock_identity(code, market_hint=market)
    if not identity or (market and identity.market != market):
        raise ValueError("Unresolved memory subject")
    if identity.market == "hk":
        symbol = "hk" + identity.normalized_code
    elif identity.market in {"jp", "kr", "tw", "au"}:
        symbol = identity.refill_code or identity.normalized_code
    else:
        symbol = target.canonical_id
    if not re.fullmatch(r"[A-Za-z0-9.^_-]{1,24}", symbol):
        raise ValueError("Invalid memory symbol")
    return f"{identity.market}:{symbol}"


def memory_history_candidates(code: str) -> List[str]:
    """Filter legacy aliases by asset and market before the SQL row limit."""
    text = str(code or "").strip()
    if not text:
        return []
    try:
        from src.services.history_service import HistoryService

        candidates = HistoryService._history_code_filter_candidates(text)
    except Exception:
        return [text]
    if _INDEX_FORM_RE.match(text):
        # Without a loadable index registry the parser degrades index codes to
        # stocks, so alias expansion would pull in the same-number stock.
        try:
            from src.services.stock_list_parser import (
                ParseStatus,
                default_index_registry,
                parse_analysis_target,
            )

            registry = default_index_registry()
            if len(registry) == 0:
                return [text]
            target = parse_analysis_target(text, registry)
            if target.asset_type == ParseStatus.UNSUPPORTED:
                return [text]
        except Exception:
            return [text]
    # History search can include every interpretation of a numeric code.
    # Memory must not mix these (e.g. 005930.KS and 005930.SZ).
    try:
        subject = stock_subject(text)
    except ValueError:
        return [text]
    matches = []
    for candidate in candidates:
        try:
            if stock_subject(candidate) == subject:
                matches.append(candidate)
        except ValueError:
            continue
    return matches or [text]


def build_analysis_memory_section(
    code: str,
    *,
    db: Any = None,
    days: int = DEFAULT_DAYS,
    limit: int = DEFAULT_LIMIT,
    report_language: str = "zh",
    exclude_query_id: Optional[str] = None,
    as_of: Optional[datetime] = None,
    config: Any = None,
    portfolio_context: Optional[dict] = None,
    magpie_only: bool = False,
) -> str:
    """Return a prompt section with recent structured analyses, or "" when unavailable."""
    if not code:
        return ""
    language = report_language if report_language in ("en", "ko") else "zh"
    candidates = memory_history_candidates(code)
    if not candidates:
        return ""
    try:
        if db is None:
            from src.storage import get_db

            db = get_db()
        cutoff = as_of if as_of is not None else datetime.now(timezone.utc)
        records = list(
            db.get_analysis_history(
                code=candidates,
                days=days,
                limit=limit,
                exclude_query_id=exclude_query_id,
                as_of=cutoff,
            )
        )
        lines = [] if magpie_only else [_record_line(record, language) for record in records]
        section = _section_text(lines, len(lines), days, language) if lines else ""
    except Exception as exc:
        logger.debug("[AnalysisMemory] history lookup skipped (%s)", type(exc).__name__)
        return ""
    project = getattr(config, "magpie_memory_project", "")
    if isinstance(project, str) and project:
        from src.services.magpie_memory import recall_hints

        hints = recall_hints(
            db, config, code, candidates=candidates, records=records, as_of=cutoff, days=days,
            exclude_query_id=exclude_query_id, portfolio_context=portfolio_context,
        )
        if hints:
            heading = {
                "zh": "Magpie 研究记忆（仅作背景，请以本次数据为准，不复述个人交易）",
                "en": "Magpie memory (background only, use current data and omit personal trades from the report)",
                "ko": "Magpie 기억 (참고용으로만 사용하고 개인 거래 내역은 보고서에서 제외하세요)",
            }[language]
            section += "\n\n## " + heading + "\n- " + "\n- ".join(hints) + "\n"
    return section
