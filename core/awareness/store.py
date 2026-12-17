"""The timeline: one table (timeline_item in robin.db, data folder only, secure_delete on, covered by robin wipe /
export because they take the whole data folder) of what matters across the user's sources.

Search = nomic-embed-text embeddings (the memory embedder; keyword fallback without it) + word overlap, filtered by
source / type / person / chat / dates. Deleting zeroes the embedding first, then removes the row.
"""

import json
import math
import re
from array import array
from dataclasses import dataclass, field
from datetime import date, datetime

from memory.embed import Embedder

META = "memory_meta"


@dataclass
class Item:
    source: str  # email / whatsapp / calendar / reminder / memory / moodle
    ref_key: str  # unique per source (message id, event id …)
    at: str  # ISO time of the original
    type: str
    summary: str
    thread_id: str = ""
    thread_name: str = ""
    people: list[str] = field(default_factory=list)
    due: str = ""
    ref: dict = field(default_factory=dict)  # pointer to the original (chat id + message id, mail id …)
    flagged: bool = False
    ambiguous: bool = False
    done: bool = False
    confidence: float = 0.6
    id: int = 0

    @classmethod
    def from_row(cls, r) -> "Item":
        return cls(source=r["source"], ref_key=r["ref_key"], at=r["at"], type=r["type"], summary=r["summary"],
                   thread_id=r["thread_id"] or "", thread_name=r["thread_name"] or "",
                   people=json.loads(r["people"] or "[]"), due=r["due"] or "", ref=json.loads(r["ref"] or "{}"),
                   flagged=bool(r["flagged"]), ambiguous=bool(r["ambiguous"]), done=bool(r["done"]),
                   confidence=float(r["confidence"]) if "confidence" in r.keys() else 0.6, id=r["id"])

    def due_date(self) -> date | None:
        if not self.due:
            return None
        try:
            return date.fromisoformat(self.due[:10])
        except ValueError:
            return None


def _vec(v: list[float]) -> bytes:
    return array("f", v).tobytes()


def _unvec(b: bytes | None) -> list[float]:
    if not b:
        return []
    a = array("f")
    a.frombytes(b)
    return list(a)


def _cos(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


_WORD = re.compile(r"[a-z0-9]{3,}")


class TimelineStore:
    def __init__(self, db, embedder: Embedder | None = None):
        self.db = db
        self.conn = db.conn
        self.embedder = embedder

    # ------------------------------------------------------------------ meta (sync cursors, last seen …)
    def meta(self, key: str, default: str = "") -> str:
        r = self.conn.execute(f"SELECT value FROM {META} WHERE key = ?", (f"timeline.{key}",)).fetchone()
        return r["value"] if r else default

    def set_meta(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute(f"INSERT INTO {META} (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                              "value = excluded.value", (f"timeline.{key}", str(value)))

    # ------------------------------------------------------------------ writing
    def add(self, items: list[Item]) -> int:
        """Insert new items (the same message + type is never stored twice). Returns how many were new."""
        new = [i for i in items if not self.conn.execute(
            "SELECT 1 FROM timeline_item WHERE source = ? AND ref_key = ? AND type = ?",
            (i.source, i.ref_key, i.type)).fetchone()]
        if not new:
            return 0
        vecs: list[list[float]] = []
        if self.embedder is not None:
            try:
                vecs = self.embedder.embed([i.summary for i in new], "doc")
            except Exception:  # never let the embedder block a sync: keyword search still works
                vecs = []
        with self.conn:
            for n, i in enumerate(new):
                self.conn.execute(
                    "INSERT OR IGNORE INTO timeline_item (source, ref_key, thread_id, thread_name, people, at, type, "
                    "due, summary, ref, flagged, ambiguous, done, confidence, embedding) VALUES "
                    "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (i.source, i.ref_key, i.thread_id, i.thread_name, json.dumps(i.people, ensure_ascii=False), i.at,
                     i.type, i.due or None, i.summary, json.dumps(i.ref, ensure_ascii=False, default=str),
                     int(i.flagged), int(i.ambiguous), int(i.done), float(i.confidence),
                     _vec(vecs[n]) if n < len(vecs) else None))
        return len(new)

    def set_type(self, item_id: int, type_: str, ambiguous: bool = False) -> None:
        with self.conn:
            self.conn.execute("UPDATE timeline_item SET type = ?, ambiguous = ? WHERE id = ?",
                              (type_, int(ambiguous), item_id))

    def judged(self, item_id: int, confidence: float, summary: str | None = None) -> None:
        """The model accepted this candidate (rejected ones are deleted)."""
        with self.conn:
            self.conn.execute("UPDATE timeline_item SET ambiguous = 0, confidence = ?, summary = COALESCE(?, summary) "
                              "WHERE id = ?", (round(float(confidence), 2), summary, item_id))

    def mark_done(self, ids: list[int]) -> int:
        if not ids:
            return 0
        with self.conn:
            cur = self.conn.execute(f"UPDATE timeline_item SET done = 1 WHERE id IN ({','.join('?' * len(ids))})",
                                    ids)
        return cur.rowcount

    def delete(self, ids: list[int]) -> int:
        """Forget items: the embedding is zeroed first (secure_delete overwrites the freed pages), then the row goes."""
        if not ids:
            return 0
        q = ",".join("?" * len(ids))
        with self.conn:
            self.conn.execute(f"UPDATE timeline_item SET embedding = zeroblob(length(embedding)), summary = '' "
                              f"WHERE id IN ({q}) AND embedding IS NOT NULL", ids)
            cur = self.conn.execute(f"DELETE FROM timeline_item WHERE id IN ({q})", ids)
        return cur.rowcount

    # ------------------------------------------------------------------ reading
    def items(self, *, types: tuple[str, ...] = (), source: str = "", thread: str = "", since: str = "",
              until: str = "", due_from: str = "", due_to: str = "", include_done: bool = False,
              include_flagged: bool = True, min_conf: float = 0.0, limit: int = 50) -> list[Item]:
        where, args = ["1 = 1"], []
        if types:
            where.append(f"type IN ({','.join('?' * len(types))})")
            args += list(types)
        else:
            where.append("type != 'note'")  # daily chat notes are read through core/awareness/notes.py
        if source:
            where.append("source = ?")
            args.append(source)
        if thread:
            where.append("(thread_name = ? OR thread_id = ?)")
            args += [thread, thread]
        if since:
            where.append("at >= ?")
            args.append(since)
        if until:
            where.append("at < ?")
            args.append(until)
        if due_from:
            where.append("due IS NOT NULL AND substr(due, 1, 10) >= ?")
            args.append(due_from)
        if due_to:
            where.append("due IS NOT NULL AND substr(due, 1, 10) <= ?")
            args.append(due_to)
        if not include_done:
            where.append("done = 0")
        if not include_flagged:
            where.append("flagged = 0")
        if min_conf:
            where.append("confidence >= ?")
            args.append(min_conf)
        rows = self.conn.execute(f"SELECT * FROM timeline_item WHERE {' AND '.join(where)} "
                                 "ORDER BY at DESC LIMIT ?", args + [limit]).fetchall()
        return [Item.from_row(r) for r in rows]

    def get(self, ids: list[int]) -> list[Item]:
        if not ids:
            return []
        rows = self.conn.execute(f"SELECT * FROM timeline_item WHERE id IN ({','.join('?' * len(ids))})",
                                 ids).fetchall()
        return [Item.from_row(r) for r in rows]

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM timeline_item").fetchone()[0]

    def search(self, query: str, *, person: str = "", limit: int = 8, **filters) -> list[Item]:
        """Best matches for `query` (meaning + shared words), optionally only from one person."""
        rows = self.conn.execute("SELECT * FROM timeline_item WHERE done = 0 AND type != 'note' AND "
                                 "(confidence >= ? OR flagged = 1) "
                                 "ORDER BY at DESC LIMIT 2000", (filters.pop("min_conf", 0.0),)).fetchall()
        if person:
            p = person.lower()
            rows = [r for r in rows if any(p in x.lower() or x.lower().split()[0] == p.split()[0]
                                           for x in json.loads(r["people"] or "[]"))]
        if filters.get("types"):
            rows = [r for r in rows if r["type"] in filters["types"]]
        qv: list[float] = []
        if self.embedder is not None and query.strip():
            try:
                qv = self.embedder.embed([query], "query")[0]
            except Exception:
                qv = []
        qw = set(_WORD.findall(query.lower()))
        scored = []
        for r in rows:
            words = set(_WORD.findall((r["summary"] or "").lower()))
            overlap = len(qw & words) / len(qw) if qw else 0.0
            score = 0.6 * _cos(qv, _unvec(r["embedding"])) + 0.4 * overlap if qv else overlap
            if not query.strip():
                score = 1.0
            if score > 0.15:
                scored.append((score, r["at"], r))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [Item.from_row(r) for _, _, r in scored[:limit]]


def iso_now(now: datetime) -> str:
    return now.isoformat(timespec="seconds")
