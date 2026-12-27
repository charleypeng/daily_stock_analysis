#!/usr/bin/env python3
"""Create and verify consistent SQLite snapshots, or restore into a fresh directory.

Uses only Python's standard library. Never sources .env, modifies a running
database, overwrites a restore target or starts the application.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import stat
import sys
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

DATABASE = "stock_analysis.db"
MANIFEST = "manifest.json"
FORMAT = "dsa-sqlite-v1"
CHECKPOINTS = ("stock_daily", "analysis_history", "portfolio_accounts", "portfolio_trades", "portfolio_cash_ledger")
BLOCK = 1024 * 1024


class RecoveryError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc)


def _sync_dir(path: Path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _regular(path: Path):
    if not stat.S_ISREG(path.lstat().st_mode) or not path.stat().st_size:
        raise RecoveryError("Expected a nonempty regular file")


def _open_exclusive(path: Path):
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def _digest(path: Path, output=None):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(BLOCK), b""):
            digest.update(chunk)
            if output:
                output.write(chunk)
    return digest.hexdigest()


def _inspect(path: Path):
    # Immutable mode is only for a sealed, sidecar-free copy. Never use it
    # on the live WAL database (doing so can skip committed transactions).
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise RecoveryError("SQLite integrity check failed")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RecoveryError("Foreign key check failed")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
        counts = {
            name: db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in CHECKPOINTS if name in tables
        }
        if not counts:
            raise RecoveryError("No recognized application tables")
        return {"counts": counts, "user_version": db.execute("PRAGMA user_version").fetchone()[0]}


@contextmanager
def _fresh_directory(path: Path):
    """Reserve the path exclusively. A crashed partial copy has no completion marker."""
    if path.parent.is_symlink() or not path.parent.is_dir():
        raise RecoveryError("Provide an existing, trusted destination parent")
    path.mkdir(mode=0o700, exist_ok=False)
    try:
        yield
        _sync_dir(path)
        _sync_dir(path.parent)
    except BaseException:
        # The directory was created by us. Never recursively remove unrelated files.
        for name in (
            MANIFEST,
            ".manifest.tmp",
            DATABASE,
            ".database.tmp",
            ".database.tmp-journal",
            ".database.tmp-wal",
            ".database.tmp-shm",
        ):
            (path / name).unlink(missing_ok=True)
        path.rmdir()
        raise


def _online_copy(source: Path, destination: Path, timeout: float):
    deadline = time.monotonic() + timeout

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise RecoveryError("Online snapshot deadline exceeded")

    with _open_exclusive(destination):
        pass
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)) as src:
        with closing(sqlite3.connect(destination)) as dest:
            src.backup(dest, pages=256, progress=progress, sleep=0.1)
            # A portable image must not rely on a sidecar journal at the source.
            if dest.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise RecoveryError("Could not seal standalone snapshot")
    with destination.open("r+b") as handle:
        os.fsync(handle.fileno())


def create(database: Path, output: Path, *, timeout: float = 120) -> dict:
    """Capture all committed SQLite data, including WAL frames and triggers."""
    _regular(database)
    if not math.isfinite(timeout) or timeout <= 0:
        raise RecoveryError("Invalid snapshot timeout")
    started = _now()
    with _fresh_directory(output):
        pending = output / ".database.tmp"
        _online_copy(database, pending, timeout)
        manifest = {
            "format": FORMAT,
            "started_at": started.isoformat(),
            "database": DATABASE,
            "bytes": pending.stat().st_size,
            "sha256": _digest(pending),
            **_inspect(pending),
            "completed_at": _now().isoformat(),
        }
        pending.rename(output / DATABASE)
        _sync_dir(output)
        meta = output / ".manifest.tmp"
        with _open_exclusive(meta) as handle:
            handle.write((json.dumps(manifest, sort_keys=True) + "\n").encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        meta.rename(output / MANIFEST)
        return _receipt(manifest, _digest(output / MANIFEST))


def _receipt(manifest, fingerprint):
    return {
        "started_at": manifest["started_at"],
        "completed_at": manifest["completed_at"],
        "bytes": manifest["bytes"],
        "manifest_sha256": fingerprint,
        "counts": manifest["counts"],
    }


def _read_manifest(snapshot: Path, fingerprint: str | None, max_age_hours: float | None):
    if snapshot.is_symlink() or not snapshot.is_dir() or {p.name for p in snapshot.iterdir()} != {MANIFEST, DATABASE}:
        raise RecoveryError("Expected a complete two-file snapshot")
    meta, db = snapshot / MANIFEST, snapshot / DATABASE
    _regular(meta)
    _regular(db)
    if meta.stat().st_size > 16 * 1024:
        raise RecoveryError("Invalid manifest size")
    raw = meta.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if fingerprint is not None and fingerprint != actual:
        raise RecoveryError("Manifest fingerprint mismatch")
    try:
        info = json.loads(raw)
        if not isinstance(info, dict) or info["format"] != FORMAT or info["database"] != DATABASE:
            raise RecoveryError("Unexpected format")
        if info["bytes"] != db.stat().st_size or not isinstance(info["sha256"], str):
            raise RecoveryError("Database size or digest mismatch")
        started = datetime.fromisoformat(info["started_at"])
        completed = datetime.fromisoformat(info["completed_at"])
        now = _now()
        if not started.tzinfo or not completed.tzinfo or not started <= completed <= now:
            raise RecoveryError("Invalid snapshot timestamps")
        if max_age_hours is not None:
            if not math.isfinite(max_age_hours) or max_age_hours <= 0:
                raise RecoveryError("Invalid snapshot age limit")
            if (now - started).total_seconds() > max_age_hours * 3600:
                raise RecoveryError("Snapshot exceeds recovery point objective")
    except RecoveryError:
        raise
    except (TypeError, KeyError, ValueError, RecursionError) as exc:
        raise RecoveryError("Invalid snapshot manifest") from exc
    return info, actual


def verify(
    snapshot: Path,
    *,
    manifest_sha256: str | None = None,
    max_age_hours: float | None = None,
    restore_to: Path | None = None,
) -> dict:
    """Validate the exact bytes that will be promoted. Never trust manifest file paths."""
    info, fingerprint = _read_manifest(snapshot, manifest_sha256, max_age_hours)
    source = snapshot / DATABASE

    def validate(path: Path, digest: str):
        if digest != info["sha256"]:
            raise RecoveryError("Snapshot digest mismatch")
        metadata = _inspect(path)
        if any(info.get(key) != value for key, value in metadata.items()):
            raise RecoveryError("Application checkpoints differ")

    if restore_to is not None and restore_to.resolve().is_relative_to(snapshot.resolve()):
        raise RecoveryError("Destination must be outside the snapshot")
    if restore_to is None:
        validate(source, _digest(source))
    else:
        with _fresh_directory(restore_to):
            pending = restore_to / ".database.tmp"
            with _open_exclusive(pending) as handle:
                digest = _digest(source, output=handle)
                handle.flush()
                os.fsync(handle.fileno())
            if _digest(pending) != digest:
                raise RecoveryError("Restored copy differs")
            validate(pending, digest)
            pending.rename(restore_to / DATABASE)
    return _receipt(info, fingerprint)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    snapshot = commands.add_parser("create", help="Read an existing live SQLite database")
    snapshot.add_argument("--db", required=True, type=Path)
    snapshot.add_argument("--output", required=True, type=Path)
    snapshot.add_argument("--timeout", type=float, default=120, help="Online copy deadline in seconds")
    for action in ("verify", "restore"):
        task = commands.add_parser(action)
        task.add_argument("--snapshot", required=True, type=Path)
        task.add_argument("--manifest-sha256", help="Digest recorded in separate trusted storage")
        task.add_argument("--max-age-hours", type=float)
        if action == "restore":
            task.add_argument("--output", type=Path, required=True, help="New directory, never a live data directory")
    args = parser.parse_args(argv)
    start = time.monotonic()
    try:
        if args.action == "create":
            receipt = create(args.db, args.output, timeout=args.timeout)
        else:
            receipt = verify(
                args.snapshot,
                manifest_sha256=args.manifest_sha256,
                max_age_hours=args.max_age_hours,
                restore_to=getattr(args, "output", None),
            )
    except RecoveryError as exc:
        print(f"Recovery check failed. {exc}", file=sys.stderr)
        return 1
    except FileExistsError:
        print("Destination already exists. Choose a new directory.", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error):
        print(
            "Database or filesystem operation failed. Check paths, integrity, permissions and free space.",
            file=sys.stderr,
        )
        return 1
    print(json.dumps({"action": args.action, "elapsed_seconds": round(time.monotonic() - start, 3), **receipt}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
