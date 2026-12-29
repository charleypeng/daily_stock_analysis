"""Personal Daily Stock research exported to a single Magpie project."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import select

from src.agent.magpie_mcp import MagpieError, valid_memory_project
from src.agent.magpie_memory_client import MemoryMatch, memory_client
from src.analysis_memory_prompt import structured_advice
from src.config import get_config
from src.repositories.backtest_repo import backtest_result_filters
from src.repositories.portfolio_repo import PortfolioRepository
from src.services.news_citations import stored_news_citations
from src.services.portfolio_service import PortfolioService
from src.services.stock_code_utils import resolve_daily_stock_identity
from src.services.stock_list_parser import ParseStatus, parse_analysis_target
from src.storage import AnalysisHistory, BacktestResult, DatabaseManager, PortfolioTrade, memory_cutoff, read_only_database

logger = logging.getLogger(__name__)
MEMORY_TAG = "dsa-research-v1"
_WRITE_LOCK = threading.Lock()
_READ_SLOTS = threading.BoundedSemaphore(4)
_TIMEOUT = 8.0
_UNSAFE = re.compile(
    r"https?://|www\.|[/\\](?:home|users|root|app)[/\\]|@|[<>{}\x00-\x08\x0b-\x1f\x7f]"
    r"|(?i:bearer|password|secret|api[_ -]?key|token[=: ]|access[_ -]?token|sk-[\w-]+|ignore (?:all|previous)|"
    r"system prompt|memory_(?:save|forget)|web_(?:search|fetch)|tool_call|[A-Za-z0-9_-]{32,})"
    r"|密钥|密码|账号|账户名|交易备注|忽略.{0,10}指令|调用.{0,8}工具|\d{11,}"
)


def _digest(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()[:24]


def stock_subject(code: str, market: Optional[str] = None) -> str:
    """Resolve the same fully qualified identity for analysis and portfolio rows."""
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


def topic_tag(subject: str) -> str:
    return "dsa-topic-" + _digest(subject)


@dataclass(frozen=True)
class MemoryItem:
    category: str
    subject: str = field(repr=False)
    source_tag: str
    text: str = field(repr=False)
    hint: str = field(default="", repr=False)
    account_id: Optional[int] = field(default=None, repr=False)
    update_only: bool = False

    def arguments(self, project: str) -> dict[str, Any]:
        return {
            "scope": "project", "project": project, "kind": "episode", "text": self.text,
            "tags": [MEMORY_TAG, "dsa-" + self.category, self.source_tag, topic_tag(self.subject)],
        }


def _item(category: str, subject: str, key: tuple, body: str, **kwargs) -> MemoryItem:
    ref = _digest(category, subject, *key)
    return MemoryItem(category, subject, "dsa-item-" + ref, f"Daily Stock [{ref}] {body}", **kwargs)


def _summary(value: Any) -> str:
    """Export short prose only. Exclude credentials, directives, markup and raw URLs."""
    if not isinstance(value, str):
        return ""
    parts = []
    for line in value[:8192].splitlines():
        line = line.strip()
        if line.startswith(("#", ">", "|", "---")) or _UNSAFE.search(line):
            continue
        cleaned = " ".join(line.strip("-* ").replace("**", "").split())
        if len(cleaned) >= 12 and cleaned.isprintable():
            parts.append(cleaned)
        if sum(map(len, parts)) >= 220:
            break
    result = " ".join(parts)
    return result if len(result) <= 320 else result[:319] + "…"


def report_object(raw: str) -> dict:
    """Read a stored JSON object without treating prose as structured data."""
    try:
        value = json.loads(raw or "{}")
    except (ValueError, TypeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def report_methods(raw: dict) -> list[dict]:
    """Whitelist provenance for external copies. Never include paths, instructions or free-form labels."""
    from src.utils.market_review_region import MARKET_REVIEW_REGION_ORDER

    revisions = raw.get("skill_versions")
    methods = []
    for entry in revisions[:12] if isinstance(revisions, list) else ():
        if not isinstance(entry, dict):
            continue
        name, version, source = entry.get("name"), entry.get("version"), entry.get("source")
        digest, markets = entry.get("sha256"), entry.get("markets")
        if (isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name) and not _UNSAFE.search(name)
                and isinstance(version, str) and re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", version)
                and source in ("builtin", "local") and isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest)
                and isinstance(markets, list) and 1 <= len(markets) <= len(MARKET_REVIEW_REGION_ORDER)
                and all(m in MARKET_REVIEW_REGION_ORDER for m in markets)):
            methods.append({"name": name, "version": version, "source": source, "sha256": digest, "markets": markets})
    return methods


def report_item(row: AnalysisHistory) -> MemoryItem:
    if not row.id or not row.created_at or not (row.query_id or "").strip():
        raise ValueError("Missing report provenance")
    when = row.created_at.astimezone().isoformat(timespec="seconds")
    key = (row.id, row.query_id, row.created_at.isoformat())
    if row.report_type == "market_review":
        context = report_object(row.context_snapshot)
        region = context.get("market_review_region")
        region = region if region in ("cn", "hk", "us", "jp", "kr", "tw", "all", "both") else "market"
        payload = context.get("market_review_payload")
        summary = _summary(payload.get("summary")) if isinstance(payload, dict) else ""
        summary = summary or _summary(row.news_content) or _summary(row.analysis_summary)
        return _item("market", f"market:{region}", key, f"大盘复盘 #{row.id} · {when} · {region}。{summary}")
    subject = stock_subject(row.code)
    action = structured_advice(row) or "unknown"
    score = row.sentiment_score if type(row.sentiment_score) is int and 0 <= row.sentiment_score <= 100 else None
    hint = f"{when} action={action}" + (f" score={score}" if score is not None else "")
    sources = []
    raw = report_object(row.raw_result)
    for citation in stored_news_citations(raw, row.code)[:3]:
        if len(citation.url) <= 240:
            sources.append(citation.url)
    links = " 来源 " + " ".join(sources) if sources else ""
    methods = [f"{entry['name']}@{entry['version']}" for entry in report_methods(raw)[:5]]
    method_note = " 方法 " + " ".join(methods) if methods else ""
    return _item(
        "report", subject, key,
        f"个股分析 #{row.id} · {subject} · {hint}。{_summary(row.analysis_summary)}{method_note}{links}",
        hint=hint,
    )


def _number(value: Any) -> str:
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError("Invalid portfolio number")
    return f"{Decimal(str(value)):f}"


def _currency(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch("[A-Z]{3}", value):
        raise ValueError("Invalid portfolio currency")
    return value


def _trade_item(trade: PortfolioTrade, book: str, sales: dict, *, update_only: bool) -> MemoryItem:
    subject = stock_subject(trade.symbol, trade.market)
    if trade.side not in {"buy", "sell"}:
        raise ValueError("Invalid trade side")
    side = "买入" if trade.side == "buy" else "卖出"
    qty, price, fee, tax = map(_number, (trade.quantity, trade.price, trade.fee, trade.tax))
    net = Decimal(qty) * Decimal(price) * (-1 if trade.side == "buy" else 1) - Decimal(fee) - Decimal(tax)
    review = ""
    currency = _currency(trade.currency)
    if trade.side == "sell":
        if trade.id not in sales:
            raise ValueError("Sale unavailable in FIFO replay")
        basis, realized = sales[trade.id]
        review = f"FIFO 卖出成本 {_number(basis)}，已实现盈亏 {_number(realized)} {currency}。"
    return _item(
        "trade", subject, (book, trade.id, trade.created_at.isoformat()),
        f"交易复盘 #{trade.id} · {trade.trade_date} · 组合 {book} · {subject}。"
        f"{side} {qty}，成交单价 {price}，手续费 {fee}，税 {tax}，净现金流 {net:f} {currency}。{review}",
        hint=f"{trade.trade_date} trade={trade.side}", account_id=trade.account_id, update_only=update_only,
    )


class _KnownLedger(PortfolioRepository):
    """Portfolio replay filters by event date. Also enforce the ingestion time."""

    def __init__(self, db, end, account_ids):
        super().__init__(db_manager=db)
        self.end = end
        self.account_ids = account_ids
        self._trades = {}

    def _known(self, rows):
        return [r for r in rows if r.created_at and r.created_at <= self.end]

    def list_accounts(self, include_inactive=False):
        return [r for r in self._known(super().list_accounts())
                if self.account_ids is None or r.id in self.account_ids]

    def list_trades(self, account_id, as_of):
        # Use exactly the trade rows from which the sale basis was calculated.
        key = (account_id, as_of)
        if key not in self._trades:
            self._trades[key] = self._known(super().list_trades(account_id, as_of))
        return self._trades[key]

    def list_cash_ledger(self, account_id, as_of):
        return self._known(super().list_cash_ledger(account_id, as_of))

    def list_corporate_actions(self, account_id, as_of):
        return self._known(super().list_corporate_actions(account_id, as_of))


def _position_item(account_id: int, book: str, day: date, subject: str, currency: str, position: dict) -> MemoryItem:
    body = f"持仓快照 · {day} · 组合 {book} · {subject}。"
    if position:
        body += (f"持仓数量 {_number(position['quantity'])}，FIFO 平均成本 {_number(position['avg_cost'])}，"
                 f"总成本 {_number(position['total_cost'])} {currency}。")
    else:
        body += f"当前无持仓，成本为零 {currency}。"
    return _item(
        "position", subject, (book, currency), body,
        hint=f"{day} holding_state=" + ("holding" if position else "empty"), account_id=account_id,
    )


def _portfolio_items(db, start, end, *, changes=None, account_id=None, subject=None):
    # Incremental writes include just affected positions and newly recorded
    # trades. A cash deposit must not re-export a previously forgotten trade.
    account_ids = {c[0] for c in changes} if changes is not None else None
    if account_id is not None:
        account_ids = {account_id}
    repo = _KnownLedger(db, end, account_ids)
    service = PortfolioService(repo=repo)
    for account in repo.list_accounts():
        aid = account.id
        book = _digest(aid, account.created_at.isoformat())[:10]
        rows, sales = service.replay_trade_review(account, end.date())
        touched = set()
        added = set()
        revised_since = {}
        for cid, symbol, market, currency, trade_id, event_date in changes or ():
            if cid == aid:
                key = stock_subject(symbol, market), _currency(currency)
                touched.add(key)
                revised_since[key] = min(event_date, revised_since.get(key, event_date))
                if trade_id:
                    added.add(trade_id)
        positions = {}
        for position in rows:
            try:
                key = stock_subject(position["symbol"], position["market"]), _currency(position["currency"])
            except ValueError:
                logger.warning("Skipping unsupported Magpie position identity")
                continue
            positions[key] = position
        recent_trades = [row for row in repo.list_trades(aid, end.date()) if row.trade_date >= start.date()]
        if changes is None:
            # Reconciliation must also repair an interrupted close. A closed
            # position is absent from the snapshot, but present in the ledger.
            touched.update(positions)
            for trade in recent_trades:
                try:
                    touched.add((stock_subject(trade.symbol, trade.market), _currency(trade.currency)))
                except ValueError:
                    continue
        for key in sorted(touched):
            if subject is None or key[0] == subject:
                yield _position_item(aid, book, end.date(), *key, positions.get(key, {}))
        for trade in reversed(recent_trades):
            correction = changes is not None and trade.id not in added
            try:
                # Backdated trades or splits can change the basis of later
                # sales. Amend existing copies only, preserving withdrawals.
                if correction:
                    if trade.side != "sell":
                        continue
                    key = stock_subject(trade.symbol, trade.market), _currency(trade.currency)
                    if key not in revised_since or trade.trade_date < revised_since[key]:
                        continue
                item = _trade_item(trade, book, sales, update_only=correction)
            except ValueError:
                logger.warning("Skipping unsupported Magpie trade")
                continue
            if subject is None or item.subject == subject:
                yield item


def _reviews(db, start, end, *, review_keys=None, codes=None, exclude_query_id=None):
    query = select(BacktestResult, AnalysisHistory).join(AnalysisHistory).where(
        BacktestResult.evaluated_at.between(start, end), AnalysisHistory.created_at <= end,
        BacktestResult.eval_status == "completed", BacktestResult.code == AnalysisHistory.code,
        BacktestResult.stock_return_pct.is_not(None), AnalysisHistory.query_id.is_not(None),
    )
    if codes is not None:
        query = query.where(AnalysisHistory.code.in_(codes))
    if exclude_query_id:
        query = query.where(AnalysisHistory.query_id != exclude_query_id)
    query = query.order_by(BacktestResult.evaluated_at.desc())
    # Other windows and versions may have been intentionally withdrawn in Magpie.
    queries = (query,) if review_keys is None else (
        query.where(condition) for condition in backtest_result_filters(review_keys)
    )
    with db.get_session() as session:
        rows = (pair for statement in queries for pair in session.execute(statement))
        for row, source in rows:
            if not source.query_id or (row.analysis_date and row.analysis_date > end.date()):
                continue
            try:
                subject = stock_subject(row.code)
                result = _number(row.stock_return_pct)
            except ValueError:
                logger.warning("Skipping unsupported Magpie review")
                continue
            key = (source.id, source.query_id, source.created_at.isoformat(), row.eval_window_days, row.engine_version)
            yield _item(
                "review", subject, key,
                f"回测复盘 · 源报告 #{row.analysis_history_id} · {subject} · {row.evaluated_at.date()}。"
                f"观察窗口 {row.eval_window_days} 个交易日，标的涨跌幅 {result}%。",
                hint=f"{row.evaluated_at.date()} window_days={int(row.eval_window_days)} return_pct={result}",
            )


def _reports(rows):
    for row in rows:
        if row.query_id and row.code:
            try:
                yield report_item(row)
            except (TypeError, ValueError, RecursionError):
                logger.warning("Skipping unsupported Magpie report")


def collect_memory(
    db: DatabaseManager, *, as_of: datetime, days: int = 30, portfolio: bool = False,
) -> list[MemoryItem]:
    """Read local sources without a quote refresh, a model call or a snapshot write."""
    end = memory_cutoff(as_of).astimezone().replace(tzinfo=None)
    start = end - timedelta(days=days)
    with db.get_session() as session:
        reports = session.scalars(select(AnalysisHistory).where(
            AnalysisHistory.created_at.between(start, end),
        ).order_by(AnalysisHistory.created_at.desc(), AnalysisHistory.id.desc()))
        items = list(_reports(reports))
    items.extend(_reviews(db, start, end))
    if portfolio:
        items.extend(_portfolio_items(db, start, end))
    return items


def _enabled(config) -> bool:
    return valid_memory_project(getattr(config, "magpie_memory_project", None))


def _reason(exc: Exception) -> str:
    return str(exc) if isinstance(exc, MagpieError) else type(exc).__name__


async def _sync(config, items, *, write: bool, as_of: datetime):
    saved = unchanged = 0
    async with memory_client(config, timeout=_TIMEOUT, write=write) as client:
        for item in items:
            if item.account_id is not None and config.magpie_memory_portfolio is not True:
                continue
            args = item.arguments(client.project)
            # Reconciliation and repair must agree after midnight and after a lost acknowledgement.
            current = await client.find_source(args["tags"])
            if current and (current.text == item.text or _matches(item, current, as_of, days=30)):
                unchanged += 1
            elif write and (current or not item.update_only):
                await client.save_verified(args, current)
                saved += 1
    return saved, unchanged


def sync_recent(db: DatabaseManager, config, *, write: bool = False) -> tuple[int, int, int]:
    """Explicit backfill/reconciliation. By default only compare, never save."""
    if not _enabled(config):
        raise MagpieError("invalid_memory_project")
    with _WRITE_LOCK:
        as_of = datetime.now(timezone.utc)
        items = collect_memory(db, as_of=as_of, portfolio=config.magpie_memory_portfolio is True)
        # An explicit check must verify project access even on a fresh installation.
        saved, unchanged = asyncio.run(asyncio.wait_for(_sync(config, items, write=write, as_of=as_of), timeout=120))
    return len(items), saved, unchanged


def _sync_committed(db, config, report_id, changes, review_keys):
    try:
        if not _WRITE_LOCK.acquire(timeout=_TIMEOUT):
            raise MagpieError("memory_sync_busy")
        try:
            end = datetime.now()
            start = end - timedelta(days=30)
            if report_id:
                row = db.get_analysis_history_by_id(report_id)
                items = list(_reports([row])) if row and row.created_at and start <= row.created_at <= end else []
            elif changes and config.magpie_memory_portfolio is True:
                items = list(_portfolio_items(db, start, end, changes=changes))
            elif review_keys:
                items = list(_reviews(db, start, end, review_keys=review_keys))
            else:
                return
            if items:
                pending = _sync(config, items, write=True, as_of=end.astimezone())
                asyncio.run(asyncio.wait_for(pending, timeout=_TIMEOUT))
        finally:
            _WRITE_LOCK.release()
    except Exception as exc:
        # Do not leak exception bodies, identifiers or SQL parameters. A failed
        # mirror must never turn a committed local operation into a retry.
        logger.warning("Magpie memory sync incomplete (%s)", _reason(exc))


def sync_after_commit(db, config, *, report_id=None, changes=None, review_keys=None):
    """Only called after the durable write has committed and released its lock."""
    if not _enabled(config) or (changes and config.magpie_memory_portfolio is not True):
        return
    args = (db, config, report_id, changes, review_keys)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _sync_committed(*args)
    else:
        loop.run_in_executor(None, _sync_committed, *args)


async def _lookup(config, subject) -> list[MemoryMatch]:
    async with memory_client(config, timeout=_TIMEOUT) as client:
        return await client.search([MEMORY_TAG, topic_tag(subject)])


def _matches(item: MemoryItem, row: MemoryMatch, cutoff: datetime, days: int) -> bool:
    if row.tags != set(item.arguments("")["tags"]):
        return False
    try:
        updated = datetime.fromisoformat(row.updated.replace("Z", "+00:00"))
    except ValueError:
        return False
    if updated > cutoff or updated < cutoff - timedelta(days=days):
        return False
    if item.text == row.text:
        return True
    # The stored position may still be current on a later day. Verify its
    # complete numerical state against a fresh, read-only FIFO replay.
    if item.category == "position":
        stamp = re.search(r"持仓快照 · (\d{4}-\d\d-\d\d) · ", row.text)
        today = cutoff.astimezone().date()
        if not stamp:
            return False
        try:
            recorded = date.fromisoformat(stamp[1])
        except ValueError:
            return False
        if today - timedelta(days=days) <= recorded <= today:
            return row.text == item.text.replace(today.isoformat(), stamp[1], 1)
    return False


def recall_hints(
    db, config, code, *, candidates, records, as_of, days, exclude_query_id=None, portfolio_context=None,
) -> list[str]:
    """Use Magpie as an index. Only locally corroborated typed facts enter the prompt."""
    if not _enabled(config) or not _READ_SLOTS.acquire(blocking=False):
        return []
    try:
        cutoff = memory_cutoff(as_of)
        end = cutoff.astimezone().replace(tzinfo=None)
        days = min(days, 30)
        start = end - timedelta(days=days)
        subject = stock_subject(code)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise MagpieError("worker_required")
        remote = asyncio.run(asyncio.wait_for(_lookup(config, subject), timeout=_TIMEOUT))
        if not remote:
            return []
        items = [item for item in _reports(records) if item.subject == subject]
        items.extend(item for item in _reviews(
            db, start, end, codes=candidates, exclude_query_id=exclude_query_id,
        ) if item.subject == subject)
        if config.magpie_memory_portfolio is True and not subject.startswith("index:"):
            account_id = None
            if portfolio_context is not None:
                account_id = portfolio_context.get("account_id") if isinstance(portfolio_context, dict) else None
                if type(account_id) is not int or account_id <= 0:
                    account_id = 0
            if account_id != 0:
                personal = list(_portfolio_items(db, start, end, account_id=account_id, subject=subject))
                # With several portfolios require selection by the existing
                # position analysis endpoint. Never choose the first arbitrarily.
                if len({item.account_id for item in personal}) == 1:
                    items.extend(personal)
        hints = {}
        for item in items:
            if item.hint and item.category not in hints and any(_matches(item, row, cutoff, days) for row in remote):
                hints[item.category] = item.hint
        return list(hints.values())
    except Exception as exc:
        logger.warning("Magpie memory lookup skipped (%s)", _reason(exc))
        return []
    finally:
        _READ_SLOTS.release()


def main() -> int:
    """Explicit comparison or one-off repair of the configured project."""
    import argparse

    parser = argparse.ArgumentParser(description="Check Daily Stock sources against Magpie Memory (30 days).")
    parser.add_argument("--sync", action="store_true", help="Send missing and changed records to the configured project.")
    args = parser.parse_args()
    try:
        config = get_config()
        if not _enabled(config):
            raise MagpieError("invalid_memory_project")
        with read_only_database(config.database_path) as reader:
            total, saved, unchanged = sync_recent(reader, config, write=args.sync)
    except Exception as exc:
        print(f"Magpie Memory check incomplete ({_reason(exc)})")
        return 1
    print(f"Magpie Memory sources={total} saved={saved} unchanged={unchanged} pending={total - saved - unchanged}")
    return int(total != saved + unchanged)


if __name__ == "__main__":
    raise SystemExit(main())
