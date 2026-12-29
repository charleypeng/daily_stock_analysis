"""Offline privacy, provenance and failure checks for the optional private export."""

from datetime import datetime, timezone
import json
import os
import stat
import sys
import textwrap
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from src.services import magpie_artifact as exporter
from src.services.news_citations import citation_id
from src.storage import AnalysisHistory, read_only_database

_PRIVATE = "excluded-secret-value"
_TIME = datetime(2025, 5, 29, 15, 32, tzinfo=timezone.utc)


def _source(path, *, verified=True):
    url = f"https://www.sse.com.cn/news/{path}"
    return {
        "canonical_id": "sh600519", "title": f"600519 public release {_PRIVATE}",
        "source": "www.sse.com.cn", "url": url, "evidence_id": citation_id("sh600519", url),
        "published_at": "2025-05-29", "retrieved_at": "2025-05-29T09:31:00+08:00",
        "page_verified": verified,
    }


def _report():
    method = {
        "name": "momentum_quality", "version": "1.0.0", "markets": ["cn", "hk", "us"],
        "source": "builtin", "sha256": "ab" * 32, "path": _PRIVATE,
    }
    raw = {
        "action": "watch", "results": [_PRIVATE], "position": {"cost": 314159.25},
        "skill_versions": [
            method, dict(method, name="internal_method", source="local"),
            dict(method, name="<script>"), dict(method, sha256=_PRIVATE),
        ],
        "news_citations": [
            _source(_PRIVATE), _source("b", verified=False), _source(_PRIVATE),
            dict(_source("c"), retrieved_at="2030-01-01T00:00:00Z"),
            dict(_source("d"), canonical_id="sh600000"),
        ],
    }
    return AnalysisHistory(
        id=42, code="600519", name=_PRIVATE, report_type="detailed", query_id=_PRIVATE,
        created_at=_TIME, sentiment_score=68, ideal_buy=124.5, stop_loss=119.2, take_profit=137.8,
        news_content='<img src="https://example.org/pixel">', analysis_summary="<script>alert(1)</script>",
        raw_result=json.dumps(raw), operation_advice=_PRIVATE,
        context_snapshot=json.dumps({"holding": _PRIVATE, "account": _PRIVATE, "cost": 314159.25}),
    )


@pytest.mark.parametrize("lang,signal", [("zh", "当时信号"), ("en", "Original signal"), ("ko", "당시 신호")])
def test_snapshot_is_reproducible_scriptless_and_has_no_private_content(lang, signal):
    row = _report()
    snapshot = exporter.build_snapshot(row)
    html = exporter.render_snapshot(snapshot, lang)
    assert signal in html and "#42" in html and snapshot["created_at"] in html
    assert snapshot["score"] == 68 and len(snapshot["evidence"]) == 2
    assert snapshot["evidence"][0]["id"] == _source(_PRIVATE)["evidence_id"]
    assert snapshot["evidence"][0]["id"] in html and snapshot["evidence"][1]["verified"] is False
    assert len(snapshot["methods"]) == 2 and "momentum_quality" in html and "1.0.0" in html
    assert "default-src 'none'" in html and "form-action 'none'" in html and "<details" in html
    for banned in (_PRIVATE, "internal_method", "314159", "http://", "https://", "src=", "href=", "url(",
                   "<script", "<img", "<iframe", "<form", "javascript:", "alert(1)"):
        assert banned not in html and banned not in str(snapshot)
    row.analysis_summary = "changed private notes"
    row.context_snapshot = "{}"
    assert exporter.build_snapshot(row) == snapshot and exporter.render_snapshot(snapshot, lang) == html
    row.sentiment_score = 33
    assert exporter.build_snapshot(row)["revision"] != snapshot["revision"]
    row.sentiment_score = 68
    row.id = 43
    assert exporter.build_snapshot(row)["revision"] != snapshot["revision"]


def test_method_projection_uses_only_the_recorded_provenance_fields():
    from api.v1.schemas.history import ReportDetails
    from src.services.report_builder_service import build_analysis_report_payload

    row = _report()
    raw = json.loads(row.raw_result)
    raw["skill_versions"].extend([None, {"source": "current"}, dict(raw["skill_versions"][0], markets=[{}])])
    details = ReportDetails(raw_result=raw)
    methods = [item.model_dump() for item in details.skill_versions]
    assert [item["name"] for item in methods] == ["momentum_quality", "internal_method"]
    assert set(methods[0]) == {"name", "source", "markets", "version", "sha256"}
    assert _PRIVATE not in str(methods)
    report = build_analysis_report_payload({"details": {"raw_result": raw}}, row.query_id, row.code)
    assert report["details"]["skill_versions"] == methods
    assert ReportDetails(raw_result={"skill_versions": "old"}).skill_versions is None


def test_same_publication_with_later_retrieval_is_excluded_everywhere():
    from src.services.magpie_memory import report_item
    from src.services.news_citations import stored_news_citations
    from src.services.report_builder_service import build_analysis_report_payload
    from src.services.research_artifact_service import build_research_artifact

    row = _report()
    row.created_at = _TIME.replace(microsecond=123456)
    valid = dict(_source("on-time"), retrieved_at="2025-05-29T23:32:00.123456+08:00")
    future = dict(_source("revised"), retrieved_at="2025-05-29T15:32:00.123457Z")
    raw = {"code": row.code, "news_citations": [future, valid]}
    row.raw_result = json.dumps(raw)
    assert not stored_news_citations(raw, as_of="invalid")
    local_time = row.created_at.astimezone().replace(tzinfo=None)
    assert [c.url for c in stored_news_citations(raw, as_of=local_time)] == [valid["url"]]
    report = build_analysis_report_payload(
        {"meta": {"created_at": row.created_at.isoformat()}, "details": {"raw_result": raw}},
        row.query_id, row.code,
    )
    assert report["details"]["news_citations"] == [valid]
    report["details"]["news_citations"] = [future, valid]
    evidence = build_research_artifact(report)["evidence"]
    assert [e["id"] for e in evidence if e["source_type"] == "news"] == [valid["evidence_id"]]
    assert [e["id"] for e in exporter.build_snapshot(row)["evidence"]] == [valid["evidence_id"]]
    text = report_item(row).text
    assert valid["url"] in text and future["url"] not in text


def test_snapshot_displays_one_report_offset_and_preserves_original_evidence_times():
    snapshot = exporter.build_snapshot(_report())
    snapshot["created_at"] = "2025-05-30T09:00:00+08:00"
    snapshot["evidence"][0].update(published="2025-05-29", retrieved="2025-05-29T16:31:02.123456Z")
    snapshot["evidence"][1].update(published=None, retrieved="2025-05-29T23:28-01:00")
    html = exporter.render_snapshot(snapshot, "zh")
    assert "2025-05-30 09:00:00 UTC+08:00" in html
    assert '<time datetime="2025-05-29">2025-05-29</time>' in html
    assert 'datetime="2025-05-29T16:31:02.123456Z">2025-05-30 00:31:02 UTC+08:00' in html
    assert 'datetime="2025-05-29T23:28-01:00">2025-05-30 08:28 UTC+08:00' in html
    assert "发布 —" in html and "内置策略" in html and "本地策略" in html


def test_legacy_missing_values_are_never_invented_or_repaired_using_live_data():
    row = _report()
    row.raw_result = "not structured"
    row.sentiment_score = 101
    row.stop_loss = float("inf")
    row.ideal_buy = True
    snapshot = exporter.build_snapshot(row)
    assert not snapshot["methods"] and not snapshot["evidence"]
    assert snapshot["score"] is None and snapshot["action"] is None
    assert "stop_loss" not in snapshot and "ideal_buy" not in snapshot
    html = exporter.render_snapshot(snapshot, "en")
    assert "No verifiable news" in html
    assert "Stop loss" not in html and "Entry" not in html and "Take profit" in html
    row.sentiment_score = 0
    assert exporter.build_snapshot(row)["score"] == 0
    row.created_at = None
    with pytest.raises(ValueError):
        exporter.build_snapshot(row)


def test_market_review_exports_observed_benchmarks_only():
    payload = {
        "kind": "market_review", "region": "both", "markdown_report": _PRIVATE,
        "markets": {
            "cn": {"indices": [{"code": "sh000001", "name": _PRIVATE, "current": 3210.78, "change_pct": -0.15}],
                   "breadth": {"up_count": 1122, "flat_count": 10, "down_count": 3444}},
            "us": {"indices": [{"code": "^GSPC", "current": 5432.1}, {"code": _PRIVATE, "current": 7777}]},
            "hk": {"region": "unrelated", "indices": [{"code": "HSI", "current": 7777}]},
        },
    }
    row = _report()
    row.report_type = "market_review"
    row.context_snapshot = json.dumps({"market_review_payload": payload})
    snapshot = exporter.build_snapshot(row)
    assert len(snapshot["markets"]) == 2
    assert "score" not in snapshot and not snapshot["evidence"]
    html = exporter.render_snapshot(snapshot, "zh")
    assert "大盘复盘" in html and "-0.15%" in html and "5432.1" in html and "1122" in html
    assert "7777" not in html and _PRIVATE not in html and "600519" not in html
    row.context_snapshot = "{}"
    with pytest.raises(ValueError):
        exporter.build_snapshot(row)


@pytest.fixture
def run(tmp_path, monkeypatch):
    db = tmp_path / "ledger #1.sqlite"
    engine = create_engine("sqlite:///" + str(db))
    AnalysisHistory.__table__.create(engine)
    with Session(engine) as session:
        row = _report()
        row.created_at = row.created_at.astimezone().replace(tzinfo=None)
        session.add(row)
        session.commit()
    engine.dispose()
    original = db.read_bytes()
    cfg = SimpleNamespace(database_path=str(db), report_language="zh")
    monkeypatch.setattr(exporter, "get_config", lambda: cfg)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("MAGPIE_MCP_API_KEY", _PRIVATE)
    monkeypatch.setenv("LLM_CUSTOM_API_KEY", _PRIVATE)

    def main(*args):
        monkeypatch.setattr(sys, "argv", ["magpie_artifact", *map(str, args)])
        return exporter.main()

    yield main
    assert db.read_bytes() == original


def test_read_only_by_default_new_files_only_no_database_creation(run, tmp_path, capsys, monkeypatch):
    assert run(42) == 0 and run(999) == 1
    out = tmp_path / "snapshot.html"
    assert not out.exists()
    assert run(42, "--output", out) == 0
    if os.name != "nt":
        assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert _PRIVATE not in out.read_text(encoding="utf8")
    out.write_text("existing")
    assert run(42, "--output", out) == 1 and out.read_text() == "existing"
    with read_only_database(exporter.get_config().database_path) as reader, reader.get_session() as session:
        session.delete(session.get(AnalysisHistory, 42))
        with pytest.raises(OperationalError):
            session.commit()
    absent = tmp_path / "absent.db"
    monkeypatch.setattr(exporter.get_config(), "database_path", str(absent))
    assert run(42) == 1 and not absent.exists()
    assert _PRIVATE not in str(capsys.readouterr())


@pytest.mark.skipif(os.name == "nt", reason="POSIX stdio fixture")
@pytest.mark.parametrize("mode", [
    "private", "shared", "lost", "denied", "incompatible", "default_share", "open_world",
    "indirect_share", "capability_default", "missing_annotations",
    "remote", "other_id", "credential_url", "conflicting_receipt",
])
def test_only_explicit_private_create_no_share_no_replay(run, tmp_path, capsys, mode):
    exe = tmp_path / "magpie"
    exe.write_text(f"#!{sys.executable}\nmode = {mode!r}\n" + textwrap.dedent("""
        import json, os, sys
        from pathlib import Path
        assert sys.argv[1:] == ["mcp", "artifacts"]
        assert "MAGPIE_MCP_API_KEY" not in os.environ and "LLM_CUSTOM_API_KEY" not in os.environ
        log = Path(__file__).with_name("calls.jsonl")
        schema = {"type":"object","properties":{"html":{"type":"string"},"capabilities":{"type":"object"}}}
        if mode == "incompatible":
            schema["required"] = ["share"]
        if mode == "default_share":
            schema["properties"]["share"] = {"type": "boolean", "default": True}
        if mode == "indirect_share":
            schema["allOf"] = [{"properties": {"share": {"default": True}}}]
        if mode == "capability_default":
            schema["properties"]["capabilities"]["properties"] = {"network": {"default": True}}
        publish = {"name": "publish_artifact", "inputSchema": schema,
                   "annotations": {"destructiveHint": False, "openWorldHint": mode == "open_world"}}
        if mode == "missing_annotations":
            del publish["annotations"]
        for line in sys.stdin:
            req = json.loads(line)
            method = req["method"]
            if method == "initialize":
                result = {"protocolVersion":"2025-06-18","capabilities":{"tools":{}}}
            elif method == "notifications/initialized":
                continue
            elif method == "tools/list":
                result = {"tools":[{"name":"share_artifact"},publish]}
            else:
                assert method == "tools/call"
                with log.open("a") as out:
                    out.write(line)
                if mode == "lost":
                    break
                address = {
                    "remote": "https://example.org/a/abc123/",
                    "other_id": "http://localhost/a/other/",
                    "credential_url": "http://example.org@localhost/a/abc123/",
                }.get(mode, "http://localhost/a/abc123/")
                receipt = 'Published "Daily Stock": ' + address + '\\nid: abc123, version 1.\\n'
                receipt += "Shared" if mode == "shared" else "It is private to this computer: give the user the address."
                result = {"content":[{"type":"text", "text":receipt}], "isError":mode == "denied"}
                if mode == "conflicting_receipt":
                    result["structuredContent"] = {"shared": True}
            print(json.dumps({"jsonrpc":"2.0", "id":req["id"], "result":result}),flush=True)
    """))
    exe.chmod(0o700)
    log = tmp_path / "calls.jsonl"
    assert run(42) == 0 and not log.exists()
    assert run(42, "--magpie") == int(mode != "private")
    if mode in ("incompatible", "default_share", "open_world", "indirect_share", "capability_default", "missing_annotations"):
        assert not log.exists()
    else:
        call, = log.read_text().splitlines()
        params = json.loads(call)["params"]
        assert params["name"] == "publish_artifact" and params["arguments"]["capabilities"] == {}
        assert set(params["arguments"]) == {"html", "capabilities"} and _PRIVATE not in call
    output = capsys.readouterr().out
    assert _PRIVATE not in output and "localhost" not in output and "abc123" not in output
    assert run(42, "--output", tmp_path / "after.html") == 0
