"""Explicit, one-way private export of an existing Daily Stock report."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from src.agent.magpie_mcp import MagpieError, local_mcp_client
from src.analysis_memory_prompt import structured_advice
from src.config import get_config
from src.report_language import normalize_report_language
from src.schemas.decision_action import localize_action_label
from src.services.magpie_memory import report_methods, report_object, stock_subject
from src.services.news_citations import news_timestamp
from src.services.research_artifact_service import build_research_artifact
from src.storage import AnalysisHistory, read_only_database

_TIMEOUT = 8.0
_MAX_BYTES = 64 * 1024
# The official local creator returns the newest page at /a/<id>/.
# Never follow or print the address in an untrusted tool response.
_PRIVATE_RECEIPT = re.compile(
    r'Published "[^\r\n]+": https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::(?P<port>[0-9]{1,5}))?'
    r'/a/(?P<id>[a-zA-Z0-9_-]+)/\nid: (?P=id), version 1\.\n'
    r'It is private to this computer: give the user the address\.'
)


def _market_snapshot(context: dict) -> list[dict]:
    """Use only the configured benchmark and observed breadth for each region."""
    from src.core.market_profile import get_profile
    from src.market_analyzer import MarketAnalyzer
    from src.utils.market_review_region import MARKET_REVIEW_REGION_ORDER

    payload = context.get("market_review_payload")
    if not isinstance(payload, dict) or payload.get("kind") != "market_review":
        return []
    markets = payload.get("markets")
    if not isinstance(markets, dict):
        region = payload.get("region") or context.get("market_review_region")
        markets = {region: payload} if region in MARKET_REVIEW_REGION_ORDER else {}
    results = []
    for region in MARKET_REVIEW_REGION_ORDER:
        item = markets.get(region)
        if not isinstance(item, dict) or item.get("region", region) != region:
            continue
        code = get_profile(region).mood_index_code
        benchmark = MarketAnalyzer._index_code_key(code)
        indices = item.get("indices")
        values = {}
        for index in indices[:24] if isinstance(indices, list) else ():
            if not isinstance(index, dict) or MarketAnalyzer._index_code_key(index.get("code")) != benchmark:
                continue
            current, change = index.get("current"), index.get("change_pct")
            if type(current) in (float, int) and 0 < current < 1e9:
                values["price"] = current
                if type(change) in (float, int) and -100 <= change <= 1000:
                    values["change"] = change
                break
        breadth = item.get("breadth")
        if isinstance(breadth, dict):
            counts = [breadth.get(k) for k in ("up_count", "flat_count", "down_count")]
            if all(type(c) is int and 0 <= c < 1_000_000 for c in counts) and sum(counts):
                values["breadth"] = counts
        if values:
            results.append({"region": region, "code": code, **values})
    return results


def build_snapshot(row: AnalysisHistory) -> dict:
    """Project only server-owned typed fields. No user text, raw HTML, URLs or account fields."""
    if not row or type(row.id) is not int or row.id <= 0 or not row.created_at:
        raise ValueError("Missing source report")
    at = row.created_at.astimezone()
    snapshot = {
        "schema": 1, "report_id": row.id, "created_at": at.isoformat(timespec="seconds"),
        "markets": [], "evidence": [], "methods": [],
    }
    if row.report_type == "market_review":
        snapshot["markets"] = _market_snapshot(report_object(row.context_snapshot))
        if not snapshot["markets"]:
            raise ValueError("No structured market metrics")
    else:
        raw = report_object(row.raw_result)
        score = row.sentiment_score
        artifact = build_research_artifact({
            "meta": {"id": row.id, "stock_code": row.code, "created_at": snapshot["created_at"]},
            "summary": {
                "action": structured_advice(row),
                "sentiment_score": score if type(score) is int and 0 <= score <= 100 else None,
            },
            "details": {"news_citations": raw.get("news_citations")},
        })
        snapshot.update(
            subject=stock_subject(artifact["subject"]["stock_code"]),
            action=artifact["thesis"].get("action"), score=artifact["thesis"].get("score"),
        )
        for key in ("ideal_buy", "stop_loss", "take_profit"):
            value = getattr(row, key)
            if type(value) in (float, int) and 0 < value < 1e9:
                snapshot[key] = value
        for source in artifact["evidence"]:
            meta = source["metadata"]
            if source["source_type"] != "news" or news_timestamp(meta["retrieved_at"]) > at:
                continue
            snapshot["evidence"].append({
                "id": source["id"], "host": source["source"], "verified": meta["page_verified"],
                "published": meta.get("published_at"), "retrieved": meta["retrieved_at"],
            })
        for method in report_methods(raw):
            if method["source"] == "local":
                method["name"] = "local"
            snapshot["methods"].append(method)
    # Content-address only the public projection. Omitted private text cannot affect this fingerprint.
    body = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), allow_nan=False)
    snapshot["revision"] = hashlib.sha256(body.encode()).hexdigest()[:16]
    return snapshot


def render_snapshot(snapshot: dict, language: str) -> str:
    """Always render the bundled template, independent of custom report templates."""
    templates = Path(__file__).resolve().parents[2] / "templates"
    env = Environment(
        loader=FileSystemLoader(templates), autoescape=True, undefined=StrictUndefined,
        trim_blocks=True, lstrip_blocks=True,
    )
    report_offset = datetime.fromisoformat(snapshot["created_at"]).tzinfo

    def display_time(value: str) -> str:
        # A date alone has no instant to convert. Keep the original ISO value in <time>.
        if len(value) == 10:
            return value
        instant = news_timestamp(value).astimezone(report_offset)
        precision = "%H:%M:%S" if value[16:17] == ":" else "%H:%M"
        return instant.strftime(f"%Y-%m-%d {precision} %Z")

    env.filters["display_time"] = display_time
    lang = normalize_report_language(language)
    html = env.get_template("magpie_snapshot.html.j2").render(
        s=snapshot, lang=lang, action=localize_action_label(snapshot.get("action"), lang),
    )
    if len(html.encode()) > _MAX_BYTES:
        raise ValueError("Snapshot too large")
    return html


def _check_private_creator(tool: dict) -> None:
    """Check the two supplied arguments locally before disclosing any HTML."""
    hints = tool.get("annotations")
    if (not isinstance(hints, dict) or hints.get("destructiveHint") is not False
            or hints.get("openWorldHint") is not False or hints.get("readOnlyHint", False) is not False):
        raise MagpieError("unsupported_artifacts_server")
    schema = tool.get("inputSchema")
    if (not isinstance(schema, dict) or schema.get("type") != "object" or schema.get("required", []) != []
            or schema.keys() - {"type", "properties", "required", "additionalProperties", "$schema", "title", "description"}
            or type(schema.get("additionalProperties", True)) is not bool):
        raise MagpieError("unsupported_artifact_schema")
    props = schema.get("properties")
    if not isinstance(props, dict) or any(not isinstance(spec, dict) or "default" in spec for spec in props.values()):
        raise MagpieError("unsupported_artifact_schema")
    for name, kind in (("html", "string"), ("capabilities", "object")):
        spec = props.get(name, {})
        if spec.get("type") != kind or spec.keys() - {"type", "title", "description"}:
            raise MagpieError("unsupported_artifact_schema")


async def _publish(html: str) -> None:
    """Only create a new private local page. Never update, open, share or retry."""
    async with local_mcp_client("artifacts") as send:
        listing = await send("tools/list", {}, 2)
        tools = listing.get("tools")
        if not isinstance(tools, list) or listing.get("nextCursor"):
            raise MagpieError("unsupported_artifacts_server")
        matches = [t for t in tools if isinstance(t, dict) and t.get("name") == "publish_artifact"]
        if len(matches) != 1:
            raise MagpieError("unsupported_artifacts_server")
        _check_private_creator(matches[0])
        result = await send("tools/call", {
            "name": "publish_artifact", "arguments": {"html": html, "capabilities": {}},
        }, 3)
        content = result.get("content")
        if (result.get("isError", False) is not False or result.get("structuredContent") is not None
                or not isinstance(content, list) or len(content) != 1
                or not isinstance(content[0], dict) or content[0].get("type") != "text"):
            raise MagpieError("unconfirmed_publication")
        receipt = content[0].get("text")
        match = _PRIVATE_RECEIPT.fullmatch(receipt.strip()) if isinstance(receipt, str) else None
        if not match or (match["port"] and not 0 < int(match["port"]) <= 65535):
            raise MagpieError("unconfirmed_privacy")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check a redacted snapshot of a saved Daily Stock report.")
    parser.add_argument("report_id", type=int)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--output", type=Path, help="Write a new local HTML file without overwriting.")
    target.add_argument("--magpie", action="store_true", help="Create one private page in local Magpie Artifacts.")
    args = parser.parse_args()
    try:
        config = get_config()
        with read_only_database(config.database_path) as reader, reader.get_session() as session:
            snapshot = build_snapshot(session.get(AnalysisHistory, args.report_id))
        html = render_snapshot(snapshot, config.report_language)
    except Exception:
        print("Could not read a supported report or render the snapshot.")
        return 1
    print(f"Daily Stock report={args.report_id} revision={snapshot['revision']} evidence={len(snapshot['evidence'])}")
    if args.output:
        try:
            with open(args.output, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out:
                out.write(html)
        except OSError:
            print("Could not create a new snapshot file.")
            return 1
    elif args.magpie:
        try:
            asyncio.run(asyncio.wait_for(_publish(html), timeout=_TIMEOUT))
        except Exception:
            print("Private publication unconfirmed. Check local Magpie Artifacts before retrying.")
            return 1
        print("Created a private local Magpie Artifact.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
