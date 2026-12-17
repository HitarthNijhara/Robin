"""The memory store: facts in `memory_fact` (SQLite, Robin's private data folder) + their embeddings in a
sqlite-vec index (`memory_vec`, same database file). Nothing here touches the network except the local
embedding model.

Each memory: text, kind (fact / preference / plan / date / person / decision), optional linked entity
(e.g. a person row), source ('user' = you said "remember…", 'captured' = noted from conversation),
created / updated / last used, and a real date (event_date) when the text mentions one.
"""

import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date

import sqlite_vec

from core.logs import get_logger
from core.security.untrusted import wrap_untrusted
from memory import dates
from memory.embed import EmbedError, Embedder, KeywordEmbedder
from memory.safety import refuse_reason

log = get_logger("robin.memory")

KINDS = ("fact", "preference", "plan", "date", "person", "decision")
MAX_TEXT = 300
CONTEXT_K = 3  # memories pulled into a prompt, at most

_DECISION = re.compile(r"\b(decided|decision|chose|chosen|going with|settled on|will no longer|quit|dropp(?:ed|ing))\b", re.I)
_PREFERENCE = re.compile(r"\b(prefers?|like|likes|love|loves|enjoy|enjoys|hate|hates|dislike|dislikes|favou?rite|"
                         r"rather|can't stand|usually|always|never)\b", re.I)
_EVENT = re.compile(r"\b(exam|test|quiz|birthday|anniversary|deadline|due|appointment|interview|end-?sem|mid-?sem|"
                    r"viva|presentation|submission|match|wedding|flight|lab|class|lecture)\b", re.I)
_PLAN = re.compile(r"\b(plan|plans|planning|going to|will|want to|wants to|intend|trip|goal|aim)\b", re.I)
RELATIONS = (r"sister|brother|mom|mum|mother|dad|father|parents?|friend|best friend|girlfriend|boyfriend|partner|"
             r"wife|husband|roommate|room-mate|cousin|aunt|uncle|grandma|grandmother|grandpa|grandfather|professor|"
             r"prof|teacher|mentor|tutor|boss|manager|classmate|ta")
_PERSON = re.compile(rf"\b(?:my|our) (?:{RELATIONS})\b|\bprofessor [A-Z]|\b(?:{RELATIONS}) (?:is )?(?:called|named) ",
                     re.I)
_NAMED_RELATION = re.compile(
    rf"\bmy (?P<role>{RELATIONS})(?:'s)?(?: is)?(?: called| named)? (?P<name>[A-Z][a-z]+)\b"
    rf"|\b(?P<name2>[A-Z][a-z]+) is my (?P<role2>{RELATIONS})\b")
_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "is", "are", "my", "on", "at", "of", "to", "in", "and", "i", "me", "it", "what", "when",
         "do", "does", "for", "that", "this", "with", "you", "your", "about", "have", "has", "was", "be", "s"}


def classify(text: str, has_date: bool) -> str:
    if _DECISION.search(text):
        return "decision"
    if _PREFERENCE.search(text):
        return "preference"
    if has_date and _PLAN.search(text) and not _EVENT.search(text):
        return "plan"
    if has_date:
        return "date"
    if _PLAN.search(text):
        return "plan"
    if _PERSON.search(text):
        return "person"
    return "fact"


def clean(text: str) -> str:
    text = re.sub(r"\s+", " ", str(text)).strip().strip("\"'")
    text = re.sub(r"^(?:please )?(?:remember|note|keep in mind)(?: that)?[\s:,]+", "", text, flags=re.I)
    return text.rstrip(" .!")[:MAX_TEXT]


def readable(text: str) -> str:
    """'my bio end-sem is on Jan 10' → 'bio end-sem on Jan 10' (for short confirmations)."""
    t = re.sub(r"^(?:my|that)\s+", "", text.strip(), flags=re.I)
    t = re.sub(r"\b(?:is|are) on\b", "on", t, flags=re.I)
    t = re.sub(r"^i\b", "you", t, flags=re.I)
    t = re.sub(r"\bI'm\b", "you're", t)
    t = re.sub(r"\bI am\b", "you are", t)
    t = re.sub(r"\bI\b", "you", t)
    t = re.sub(r"\bmy\b", "your", t, flags=re.I)
    return t


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


def _subject_words(text: str) -> set[str]:
    """Content words without the date or numbers: what the memory is ABOUT."""
    dm = dates.find_date(text)
    if dm:
        text = text[:dm.start] + " " + text[dm.end:]
    return {w for w in _words(text) if not w.isdigit() and w not in dates.MONTHS and w not in ("exam", "prefers",
                                                                                                 "prefer")}


def _same_subject(a: str, b: str) -> bool:
    """'bio end-sem … Jan 10' vs 'bio end-sem exam … 10 January' → same; 'bio end-sem' vs 'bio mid-sem' → not."""
    wa, wb = _subject_words(a), _subject_words(b)
    if not wa or not wb:
        return False
    return len(wa & wb) / len(wa | wb) >= 0.6


@dataclass
class Memory:
    id: int
    text: str
    kind: str
    event_date: date | None
    source: str
    created_at: str
    updated_at: str
    last_used: str | None
    entity_type: str | None = None
    entity_id: int | None = None

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> "Memory":
        return cls(r["id"], r["text"], r["kind"] or "fact",
                   date.fromisoformat(r["event_date"]) if r["event_date"] else None, r["source"] or "user",
                   r["created_at"], r["updated_at"], r["last_used"], r["entity_type"], r["entity_id"])

    def describe(self, today: date | None = None) -> str:
        when = f" (date: {dates.fmt(self.event_date, today)})" if self.event_date else ""
        return f"{self.text}{when}"


@dataclass
class AddResult:
    status: str  # saved | duplicate | updated | refused
    memory: Memory | None = None
    reason: str = ""  # why it was refused
    old_text: str = ""  # for "updated": what it said before


class MemoryStore:
    def __init__(self, db, embedder: Embedder | None = None, note: str = ""):
        self.db = db
        self.conn: sqlite3.Connection = db.conn
        self.embedder = embedder or KeywordEmbedder()
        self.note = note  # e.g. "keyword mode: run ollama pull …" (shown once by the chat)
        self.last_touched: int | None = None  # the memory this conversation last saved/used ("forget that")
        self._lock = threading.RLock()
        self._ready = False
        self.conn.enable_load_extension(True)
        sqlite_vec.load(self.conn)
        self.conn.enable_load_extension(False)

    # ------------------------------------------------------------------ index
    def _meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM memory_meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _set_meta(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO memory_meta (key, value) VALUES (?, ?)", (key, value))

    def _ensure_ready(self) -> None:
        """Create the vector index for the current embedder; (re-)embed memories that have no vector yet
        (old notes from before Step 3, or everything after the embedding model changed)."""
        if self._ready:
            return
        with self._lock, self.conn:
            dim = len(self.embedder.embed(["dimension check"], "doc")[0])
            exists = self.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'memory_vec'").fetchone()
            if exists and (self._meta("embedder") != self.embedder.name or self._meta("dim") != str(dim)):
                self.conn.execute("DROP TABLE memory_vec")
                exists = None
            if not exists:
                self.conn.execute(
                    f"CREATE VIRTUAL TABLE memory_vec USING vec0(embedding float[{dim}] distance_metric=cosine)")
                self._set_meta("embedder", self.embedder.name)
                self._set_meta("dim", str(dim))
            missing = self.conn.execute(
                "SELECT id, text FROM memory_fact WHERE id NOT IN (SELECT rowid FROM memory_vec)").fetchall()
            if missing:
                vecs = self.embedder.embed([r["text"] for r in missing], "doc")
                for r, v in zip(missing, vecs):
                    self.conn.execute("INSERT INTO memory_vec (rowid, embedding) VALUES (?, ?)",
                                      (r["id"], sqlite_vec.serialize_float32(v)))
                log.info("memory: embedded %d memories", len(missing))
            self._ready = True

    def warm_up(self) -> None:
        """Load the embedding model + index in the background at start (best effort)."""
        try:
            self._ensure_ready()
        except Exception:  # shows up on first real use instead
            pass

    def _vector_hits(self, text: str, k: int, kind: str = "query") -> list[tuple[int, float]]:
        self._ensure_ready()
        n = self.count()
        if not n:
            return []
        v = self.embedder.embed([text], kind)[0]
        rows = self.conn.execute(
            "SELECT rowid, distance FROM memory_vec WHERE embedding MATCH ? AND k = ?",
            (sqlite_vec.serialize_float32(v), min(k, n)),
        ).fetchall()
        return [(r[0], 1.0 - r[1]) for r in rows]

    # ------------------------------------------------------------------ reading
    def get(self, mid: int) -> Memory | None:
        r = self.conn.execute("SELECT * FROM memory_fact WHERE id = ?", (mid,)).fetchone()
        return Memory.from_row(r) if r else None

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM memory_fact").fetchone()[0]

    def all(self) -> list[Memory]:
        return [Memory.from_row(r) for r in self.conn.execute("SELECT * FROM memory_fact ORDER BY id")]

    def search(self, query: str, k: int = CONTEXT_K, min_similarity: float | None = None) -> list[tuple[Memory, float]]:
        """Most relevant memories first: meaning (embeddings) + a small bonus for shared words."""
        floor = self.embedder.min_similarity if min_similarity is None else min_similarity
        with self._lock:
            try:
                hits = self._vector_hits(query, max(k * 3, 8))
            except EmbedError as e:
                log.warning("memory search without embeddings: %s", e)
                hits = [(m.id, 0.0) for m in self.all()]
        qwords = _words(query)
        scored = []
        for mid, sim in hits:
            m = self.get(mid)
            if m is None:
                continue
            overlap = len(qwords & _words(m.text)) / (len(qwords) or 1)
            score = sim + 0.15 * overlap
            if score >= floor:
                scored.append((m, score))
        scored.sort(key=lambda x: -x[1])
        return scored[:k]

    def upcoming(self, start: date, end: date) -> list[Memory]:
        rows = self.conn.execute(
            "SELECT * FROM memory_fact WHERE event_date BETWEEN ? AND ? ORDER BY event_date",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        return [Memory.from_row(r) for r in rows]

    def next_dated(self, after: date, limit: int = 2) -> list[Memory]:
        rows = self.conn.execute(
            "SELECT * FROM memory_fact WHERE event_date > ? ORDER BY event_date LIMIT ?", (after.isoformat(), limit)
        ).fetchall()
        return [Memory.from_row(r) for r in rows]

    def find(self, match: str) -> Memory | None:
        """The memory a user means by some words ('bio exam'): best meaning match, else plain text match."""
        match = match.strip()
        if not match:
            return None
        hits = self.search(match, k=1)
        if hits:
            return hits[0][0]
        r = self.conn.execute("SELECT * FROM memory_fact WHERE text LIKE ? ORDER BY id DESC LIMIT 1",
                              (f"%{match}%",)).fetchone()
        return Memory.from_row(r) if r else None

    def latest(self) -> Memory | None:
        r = self.conn.execute("SELECT * FROM memory_fact ORDER BY updated_at DESC, id DESC LIMIT 1").fetchone()
        return Memory.from_row(r) if r else None

    def touched(self) -> Memory | None:
        """What 'that' refers to: the memory this conversation last saved or used, else the newest one."""
        m = self.get(self.last_touched) if self.last_touched else None
        return m or self.latest()

    def mark_used(self, ids: list[int]) -> None:
        if not ids:
            return
        with self._lock, self.conn:
            self.conn.executemany("UPDATE memory_fact SET last_used = datetime('now','localtime') WHERE id = ?",
                                  [(i,) for i in ids])

    # ------------------------------------------------------------------ prompt context
    def context_for(self, message: str, today: date | None = None) -> tuple[str, list[int]]:
        """The few memories relevant to this message, formatted for the END of the prompt (wrapped as data).
        Returns ("", []) when nothing is relevant."""
        today = today or date.today()
        if not self.count():
            return "", []
        picked: dict[int, Memory] = {}
        window = dates.period_window(message, today)
        hits = self.search(message)
        for m, score in hits:
            # only memories nearly as relevant as the best one; for "this week"-type questions the dated
            # memories in that span matter, so other matches must be strong
            if score >= hits[0][1] - 0.12 and (not window or score >= 0.7):
                picked[m.id] = m
        extra = ""
        if window:
            start, end, label = window
            in_window = self.upcoming(start, end)
            for m in in_window[:5]:
                picked.setdefault(m.id, m)
            if not in_window:
                nxt = self.next_dated(end)
                for m in nxt:
                    picked.setdefault(m.id, m)
                extra = f"Nothing saved is dated {label}." + (" Next after that is listed below." if nxt else "")
        if not picked:
            return "", []
        ids = list(picked)
        lines = "\n".join(f"- {m.describe(today)}" for m in picked.values())
        body = (extra + "\n" if extra else "") + lines
        self.mark_used(ids)
        self.last_touched = ids[0]
        return wrap_untrusted("memory", body), ids

    # ------------------------------------------------------------------ writing
    def add(self, text: str, source: str = "user", today: date | None = None) -> AddResult:
        text = clean(text)
        if len(text) < 3:
            return AddResult("refused", reason="there's nothing to remember")
        why = refuse_reason(text)
        if why:
            return AddResult("refused", reason=why)
        today = today or date.today()
        dm = dates.find_date(text, today)
        with self._lock:
            dup = self._near_duplicate(text)
            if dup is not None:
                if dm and dup.event_date and dm.date != dup.event_date:
                    old = dup.text
                    m = self.update(dup.id, text, today)  # same thing, new date: a correction
                    return AddResult("updated", m, old_text=old)
                self.mark_used([dup.id])
                self.last_touched = dup.id
                return AddResult("duplicate", dup)
            entity = self._link_person(text)
            vec = self.embedder.embed([text], "doc")[0]
            self._ensure_ready()
            with self.conn:
                cur = self.conn.execute(
                    "INSERT INTO memory_fact (text, kind, event_date, source, entity_type, entity_id)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (text, classify(text, dm is not None), dm.date.isoformat() if dm else None, source,
                     "person" if entity else None, entity),
                )
                self.conn.execute("INSERT INTO memory_vec (rowid, embedding) VALUES (?, ?)",
                                  (cur.lastrowid, sqlite_vec.serialize_float32(vec)))
            self.last_touched = cur.lastrowid
            return AddResult("saved", self.get(cur.lastrowid))

    def _near_duplicate(self, text: str) -> Memory | None:
        norm = " ".join(_WORD.findall(text.lower()))
        for m in self.all():
            if " ".join(_WORD.findall(m.text.lower())) == norm:
                return m
        try:
            hits = self._vector_hits(text, 1, kind="doc")
        except EmbedError:
            return None
        if hits and hits[0][1] >= self.embedder.duplicate_similarity:
            m = self.get(hits[0][0])
            if m and _same_subject(text, m.text):
                return m
        return None

    def _link_person(self, text: str) -> int | None:
        m = _NAMED_RELATION.search(text)
        if not m:
            return None
        name = m.group("name") or m.group("name2")
        role = (m.group("role") or m.group("role2") or "").lower()
        row = self.conn.execute("SELECT id FROM person WHERE lower(name) = lower(?)", (name,)).fetchone()
        if row:
            return row[0]
        with self.conn:
            cur = self.conn.execute("INSERT INTO person (name, role, source) VALUES (?, ?, 'memory')", (name, role))
        return cur.lastrowid

    def update(self, mid: int, new_text: str, today: date | None = None) -> Memory | None:
        new_text = clean(new_text)
        if refuse_reason(new_text) or len(new_text) < 3:
            return None
        today = today or date.today()
        dm = dates.find_date(new_text, today)
        vec = self.embedder.embed([new_text], "doc")[0]
        with self._lock:
            self._ensure_ready()
            with self.conn:
                self.conn.execute(
                    "UPDATE memory_fact SET text = ?, kind = ?, event_date = ?, updated_at = datetime('now','localtime')"
                    " WHERE id = ?",
                    (new_text, classify(new_text, dm is not None), dm.date.isoformat() if dm else None, mid),
                )
                self.conn.execute("UPDATE memory_vec SET embedding = ? WHERE rowid = ?",
                                  (sqlite_vec.serialize_float32(vec), mid))
        self.last_touched = mid
        return self.get(mid)

    def with_new_date(self, m: Memory, new: dates.DateMatch, today: date | None = None) -> str:
        """The memory's text with its date swapped for the corrected one ('… Jan 10' → '… Jan 12')."""
        old = dates.find_date(m.text, today or date.today())
        if old:
            return m.text[:old.start] + new.raw + m.text[old.end:]
        return f"{m.text} (on {new.raw})"

    def forget(self, mid: int) -> Memory | None:
        """Delete one memory: its text AND its embedding (vector overwritten with zeros, then deleted)."""
        m = self.get(mid)
        if m is None:
            return None
        with self._lock:
            self._ensure_ready()
            with self.conn:
                row = self.conn.execute("SELECT embedding FROM memory_vec WHERE rowid = ?", (mid,)).fetchone()
                if row is not None:
                    zeros = sqlite_vec.serialize_float32([0.0] * (len(row[0]) // 4))
                    self.conn.execute("UPDATE memory_vec SET embedding = ? WHERE rowid = ?", (zeros, mid))
                    self.conn.execute("DELETE FROM memory_vec WHERE rowid = ?", (mid,))
                self.conn.execute("DELETE FROM memory_fact WHERE id = ?", (mid,))
        if self.last_touched == mid:
            self.last_touched = None
        return m

    def forget_all(self) -> int:
        """Delete every memory, text and embeddings, and compact the database file so nothing lingers."""
        with self._lock:
            n = self.count()
            with self.conn:
                self.conn.execute("DELETE FROM memory_fact")
                self.conn.execute("DROP TABLE IF EXISTS memory_vec")
                self.conn.execute("DELETE FROM memory_meta")
            self.conn.execute("VACUUM")
            self._ready = False
            self.last_touched = None
        return n
