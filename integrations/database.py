"""Manajemen penyimpanan SQLite untuk riwayat sesi, preset filter Regex, pengaturan, dan antrean."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class RegexPresetRecord:
    """Representasi baris preset filter Regular Expression di database."""

    id: int
    name: str
    pattern: str
    replacement: str
    description: str
    is_enabled: bool
    is_builtin: bool


class DatabaseManager:
    """Pengelola koneksi dan operasi SQLite untuk PyMerge Studio."""

    DEFAULT_SETTINGS: dict[str, str] = {
        "theme": "dark",
        "ignore_whitespace": "false",
        "ignore_all_whitespace": "false",
        "ignore_blank_lines": "false",
        "ignore_line_endings": "true",
        "ignore_case": "false",
        "font_family": "Consolas",
        "font_size": "11",
        "debounce_ms": "220",
        "show_whitespace_markers": "false",
    }

    BUILTIN_REGEX_PRESETS: list[tuple[str, str, str, str, int]] = [
        (
            "ISO-8601 Timestamps",
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?",
            "<TIMESTAMP>",
            "Mengabaikan perbedaan stempel waktu format ISO-8601.",
            0,
        ),
        (
            "UUID / GUID",
            r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
            "<UUID>",
            "Mengabaikan perbedaan pengenal unik UUID/GUID.",
            0,
        ),
        (
            "Git Commit SHA-1",
            r"\b[0-9a-f]{40}\b",
            "<COMMIT_SHA>",
            "Mengabaikan hash commit Git 40-karakter.",
            0,
        ),
        (
            "Trailing Whitespace",
            r"[ \t]+$",
            "",
            "Menghapus spasi atau tab berlebih di akhir baris.",
            1,
        ),
    ]

    def __init__(self, db_path: Path | str | None = None) -> None:
        if db_path is None:
            base_dir = Path.home() / ".pymerge_studio"
            base_dir.mkdir(parents=True, exist_ok=True)
            self.db_path = base_dir / "pymerge.db"
        else:
            self.db_path = Path(db_path)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        ddl_statements = [
            """
            CREATE TABLE IF NOT EXISTS session_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_type TEXT NOT NULL CHECK (session_type IN ('file_2way', 'file_3way', 'folder', 'image', 'binary')),
                left_path TEXT NOT NULL,
                center_path TEXT,
                right_path TEXT NOT NULL,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                last_opened_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_session_history_last_opened
                ON session_history (last_opened_at DESC);
            """,
            """
            CREATE TABLE IF NOT EXISTS regex_presets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                pattern TEXT NOT NULL,
                replacement TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                is_enabled INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
                is_builtin INTEGER NOT NULL DEFAULT 0 CHECK (is_builtin IN (0, 1)),
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS comparison_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_path TEXT NOT NULL,
                item_type TEXT NOT NULL DEFAULT 'file' CHECK (item_type IN ('file', 'folder')),
                status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'consumed')),
                added_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_comparison_queue_status
                ON comparison_queue (status, added_at ASC);
            """,
        ]

        with self._connect() as conn:
            for stmt in ddl_statements:
                conn.execute(stmt)

            for key, default_val in self.DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?);",
                    (key, default_val),
                )

            for name, pattern, replacement, description, enabled in self.BUILTIN_REGEX_PRESETS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO regex_presets (name, pattern, replacement, description, is_enabled, is_builtin)
                    VALUES (?, ?, ?, ?, ?, 1);
                    """,
                    (name, pattern, replacement, description, enabled),
                )

    def add_session(
        self,
        session_type: str,
        left_path: str,
        right_path: str,
        center_path: str | None = None,
        title: str | None = None,
    ) -> int:
        """Menyimpan atau memperbarui riwayat sesi perbandingan."""
        computed_title = title or f"{Path(left_path).name} ↔ {Path(right_path).name}"
        with self._connect() as conn:
            existing = conn.execute(
                """
                SELECT id FROM session_history
                WHERE session_type = ? AND left_path = ? AND right_path = ?
                  AND COALESCE(center_path, '') = COALESCE(?, '');
                """,
                (session_type, left_path, right_path, center_path),
            ).fetchone()

            if existing is not None:
                session_id = int(existing["id"])
                conn.execute(
                    """
                    UPDATE session_history
                    SET title = ?, last_opened_at = datetime('now')
                    WHERE id = ?;
                    """,
                    (computed_title, session_id),
                )
                return session_id

            cursor = conn.execute(
                """
                INSERT INTO session_history (session_type, left_path, center_path, right_path, title)
                VALUES (?, ?, ?, ?, ?);
                """,
                (session_type, left_path, center_path, right_path, computed_title),
            )
            return int(cursor.lastrowid or 0)

    def get_recent_sessions(self, limit: int = 25) -> list[dict[str, Any]]:
        """Mengambil daftar sesi perbandingan terbaru."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, session_type, left_path, center_path, right_path, title, created_at, last_opened_at
                FROM session_history
                ORDER BY last_opened_at DESC
                LIMIT ?;
                """,
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def clear_sessions(self) -> None:
        """Menghapus seluruh riwayat sesi."""
        with self._connect() as conn:
            conn.execute("DELETE FROM session_history;")

    def get_regex_presets(self, only_enabled: bool = False) -> list[RegexPresetRecord]:
        """Mengambil seluruh preset Regex dari database."""
        query = """
            SELECT id, name, pattern, replacement, description, is_enabled, is_builtin
            FROM regex_presets
        """
        if only_enabled:
            query += " WHERE is_enabled = 1"
        query += " ORDER BY is_builtin DESC, name ASC;"

        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
            return [
                RegexPresetRecord(
                    id=int(r["id"]),
                    name=str(r["name"]),
                    pattern=str(r["pattern"]),
                    replacement=str(r["replacement"]),
                    description=str(r["description"]),
                    is_enabled=bool(r["is_enabled"]),
                    is_builtin=bool(r["is_builtin"]),
                )
                for r in rows
            ]

    def save_regex_preset(
        self,
        name: str,
        pattern: str,
        replacement: str = "",
        description: str = "",
        is_enabled: bool = True,
    ) -> int:
        """Menambah atau memperbarui preset Regex kustom."""
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO regex_presets (name, pattern, replacement, description, is_enabled, is_builtin)
                VALUES (?, ?, ?, ?, ?, 0)
                ON CONFLICT(name) DO UPDATE SET
                    pattern = excluded.pattern,
                    replacement = excluded.replacement,
                    description = excluded.description,
                    is_enabled = excluded.is_enabled;
                """,
                (name.strip(), pattern, replacement, description.strip(), 1 if is_enabled else 0),
            )
            return int(cursor.lastrowid or 0)

    def toggle_regex_preset(self, preset_id: int, enabled: bool) -> None:
        """Mengaktifkan atau menonaktifkan preset Regex."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE regex_presets SET is_enabled = ? WHERE id = ?;",
                (1 if enabled else 0, preset_id),
            )

    def delete_regex_preset(self, preset_id: int) -> None:
        """Menghapus preset Regex kustom (preset bawaan dilindungi)."""
        with self._connect() as conn:
            conn.execute("DELETE FROM regex_presets WHERE id = ? AND is_builtin = 0;", (preset_id,))

    def get_setting(self, key: str, default: str = "") -> str:
        """Membaca nilai pengaturan berdasarkan kunci."""
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = ?;", (key,)).fetchone()
            return str(row["value"]) if row is not None else default

    def set_setting(self, key: str, value: str) -> None:
        """Menyimpan nilai pengaturan aplikasi."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, datetime('now'))
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = datetime('now');
                """,
                (key, value),
            )

    def get_all_settings(self) -> dict[str, str]:
        """Mengambil seluruh pasangan pengaturan aplikasi."""
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM app_settings;").fetchall()
            return {str(r["key"]): str(r["value"]) for r in rows}

    def enqueue_item(self, target_path: str) -> int:
        """Menambahkan path file atau folder ke daftar antrean Queue for Comparison."""
        resolved = os.path.abspath(target_path)
        item_type = "folder" if os.path.isdir(resolved) else "file"
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO comparison_queue (file_path, item_type, status)
                VALUES (?, ?, 'queued');
                """,
                (resolved, item_type),
            )
            return int(cursor.lastrowid or 0)

    def get_queued_items(self) -> list[dict[str, Any]]:
        """Mengambil daftar item yang masih menunggu di antrean perbandingan."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, file_path, item_type, status, added_at
                FROM comparison_queue
                WHERE status = 'queued'
                ORDER BY added_at ASC, id ASC;
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def pop_pair_from_queue(self) -> tuple[str, str] | None:
        """Mengambil dan menandai 2 item teratas dari antrean untuk dibandingkan."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, file_path FROM comparison_queue
                WHERE status = 'queued'
                ORDER BY added_at ASC, id ASC
                LIMIT 2;
                """
            ).fetchall()
            if len(rows) < 2:
                return None
            ids = (int(rows[0]["id"]), int(rows[1]["id"]))
            conn.execute(
                "UPDATE comparison_queue SET status = 'consumed' WHERE id IN (?, ?);",
                ids,
            )
            return str(rows[0]["file_path"]), str(rows[1]["file_path"])

    def remove_queue_item(self, item_id: int) -> None:
        """Menghapus satu item dari daftar antrean."""
        with self._connect() as conn:
            conn.execute("DELETE FROM comparison_queue WHERE id = ?;", (item_id,))

    def clear_queue(self) -> None:
        """Mengosongkan seluruh antrean perbandingan."""
        with self._connect() as conn:
            conn.execute("DELETE FROM comparison_queue WHERE status = 'queued';")