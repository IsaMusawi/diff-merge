"""SQLite persistence layer for session snapshots, rollback checkpoints, history, and settings."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


@dataclass(slots=True)
class SnapshotRecord:
    """Represents a stored pre-merge or manual checkpoint snapshot."""

    id: int
    session_key: str
    source_path: str
    target_path: str
    label: str
    snapshot_type: str
    source_content: str
    target_content: str
    hunks_remaining: int
    created_at: str


@dataclass(slots=True)
class HistoryRecord:
    """Represents a recently compared Source/Target file pair."""

    id: int
    source_path: str
    target_path: str
    last_opened_at: str
    hunk_count: int


class StorageManager:
    """Manages SQLite state persistence in ~/.pymerge/pymerge_state.db."""

    def __init__(self, db_path: Path | None = None) -> None:
        if db_path is None:
            base_dir = Path.home() / ".pymerge"
            base_dir.mkdir(parents=True, exist_ok=True)
            db_path = base_dir / "pymerge_state.db"
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)

        self.db_path = db_path
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS comparison_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_path TEXT NOT NULL,
                    target_path TEXT NOT NULL,
                    last_opened_at TEXT NOT NULL,
                    hunk_count INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(source_path, target_path)
                );

                CREATE TABLE IF NOT EXISTS session_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_key TEXT NOT NULL,
                    source_path TEXT NOT NULL DEFAULT '',
                    target_path TEXT NOT NULL DEFAULT '',
                    label TEXT NOT NULL,
                    snapshot_type TEXT NOT NULL,
                    source_content TEXT NOT NULL,
                    target_content TEXT NOT NULL,
                    hunks_remaining INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_snapshots_session_created
                    ON session_snapshots (session_key, id DESC);

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                """
            )

            # Auto-migrate older databases where app_settings used `value` instead of `value_json`
            cols = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(app_settings);").fetchall()
            }
            if "value" in cols and "value_json" not in cols:
                conn.execute(
                    "ALTER TABLE app_settings RENAME COLUMN value TO value_json;"
                )

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def build_session_key(source_path: str | None, target_path: str | None) -> str:
        src = source_path.strip() if source_path else "memory://source"
        tgt = target_path.strip() if target_path else "memory://target"
        return f"{src}::{tgt}"

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        """Retrieve a JSON-decoded setting value."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?;",
                (key,),
            ).fetchone()
        if row is None:
            return default
        try:
            return json.loads(str(row["value_json"]))
        except json.JSONDecodeError:
            return default

    def set_setting(self, key: str, value: Any) -> None:
        """Store a JSON-encoded setting value."""
        serialized = json.dumps(value)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value_json)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json;
                """,
                (key, serialized),
            )

    # ------------------------------------------------------------------
    # Recent Comparison History
    # ------------------------------------------------------------------

    def record_comparison(
        self,
        source_path: str,
        target_path: str,
        hunk_count: int = 0,
    ) -> None:
        """Insert or update a recently compared file pair."""
        now = self._now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO comparison_history (source_path, target_path, last_opened_at, hunk_count)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(source_path, target_path) DO UPDATE SET
                    last_opened_at = excluded.last_opened_at,
                    hunk_count = excluded.hunk_count;
                """,
                (source_path, target_path, now, hunk_count),
            )

    def get_recent_comparisons(self, limit: int = 12) -> list[HistoryRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, source_path, target_path, last_opened_at, hunk_count
                FROM comparison_history
                ORDER BY last_opened_at DESC, id DESC
                LIMIT ?;
                """,
                (limit,),
            ).fetchall()
        return [
            HistoryRecord(
                id=int(r["id"]),
                source_path=str(r["source_path"]),
                target_path=str(r["target_path"]),
                last_opened_at=str(r["last_opened_at"]),
                hunk_count=int(r["hunk_count"]),
            )
            for r in rows
        ]

    def clear_history(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM comparison_history;")

    # ------------------------------------------------------------------
    # Session Snapshots & Rollback Checkpoints
    # ------------------------------------------------------------------

    def create_snapshot(
        self,
        session_key: str,
        source_path: str,
        target_path: str,
        label: str,
        snapshot_type: str,
        source_content: str,
        target_content: str,
        hunks_remaining: int,
    ) -> int:
        now = self._now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO session_snapshots (
                    session_key,
                    source_path,
                    target_path,
                    label,
                    snapshot_type,
                    source_content,
                    target_content,
                    hunks_remaining,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    session_key,
                    source_path,
                    target_path,
                    label,
                    snapshot_type,
                    source_content,
                    target_content,
                    hunks_remaining,
                    now,
                ),
            )
            return int(cursor.lastrowid or 0)

    def get_snapshots(self, session_key: str, limit: int = 50) -> list[SnapshotRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, session_key, source_path, target_path, label,
                       snapshot_type, source_content, target_content,
                       hunks_remaining, created_at
                FROM session_snapshots
                WHERE session_key = ?
                ORDER BY id DESC
                LIMIT ?;
                """,
                (session_key, limit),
            ).fetchall()
        return [
            SnapshotRecord(
                id=int(r["id"]),
                session_key=str(r["session_key"]),
                source_path=str(r["source_path"]),
                target_path=str(r["target_path"]),
                label=str(r["label"]),
                snapshot_type=str(r["snapshot_type"]),
                source_content=str(r["source_content"]),
                target_content=str(r["target_content"]),
                hunks_remaining=int(r["hunks_remaining"]),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    def get_snapshot_by_id(self, snapshot_id: int) -> SnapshotRecord | None:
        with self._connect() as conn:
            r = conn.execute(
                """
                SELECT id, session_key, source_path, target_path, label,
                       snapshot_type, source_content, target_content,
                       hunks_remaining, created_at
                FROM session_snapshots
                WHERE id = ?;
                """,
                (snapshot_id,),
            ).fetchone()
        if r is None:
            return None
        return SnapshotRecord(
            id=int(r["id"]),
            session_key=str(r["session_key"]),
            source_path=str(r["source_path"]),
            target_path=str(r["target_path"]),
            label=str(r["label"]),
            snapshot_type=str(r["snapshot_type"]),
            source_content=str(r["source_content"]),
            target_content=str(r["target_content"]),
            hunks_remaining=int(r["hunks_remaining"]),
            created_at=str(r["created_at"]),
        )

    def delete_snapshot(self, snapshot_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM session_snapshots WHERE id = ?;", (snapshot_id,))
