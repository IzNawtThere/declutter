"""SQLite transactional audit & undo journal for Declutter."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterator

from .config import DEFAULT_JOURNAL_PATH


@dataclass
class JournalOperation:
    op_id: str
    run_id: str
    seq: int
    timestamp: float
    action: str
    folder_id: str
    rule_id: str
    category: str
    src_path: str
    dst_path: str | None
    size_bytes: int
    sha256: str | None
    status: str  # "applied", "undone", "failed", "skipped"
    error: str | None = None
    undone_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Journal:
    """Append-only SQLite audit trail supporting full or per-item undo."""

    def __init__(self, db_path: Path | None = None):
        self.db_path = db_path or DEFAULT_JOURNAL_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    started_at REAL NOT NULL,
                    finished_at REAL,
                    mode TEXT NOT NULL,
                    dry_run INTEGER NOT NULL DEFAULT 0,
                    moved_count INTEGER NOT NULL DEFAULT 0,
                    trashed_count INTEGER NOT NULL DEFAULT 0,
                    skipped_count INTEGER NOT NULL DEFAULT 0,
                    failed_count INTEGER NOT NULL DEFAULT 0,
                    reclaimed_bytes INTEGER NOT NULL DEFAULT 0,
                    notes TEXT DEFAULT '',
                    summary_json TEXT DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS operations (
                    op_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(run_id),
                    seq INTEGER NOT NULL,
                    timestamp REAL NOT NULL,
                    action TEXT NOT NULL,
                    folder_id TEXT NOT NULL,
                    rule_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    src_path TEXT NOT NULL,
                    dst_path TEXT,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    sha256 TEXT,
                    status TEXT NOT NULL,
                    error TEXT,
                    undone_at REAL
                );

                CREATE INDEX IF NOT EXISTS idx_ops_run ON operations(run_id, seq);
                CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at DESC);

                CREATE TABLE IF NOT EXISTS smart_rename_usage (
                    usage_id TEXT PRIMARY KEY,
                    recorded_at REAL NOT NULL,
                    op_id TEXT,
                    source_name TEXT NOT NULL,
                    proposed_name TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    billable INTEGER NOT NULL DEFAULT 1
                );
                """
            )

    def start_run(self, mode: str, dry_run: bool = False, notes: str = "") -> str:
        run_id = f"run_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (run_id, started_at, mode, dry_run, notes)
                VALUES (?, ?, ?, ?, ?)
                """,
                (run_id, time.time(), mode, 1 if dry_run else 0, notes),
            )
        return run_id

    def record_operation(self, op: JournalOperation) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO operations (
                    op_id, run_id, seq, timestamp, action, folder_id, rule_id,
                    category, src_path, dst_path, size_bytes, sha256, status, error, undone_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    op.op_id,
                    op.run_id,
                    op.seq,
                    op.timestamp,
                    op.action,
                    op.folder_id,
                    op.rule_id,
                    op.category,
                    op.src_path,
                    op.dst_path,
                    op.size_bytes,
                    op.sha256,
                    op.status,
                    op.error,
                    op.undone_at,
                ),
            )

    def finish_run(
        self,
        run_id: str,
        *,
        moved_count: int,
        trashed_count: int,
        skipped_count: int,
        failed_count: int,
        reclaimed_bytes: int,
        summary: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs
                SET finished_at = ?, moved_count = ?, trashed_count = ?,
                    skipped_count = ?, failed_count = ?, reclaimed_bytes = ?,
                    summary_json = ?
                WHERE run_id = ?
                """,
                (
                    time.time(),
                    moved_count,
                    trashed_count,
                    skipped_count,
                    failed_count,
                    reclaimed_bytes,
                    json.dumps(summary or {}),
                    run_id,
                ),
            )

    def mark_undone(self, op_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE operations SET status = 'undone', undone_at = ? WHERE op_id = ?",
                (time.time(), op_id),
            )

    def list_runs(self, limit: int = 30, include_dry_runs: bool = False) -> list[dict[str, Any]]:
        where = "" if include_dry_runs else "WHERE dry_run = 0"
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT r.*,
                    (SELECT COUNT(*) FROM operations o WHERE o.run_id = r.run_id AND o.status = 'applied') AS undoable_count,
                    (SELECT COUNT(*) FROM operations o WHERE o.run_id = r.run_id AND o.status = 'undone') AS undone_count
                FROM runs r
                {where}
                ORDER BY r.started_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if not row:
                return None
            ops = conn.execute(
                "SELECT * FROM operations WHERE run_id = ? ORDER BY seq ASC",
                (run_id,),
            ).fetchall()
        data = dict(row)
        data["operations"] = [dict(o) for o in ops]
        return data

    def get_latest_undoable_run_id(self) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT r.run_id
                FROM runs r
                WHERE r.dry_run = 0
                  AND EXISTS (
                      SELECT 1 FROM operations o
                      WHERE o.run_id = r.run_id AND o.status = 'applied'
                  )
                ORDER BY r.started_at DESC
                LIMIT 1
                """
            ).fetchone()
        return str(row["run_id"]) if row else None

    def get_operation(self, op_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM operations WHERE op_id = ?", (op_id,)).fetchone()
        return dict(row) if row else None

    def record_smart_rename_usage(
        self,
        *,
        op_id: str | None,
        source_name: str,
        proposed_name: str,
        provider: str,
        billable: bool = True,
    ) -> str:
        usage_id = f"sr_{uuid.uuid4().hex[:12]}"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO smart_rename_usage (
                    usage_id, recorded_at, op_id, source_name, proposed_name, provider, billable
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (usage_id, time.time(), op_id, source_name, proposed_name, provider, 1 if billable else 0),
            )
        return usage_id

    def count_smart_rename_usage(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM smart_rename_usage WHERE billable = 1"
            ).fetchone()
        return int(row["cnt"]) if row else 0
