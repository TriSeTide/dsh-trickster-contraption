"""SQLite persistence for the Ayla CLI runtime.

The store deliberately never touches credentials.  Tokens belong to the API
client's session.json (0600); this database only keeps page-stack snapshots,
drafts and the set of media ids already shown.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from ..config import CONFIG_DIR

DEFAULT_STATE_FILENAME = "state.db"


class SqliteStore:
    """Small, thread-safe SQLite store.

    Parameters
    ----------
    path:
        Explicit database path.  Tests pass a tmp directory; production uses
        ~/.ayla-cli/state.db (or AYLA_STATE_DB).
    """

    def __init__(self, path: str | os.PathLike[str] | None = None):
        if path is None:
            env_path = os.environ.get("AYLA_STATE_DB")
            path = Path(env_path) if env_path else CONFIG_DIR / DEFAULT_STATE_FILENAME
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._harden_permissions()

    def _harden_permissions(self) -> None:
        # Best-effort only; Windows has no POSIX mode bits.
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS drafts (
                    scope TEXT PRIMARY KEY,
                    text TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS page_stack (
                    position INTEGER PRIMARY KEY,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS seen_media (
                    media_id TEXT PRIMARY KEY,
                    seen_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    # -- drafts ---------------------------------------------------------
    def load_drafts(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT scope, text FROM drafts").fetchall()
        return {str(r["scope"]): str(r["text"]) for r in rows}

    def save_draft(self, scope: str, text: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO drafts(scope, text, updated_at) VALUES(?, ?, ?) "
                "ON CONFLICT(scope) DO UPDATE SET text=excluded.text, "
                "updated_at=excluded.updated_at",
                (str(scope), str(text), time.time()),
            )

    def delete_draft(self, scope: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM drafts WHERE scope=?", (str(scope),))

    # -- page stack -----------------------------------------------------
    def load_stack(self) -> list[dict[str, Any]]:
        import json

        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM page_stack ORDER BY position ASC"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                out.append(json.loads(row["payload"]))
            except (TypeError, ValueError):
                continue
        return out

    def save_stack(self, pages: list[dict[str, Any]]) -> None:
        import json

        with self._lock, self._conn:
            self._conn.execute("DELETE FROM page_stack")
            self._conn.executemany(
                "INSERT INTO page_stack(position, payload) VALUES(?, ?)",
                [(i, json.dumps(p, ensure_ascii=False, default=str)) for i, p in enumerate(pages)],
            )

    # -- seen media -----------------------------------------------------
    def load_seen_media(self) -> set[str]:
        with self._lock:
            rows = self._conn.execute("SELECT media_id FROM seen_media").fetchall()
        return {str(r["media_id"]) for r in rows}

    def add_seen_media(self, media_id: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO seen_media(media_id, seen_at) VALUES(?, ?)",
                (str(media_id), time.time()),
            )
            return cur.rowcount > 0

    def clear_seen_media(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM seen_media")

    # -- generic key/value ---------------------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key=?", (str(key),)).fetchone()
        return str(row["value"]) if row is not None else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO kv(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(key), str(value)),
            )

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass


# Public name used by the MCP server's build_runtime(): Store() must be
# default-constructible and point at ~/.ayla-cli/state.db.
Store = SqliteStore

__all__ = ["Store", "SqliteStore", "DEFAULT_STATE_FILENAME"]
