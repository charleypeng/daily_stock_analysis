"""Small, server-owned news references shared by search, storage and reports."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


# A relevance hint (including arbitrary subdomains) is not permission to fetch.
NEWS_DOMAINS = ("cninfo.com.cn", "sse.com.cn", "szse.cn", "hkexnews.hk", "sec.gov", "nasdaq.com", "nyse.com")
PUBLICATION_FIELDS = ("published_at", "publishedAt", "published_date", "publishedDate", "date")
_PUBLIC_HOSTS = frozenset(
    prefix + domain
    for domain in NEWS_DOMAINS
    for prefix in ("", "www.")
) | {"static.cninfo.com.cn", "www1.hkexnews.hk"}
_TRACKING = re.compile(r"(?:utm_[a-z]+|gclid|fbclid)=[A-Za-z0-9._~-]*", re.I)
_DIRECTIVE = re.compile(
    r"ignore (?:all |the )?(?:previous|prior|above)|system prompt|(?:call|invoke|run|use) (?:the |a )?tool"
    r"|web_(?:search|fetch)|(?:忽略|无视).{0,12}(?:指令|提示|规则)|(?:调用|执行).{0,8}(?:工具|命令)"
    r"|https?://|javascript:|data:|[<>\[\]{}\\\x60\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ud800-\udfff]",
    re.I,
)
_ISO_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-]\d\d:[0-5]\d))?"
)
_SOURCE_LABELS = {
    "zh": ("本次分析的新闻来源", "发布", "获取", "已核对网页", "仅搜索结果"),
    "en": ("News sources for this analysis", "Published", "Retrieved", "Page checked", "Search result only"),
    "ko": ("이번 분석의 뉴스 출처", "게시", "수집", "웹페이지 확인", "검색 결과만"),
}


def public_news_url(value: Any) -> Optional[str]:
    """Only direct HTTPS document paths. Drop anchors and inert tracking keys."""
    if not isinstance(value, str) or len(value) > 2048 or not value.isascii() or not value.isprintable():
        return None
    if any(c in value for c in ' \\<>"'):
        return None
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
    except ValueError:
        return None
    if parsed.scheme != "https" or host not in _PUBLIC_HOSTS or parsed.netloc.lower() not in (host, f"{host}:443"):
        return None
    if not re.fullmatch(r"(?:/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)+/?", parsed.path):
        return None
    if any(part.lower() in {"redirect", "jump", "out", "go", "url", "login"} for part in parsed.path.split("/")):
        return None
    if parsed.query and not all(_TRACKING.fullmatch(pair) for pair in parsed.query.split("&")):
        return None
    return f"https://{host}{parsed.path}"


def news_timestamp(value: str) -> datetime:
    """Accept ISO calendar dates or aware timestamps, never guess a local offset."""
    if not isinstance(value, str) or not _ISO_TIME.fullmatch(value):
        raise ValueError("Invalid news timestamp")
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if len(value) == 10:
        return timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def mentions_subject(text: str, canonical_id: str) -> bool:
    """Match a complete exchange-qualified identity or an unambiguous symbol."""
    cn = re.fullmatch(r"(sh|sz|bj)(\d{6})", canonical_id)
    if cn:
        from src.services.stock_code_utils import resolve_daily_stock_identity
        from src.services.stock_list_parser import parse_analysis_target

        exchange, code = cn.groups()
        # An explicit non-default exchange cannot be inferred from a bare code.
        symbol = rf"{exchange}{code}|{code}\.{exchange}"
        identity = resolve_daily_stock_identity(code)
        if identity and identity.market == "cn" and parse_analysis_target(code).canonical_id == canonical_id:
            symbol += rf"|{code}"
    elif re.fullmatch(r"hk\d{5}", canonical_id):
        symbol = rf"{canonical_id}|{canonical_id[2:]}\.HK"
    elif re.fullmatch(r"[A-Z]{1,6}(?:\.[A-Z])?", canonical_id):
        # A standalone article or pronoun is not evidence for a one-letter ticker.
        prefix = r"(?:\$|(?:NYSE|NASDAQ|AMEX):\s*)"
        if len(canonical_id) > 1:
            prefix += "?"
        symbol = prefix + re.escape(canonical_id)
        return bool(re.search(rf"(?<![A-Za-z0-9_.:$]){symbol}(?![A-Za-z0-9_]|\.[A-Za-z])", text))
    else:
        symbol = re.escape(canonical_id)
    return bool(re.search(rf"(?<![A-Za-z0-9_.:])(?:{symbol})(?![A-Za-z0-9_]|\.[A-Za-z])", text, re.I))


def citation_id(canonical_id: str, url: str) -> str:
    digest = hashlib.sha256(f"{canonical_id}\n{url}".encode("utf-8")).hexdigest()
    return "news:" + digest[:24]


class NewsCitation(BaseModel):
    """Bounded evidence, without page text, arbitrary metadata or quote fields."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    evidence_id: str
    canonical_id: str = Field(pattern=r"^[A-Za-z0-9.^_-]{1,40}$")
    title: str = Field(min_length=1, max_length=240)
    url: str
    source: str
    published_at: Optional[str] = None
    retrieved_at: str
    page_verified: bool

    @model_validator(mode="after")
    def validate_reference(self) -> "NewsCitation":
        if public_news_url(self.url) != self.url or urlsplit(self.url).hostname != self.source:
            raise ValueError("Invalid citation URL or source")
        if _DIRECTIVE.search(self.title) or not mentions_subject(self.title, self.canonical_id):
            raise ValueError("Invalid citation title")
        if self.evidence_id != citation_id(self.canonical_id, self.url):
            raise ValueError("Invalid citation ID")
        try:
            retrieved = news_timestamp(self.retrieved_at)
            if len(self.retrieved_at) == 10 or (
                self.published_at is not None and news_timestamp(self.published_at) > retrieved
            ):
                raise ValueError("Invalid citation times")
        except OverflowError as exc:
            raise ValueError("Invalid citation time offset") from exc
        return self


def stored_news_citations(
    raw_result: Any, stock_code: Optional[str] = None, *, as_of: datetime | str | None = None,
) -> list[NewsCitation]:
    """Use only evidence already retrieved when this report was saved."""
    rows = raw_result.get("news_citations") if isinstance(raw_result, dict) else None
    if not isinstance(rows, list) or not rows:
        return []
    from src.services.stock_list_parser import ParseStatus, parse_analysis_target

    code = stock_code or raw_result.get("code")
    if not isinstance(code, str) or not code:
        return []
    target = parse_analysis_target(code)
    if target.asset_type != ParseStatus.STOCK:
        return []
    cutoff = None
    if as_of is not None:
        try:
            # Naive AnalysisHistory timestamps use server local time. News
            # timestamps always carry their own offset.
            when = datetime.fromisoformat(as_of.replace("Z", "+00:00")) if isinstance(as_of, str) else as_of
            if not isinstance(when, datetime):
                return []
            cutoff = when.astimezone(timezone.utc)
        except (ValueError, OverflowError, OSError):
            return []
    unique = {}
    for row in rows[:5]:
        try:
            citation = NewsCitation.model_validate(row)
        except ValidationError:
            continue
        if cutoff is not None and news_timestamp(citation.retrieved_at) > cutoff:
            continue
        if citation.canonical_id == target.canonical_id:
            unique.setdefault(citation.evidence_id, citation)
    return list(unique.values())


def citation_markdown(result: Any, language: str) -> list[str]:
    """Render analysis sources separately from related news retrieved later."""
    sources = getattr(result, "news_citations", None)
    if not isinstance(sources, list) or not sources:
        return []
    heading, published, retrieved, page, search = _SOURCE_LABELS.get(language, _SOURCE_LABELS["zh"])
    lines = [f"#### {heading}", ""]
    for item in sources:
        if not isinstance(item, NewsCitation):
            continue
        title = re.sub(r"([*_~|])", r"\\\1", item.title)
        stamp = item.published_at or item.retrieved_at
        if len(stamp) > 10:
            stamp = news_timestamp(stamp).strftime("%Y-%m-%d %H:%M UTC")
        kind = published if item.published_at else retrieved
        lines.append(f"- [{title}]({item.url}) · {item.source} · {kind} {stamp} · {page if item.page_verified else search}")
    return [*lines, ""] if len(lines) > 2 else []
