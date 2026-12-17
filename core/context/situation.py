"""Life context: a small "situation" note derived from Robin's own data (never guessed), used by the briefing and the
model's context card. E.g. the term's courses have ended and a college mail says "hope you reached home safely" → on
break at home; exams ahead; the next term's start; and the clock itself (at 3 AM no cheerful "Good morning").

Cached in memory_meta "context.situation" (refreshed at most every 30 min); it's only ever built from the course
table and timeline items (outside words are matched, never followed).
"""

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

HOME = re.compile(r"(?i)\b(?:reached (?:your |their )?homes? safely|safe journey home|have a (?:safe|happy|great) "
                  r"(?:break|vacation|holidays?)|(?:winter|summer|semester|mid-?sem(?:ester)?) (?:break|vacation|"
                  r"holidays?)|(?:hostel|campus) (?:will be )?(?:closed|vacated?)|vacate (?:the |your )?(?:hostel|rooms?))")
EXAMS = re.compile(r"(?i)\b(?:end-?sem(?:ester)?|mid-?sem(?:ester)?|final|quiz)?\s*exams?\b|\bexamination")


@dataclass
class Situation:
    on_break: bool = False
    at_home: bool = False
    term_ended: date | None = None
    next_term: date | None = None
    exams: list[tuple[date, str]] = field(default_factory=list)
    night: bool = False
    hour: int = 12
    why: list[str] = field(default_factory=list)

    def sentence(self) -> str:
        bits = []
        if self.on_break:
            where = " at home" if self.at_home else ""
            when = f" (the term's courses ended {self.term_ended.strftime('%a %-d %b')})" if self.term_ended else ""
            nxt = f"; the next term starts {self.next_term.strftime('%a %-d %b')}" if self.next_term else ""
            bits.append(f"The user is on break{where}{when}{nxt}.")
        if self.exams:
            d, what = self.exams[0]
            bits.append(f"Next exam: {what} on {d.strftime('%a %-d %b')}.")
        if self.night:
            bits.append(f"It's the middle of the night ({self.hour}:00 hours): don't say good morning.")
        return " ".join(bits)


def _dt(text: str) -> date | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).date()
    except (TypeError, ValueError):
        return None


def build(db, now: datetime) -> Situation:
    s = Situation(night=0 <= now.hour < 5, hour=now.hour)
    today = now.date()
    rows = db.conn.execute("SELECT name, data FROM course WHERE source = 'moodle'").fetchall()
    ends, starts = [], []
    for r in rows:
        d = json.loads(r["data"] or "{}")
        e, st = _dt(d.get("end", "")), _dt(d.get("start", ""))
        if st and st > today:
            starts.append(st)
        elif e:
            ends.append(e)
    if ends and all(e < today for e in ends):
        s.term_ended = max(ends)
        s.on_break = True
        s.why.append("every current course has ended")
    if starts:
        s.next_term = min(starts)
        if s.term_ended or not ends:
            s.on_break = True
    since = (now - timedelta(days=21)).isoformat()
    try:
        items = db.conn.execute("SELECT summary, source, at, due, done FROM timeline_item WHERE at >= ? ORDER BY at "
                                "DESC LIMIT 400", (since,)).fetchall()
    except Exception:
        items = []
    if any(HOME.search(i["summary"] or "") for i in items if i["source"] in ("email", "moodle")):
        s.at_home = True
        s.on_break = True
        s.why.append("a college message about going home / the break")
    for i in items:
        due = _dt(i["due"] or "")
        if due and due >= today and not i["done"] and EXAMS.search(i["summary"] or ""):
            s.exams.append((due, re.sub(r"\s+", " ", i["summary"])[:60]))
    s.exams.sort()
    return s


def note(db, now: datetime) -> str:
    """The cached one-line note (rebuilt every 30 min; the clock part always fresh)."""
    key = "context.situation"
    try:
        r = db.conn.execute("SELECT value FROM memory_meta WHERE key = ?", (key,)).fetchone()
        cached = json.loads(r["value"]) if r else {}
    except Exception:
        cached = {}
    fresh = cached.get("at") and now - datetime.fromisoformat(cached["at"]) < timedelta(minutes=30)
    if fresh and cached.get("day") == now.date().isoformat() and bool(cached.get("night")) == (0 <= now.hour < 5):
        return cached.get("text", "")
    text = build(db, now).sentence()
    try:
        with db.conn:
            db.conn.execute("INSERT INTO memory_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = "
                            "excluded.value", (key, json.dumps({"at": now.isoformat(), "day": now.date().isoformat(),
                                                                "night": 0 <= now.hour < 5, "text": text})))
    except Exception:
        pass
    return text
