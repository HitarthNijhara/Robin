"""Robin's SQLite database: one file in the user's data folder (db/robin.db, permissions 600).

Migrations: the database stores its version in `PRAGMA user_version`. To change the schema in a later
step, add a function to MIGRATIONS (e.g. `3: _v3_add_embeddings`). It runs once, in order, on startup.
"""

import json
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

from core import paths
from core.security.redact import redact

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
ACTION_STATUSES = ("ok", "error", "blocked", "dry_run", "denied")
MAX_LOGGED_RESULT = 500


def _v1_initial(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))


def _v2_brain_column(conn: sqlite3.Connection) -> None:
    """Which brain (e.g. 'ollama:qwen3-vl:8b-instruct', 'apple:on-device', 'fastlane') handled each action."""
    conn.execute("ALTER TABLE action_log ADD COLUMN brain TEXT")


def _v3_memory(conn: sqlite3.Connection) -> None:
    """Step 3 memory: kind, real dates, last used. Old notes are kept as they are (kind 'fact', source 'user')."""
    conn.execute("ALTER TABLE memory_fact ADD COLUMN kind TEXT NOT NULL DEFAULT 'fact'")
    conn.execute("ALTER TABLE memory_fact ADD COLUMN event_date TEXT")  # ISO date, e.g. 2027-01-10
    conn.execute("ALTER TABLE memory_fact ADD COLUMN last_used TEXT")
    conn.execute("UPDATE memory_fact SET source = 'user' WHERE source IS NULL OR source = ''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_memory_date ON memory_fact(event_date)")
    # Small key/value table: which embedding model made the stored vectors (so a change re-embeds everything).
    conn.execute("CREATE TABLE IF NOT EXISTS memory_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def _v4_timeline(conn: sqlite3.Connection) -> None:
    """Step 6.5 awareness: one timeline of what matters across sources (email / whatsapp / calendar / reminder /
    memory, later moodle). Summaries are OUTSIDE text (data): flagged items carry injected instructions, never acted
    on. `ref` points to the original message. Sync cursors live in memory_meta ("timeline.*" keys)."""
    conn.execute("""CREATE TABLE IF NOT EXISTS timeline_item (
        id INTEGER PRIMARY KEY,
        source TEXT NOT NULL,
        ref_key TEXT NOT NULL,
        thread_id TEXT,
        thread_name TEXT,
        people TEXT NOT NULL DEFAULT '[]',
        at TEXT NOT NULL,
        type TEXT NOT NULL,
        due TEXT,
        summary TEXT NOT NULL,
        ref TEXT NOT NULL DEFAULT '{}',
        flagged INTEGER NOT NULL DEFAULT 0,
        ambiguous INTEGER NOT NULL DEFAULT 0,
        done INTEGER NOT NULL DEFAULT 0,
        embedding BLOB,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        UNIQUE (source, ref_key, type)
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_timeline_due ON timeline_item(due)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_timeline_at ON timeline_item(at)")
    conn.execute("CREATE TABLE IF NOT EXISTS memory_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def _v5_timeline_confidence(conn: sqlite3.Connection) -> None:
    """Smarter awareness: how sure Robin is that an item is a real task for the user (rules propose, the model
    judges). Old items keep a neutral 0.6 (still shown); `ambiguous` = not judged by the model yet."""
    conn.execute("ALTER TABLE timeline_item ADD COLUMN confidence REAL NOT NULL DEFAULT 0.6")


def _v6_document_index(conn: sqlite3.Connection) -> None:
    """Step 7.5 Moodle mirror: the shared `document` table also holds extracted text and the searchable chunks
    (kind 'chunk', with a nomic-embed-text vector). No new table."""
    conn.execute("ALTER TABLE document ADD COLUMN text TEXT")
    conn.execute("ALTER TABLE document ADD COLUMN embedding BLOB")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_document_kind ON document(source, kind)")


# version -> upgrade function. Never edit an old one; add a new number instead.
MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    1: _v1_initial,
    2: _v2_brain_column,
    3: _v3_memory,
    4: _v4_timeline,
    5: _v5_timeline_confidence,
    6: _v6_document_index,
}
LATEST_VERSION = max(MIGRATIONS)


def db_path() -> Path:
    return paths.subdir("db") / "robin.db"


class DB:
    def __init__(self, path: Path | None = None):
        self.path = path or db_path()
        new = not self.path.exists()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        # Deleted rows are overwritten with zeros, so "forget" really removes the text from the file.
        self.conn.execute("PRAGMA secure_delete = ON")
        self.current_brain: str | None = None  # stamped on every action_log row
        if new:
            os.chmod(self.path, 0o600)
        self.migrate()

    # ------------------------------------------------------------------ migrations
    @property
    def version(self) -> int:
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def migrate(self) -> None:
        for v in sorted(MIGRATIONS):
            if v > self.version:
                with self.conn:
                    MIGRATIONS[v](self.conn)
                    self.conn.execute(f"PRAGMA user_version = {int(v)}")

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ action log
    def log_action(
        self,
        tool: str,
        arguments: dict | None,
        result: str | None,
        status: str,
        *,
        needed_confirmation: bool = False,
        user_confirmed: bool | None = None,
        source: str = "user",
        brain: str | None = None,
    ) -> int:
        if status not in ACTION_STATUSES:
            raise ValueError(f"bad status {status}")
        args = redact(json.dumps(arguments or {}, ensure_ascii=False, default=str))
        res = redact(str(result))[:MAX_LOGGED_RESULT] if result is not None else None
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO action_log (tool, arguments, result, status, needed_confirmation, user_confirmed, source,"
                " brain) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (tool, args, res, status, int(needed_confirmation),
                 None if user_confirmed is None else int(user_confirmed), redact(source), brain or self.current_brain),
            )
        return cur.lastrowid

    def recent_actions(self, n: int = 10) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM action_log ORDER BY id DESC LIMIT ?", (n,)).fetchall()

    # ------------------------------------------------------------------ messages / memory (used by the safety gate)
    def record_message(self, channel: str, direction: str, counterpart: str, body: str, source: str = "robin") -> int:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO message (channel, direction, counterpart, body, sent_at, source)"
                " VALUES (?, ?, ?, ?, datetime('now','localtime'), ?)",
                (channel, direction, counterpart, redact(body), source),
            )
        return cur.lastrowid

    def known_recipients(self) -> set[str]:
        """People the user has actually messaged before (exfiltration guard)."""
        rows = self.conn.execute("SELECT DISTINCT counterpart FROM message WHERE direction = 'out'").fetchall()
        return {r[0].strip().lower() for r in rows if r[0]}

    def memory_texts(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT text FROM memory_fact").fetchall()]

    def tables(self) -> list[str]:
        rows = self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall()
        return [r[0] for r in rows]


def open_db() -> DB:
    return DB()
