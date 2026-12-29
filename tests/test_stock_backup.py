"""Recovery drills on temporary ledgers. No user configuration or live database."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts import stock_backup as backup


@pytest.fixture
def ledger(tmp_path):
    path = tmp_path / "source # 1.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            PRAGMA user_version=7;
            CREATE TABLE portfolio_accounts(id INTEGER PRIMARY KEY, label TEXT);
            CREATE TABLE portfolio_trades(account_id INTEGER REFERENCES portfolio_accounts(id), quantity REAL);
            CREATE TABLE portfolio_ledger_revision(revision INTEGER);
            INSERT INTO portfolio_ledger_revision VALUES (0);
            CREATE TRIGGER ledger_insert AFTER INSERT ON portfolio_trades
            BEGIN UPDATE portfolio_ledger_revision SET revision=revision+1; END;
            INSERT INTO portfolio_accounts VALUES(1,'synthetic');
            INSERT INTO portfolio_trades VALUES(1,5.25);
        """)
        yield path, db


def test_round_trip_wal_including_committed_frames_only_and_ledger_triggers(ledger, tmp_path):
    path, live = ledger
    (tmp_path / ".env").write_text("privateConfig")
    (tmp_path / ".session_secret").write_text("privateSession")
    snap = tmp_path / "snapshot"
    live.execute("INSERT INTO portfolio_trades VALUES(1, 9)")
    assert live.in_transaction
    receipt = backup.create(path, snap)
    live.commit()
    assert {p.name for p in snap.iterdir()} == {backup.DATABASE, backup.MANIFEST}
    assert "private" not in (snap / backup.MANIFEST).read_text()
    assert receipt["counts"] == {"portfolio_accounts": 1, "portfolio_trades": 1}
    assert backup.verify(snap, manifest_sha256=receipt["manifest_sha256"], max_age_hours=24) == receipt
    target = tmp_path / "restored"
    assert backup.verify(snap, restore_to=target) == receipt
    assert [p.name for p in target.iterdir()] == [backup.DATABASE]
    if os.name == "posix":
        for file in (snap, target, snap / backup.DATABASE, snap / backup.MANIFEST, target / backup.DATABASE):
            assert stat.S_IMODE(file.stat().st_mode) & 0o077 == 0
    with closing(sqlite3.connect(target / backup.DATABASE)) as restored:
        assert restored.execute("PRAGMA user_version").fetchone() == (7,)
        assert restored.execute("SELECT quantity FROM portfolio_trades").fetchall() == [(5.25,)]
        restored.execute("INSERT INTO portfolio_trades VALUES(1,1)")
        assert restored.execute("SELECT revision FROM portfolio_ledger_revision").fetchone() == (2,)
    assert live.execute("SELECT count(*) FROM portfolio_trades").fetchone() == (2,)
    assert live.execute("PRAGMA journal_mode").fetchone() == ("wal",)


@pytest.mark.parametrize(
    "damage",
    ["truncated", "corrupt", "no-manifest", "foreign-path", "count", "extra-sidecar", "link", "bad-json", "empty"],
)
def test_refuses_incomplete_snapshots_and_keeps_output_absent(ledger, tmp_path, damage):
    snap, dest = tmp_path / "snap", tmp_path / "dest"
    backup.create(ledger[0], snap)
    db = snap / backup.DATABASE
    meta = snap / backup.MANIFEST
    if damage == "truncated":
        db.write_bytes(db.read_bytes()[:-1])
    if damage == "corrupt":
        blob = bytearray(db.read_bytes())
        blob[-25] ^= 0x10
        db.write_bytes(blob)
    if damage == "no-manifest":
        meta.unlink()
    if damage == "bad-json":
        meta.write_text("{")
    if damage in ("foreign-path", "count"):
        manifest = json.loads(meta.read_text())
        if damage == "count":
            manifest["counts"]["portfolio_trades"] = 0
        else:
            manifest["database"] = "../source.db"
        meta.write_text(json.dumps(manifest))
    if damage == "extra-sidecar":
        (snap / (backup.DATABASE + "-wal")).touch()
    if damage == "link":
        db.unlink()
        db.symlink_to(ledger[0])
    if damage == "empty":
        db.write_bytes(b"")
    with pytest.raises(backup.RecoveryError):
        backup.verify(snap, restore_to=dest)
    assert not dest.exists()


def test_refuses_overwrite_untrusted_or_stale_restore(ledger, tmp_path, monkeypatch):
    source = ledger[0]
    snap = tmp_path / "snap"
    backup.create(source, snap)
    old = (snap / backup.DATABASE).read_bytes()
    with pytest.raises(FileExistsError):
        backup.create(source, snap)
    with pytest.raises(FileExistsError):
        backup.verify(snap, restore_to=tmp_path)
    with pytest.raises(backup.RecoveryError, match="outside"):
        backup.verify(snap, restore_to=snap / "nested")
    with pytest.raises(backup.RecoveryError, match="fingerprint"):
        backup.verify(snap, manifest_sha256="0" * 64)
    monkeypatch.setattr(backup, "_now", lambda: datetime.now(timezone.utc) + timedelta(days=3))
    with pytest.raises(backup.RecoveryError, match="objective"):
        backup.verify(snap, max_age_hours=24)
    assert (snap / backup.DATABASE).read_bytes() == old


def test_no_implicit_creation_and_foreign_key_violations(ledger, tmp_path):
    target = tmp_path / "snapshot"
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        backup.create(missing, target)
    assert not missing.exists() and not target.exists()
    path, live = ledger
    live.execute("PRAGMA foreign_keys=OFF")
    live.execute("INSERT INTO portfolio_trades VALUES(99, 1)")
    live.commit()
    with pytest.raises(backup.RecoveryError, match="Foreign key"):
        backup.create(path, target)
    assert not target.exists()


def test_unclean_publication_leaves_no_usable_snapshot(ledger, tmp_path, monkeypatch):
    def disk_full(*args):
        raise OSError("simulated full disk")

    monkeypatch.setattr(backup.os, "fsync", disk_full)
    with pytest.raises(OSError):
        backup.create(ledger[0], tmp_path / "snap")
    assert not (tmp_path / "snap").exists()


def test_deadline_never_marks_locked_backup_complete(ledger, tmp_path):
    with pytest.raises(backup.RecoveryError, match="deadline"):
        backup.create(ledger[0], tmp_path / "snap", timeout=1e-12)
    assert not (tmp_path / "snap").exists()


def test_cli_round_trip_is_standalone(ledger, tmp_path):
    def run(*args, success=True):
        result = subprocess.run(
            [sys.executable, "-I", str(Path(backup.__file__).resolve()), *args],
            cwd=tmp_path,
            text=True,
            capture_output=True,
            timeout=10,
        )
        assert result.returncode == (0 if success else 1), result.stderr
        return json.loads(result.stdout) if success else result.stderr

    snap, sandbox = tmp_path / "snapshot", tmp_path / "check"
    receipt = run("create", "--db", ledger[0], "--output", snap)
    checked = run("verify", "--snapshot", snap, "--manifest-sha256", receipt["manifest_sha256"])
    assert checked["action"] == "verify"
    assert run("restore", "--snapshot", snap, "--output", sandbox)["counts"] == receipt["counts"]
    assert "already exists" in run("restore", "--snapshot", snap, "--output", sandbox, success=False)
