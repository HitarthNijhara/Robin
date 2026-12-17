"""The generic tracker engine (Step 8): "make me an internship tracker (company, role, status, deadline)".

No new tables: a tracker's definition (name + fields) is kept in memory_meta ("skills.trackers"); its items are rows in
the shared `task` table (source 'tracker', data = {"tracker": name, "fields": {...}}). Everything by chat; removing an
item needs the full word yes (core/actions/confirm.strict_yes, done by the chat).
"""

import json
import re

DEFAULT_FIELDS = ["status", "notes"]
# sensible fields by kind of tracker (proposed, shown, and only created after the user's yes)
SUGGESTED = {
    "internship": ["company", "role", "domain", "location", "stipend", "deadline", "link", "referral", "status"],
    "job": ["company", "role", "location", "salary", "deadline", "link", "referral", "status"],
    "application": ["organisation", "program", "deadline", "documents", "link", "status"],
    "scholarship": ["name", "amount", "eligibility", "deadline", "documents", "link", "status"],
    "hackathon": ["name", "dates", "team", "theme", "prize", "deadline", "link", "status"],
    "competition": ["name", "dates", "team", "deadline", "link", "status"],
    "book": ["title", "author", "genre", "started", "finished", "rating", "status"],
    "reading": ["title", "author", "started", "finished", "notes", "status"],
    "habit": ["habit", "frequency", "streak", "last done", "status"],
    "gym": ["exercise", "sets", "reps", "weight", "date", "status"],
    "anime": ["title", "episodes watched", "total episodes", "rating", "status"],
    "expense": ["item", "amount", "category", "date", "status"],
    "project": ["project", "goal", "next step", "deadline", "link", "status"],
}
# words that mean "this was an instruction, not a field name"
_INSTRUCTION = {"it", "me", "my", "about", "everything", "acc", "according", "accordingly", "tweak", "interest",
                "interests", "yk", "you", "know", "make", "based", "whatever", "stuff", "etc", "something", "anything",
                "relevant", "useful", "best", "good", "think", "want", "like", "please", "pls", "plz", "accordin"}


def fields_ok(fields: list[str]) -> bool:
    """Real column names (short nouns), not an instruction like "tweak it acc to my interest"."""
    if not fields:
        return False
    for f in fields:
        words = f.lower().split()
        if not words or len(words) > 3 or any(w in _INSTRUCTION for w in words):
            return False
    return True


def suggest_fields(name: str) -> list[str]:
    n = _norm(name)
    for key, fields in SUGGESTED.items():
        if key in n:
            return list(fields)
    return ["item", "deadline", "link", "notes", "status"]


class TrackerError(ValueError):
    pass


def _norm(name: str) -> str:
    n = re.sub(r"(?i)\b(?:my|the|a|an)\b", " ", name or "")
    return " ".join(re.sub(r"[^\w -]", " ", n).lower().split())


class Trackers:
    def __init__(self, db):
        self.db = db

    def _all(self) -> dict:
        r = self.db.conn.execute("SELECT value FROM memory_meta WHERE key = 'skills.trackers'").fetchone()
        try:
            return json.loads(r["value"]) if r else {}
        except ValueError:
            return {}

    def _save(self, d: dict) -> None:
        with self.db.conn:
            self.db.conn.execute("INSERT INTO memory_meta (key, value) VALUES ('skills.trackers', ?) ON CONFLICT(key) "
                                 "DO UPDATE SET value = excluded.value", (json.dumps(d),))

    def names(self) -> list[str]:
        return sorted(self._all())

    def find(self, name: str) -> str | None:
        """'internship' / 'my internship tracker' / 'intership' (a typo) → the tracker's name."""
        import difflib

        n = re.sub(r"\s*\btrackers?\b\s*", " ", _norm(name)).strip()
        trackers = self._all()
        if n in trackers:
            return n
        hits = [t for t in trackers if t.startswith(n) or n.startswith(t) or (len(n) >= 4 and n in t)]
        if len(hits) == 1:
            return hits[0]
        close = difflib.get_close_matches(n, list(trackers), n=2, cutoff=0.8)
        return close[0] if len(close) == 1 else None

    def create(self, name: str, fields: list[str] | None = None) -> str:
        n = re.sub(r"\s*\btrackers?\b\s*", " ", _norm(name)).strip()
        if not n:
            raise TrackerError("what should the tracker be called?")
        d = self._all()
        if n in d:
            raise TrackerError(f"you already have a {n} tracker")
        f = [x.strip().lower() for x in (fields or []) if x.strip()] or list(DEFAULT_FIELDS)
        if "status" not in f:
            f.append("status")
        d[n] = {"fields": f}
        self._save(d)
        return n

    def fields(self, name: str) -> list[str]:
        return self._all().get(name, {}).get("fields", list(DEFAULT_FIELDS))

    def parse(self, name: str, text: str) -> tuple[str, str, dict]:
        """(tracker, title, fields) from 'Google SWE intern, deadline 20 Jan' (nothing saved)."""
        t = self.find(name)
        if t is None:
            raise TrackerError(f"there's no {_norm(name)} tracker. Say \"make me a {_norm(name)} tracker\" first")
        fields = self.fields(t)
        vals = {}
        rest = text
        for f in fields:
            m = re.search(rf"(?i)(?:,\s*|\b)(?:{re.escape(f)})\s*(?:[:=]|is)?\s*([^,;]+)", rest)
            if m and m.start() > 0:
                vals[f] = m.group(1).strip()
                rest = rest[:m.start()] + rest[m.end():]
        return t, rest.strip(" ,;"), vals

    def similar(self, name: str, title: str) -> dict | None:
        """An existing row that's very likely the same thing ('Google SWE intern' vs 'google swe internship')."""
        import difflib

        want = _norm(title)
        best, top = None, 0.0
        for it in self.items(name):
            have = _norm(it["title"])
            score = difflib.SequenceMatcher(None, want, have).ratio()
            w, h = set(want.split()), set(have.split())
            if w and h and (w <= h or h <= w):
                score = max(score, 0.9)
            if score > top:
                best, top = it, score
        return best if top >= 0.8 else None

    def add(self, name: str, text: str) -> dict:
        """'Google SWE intern, deadline 20 Jan' → title + any 'field: value' / 'field value' pairs the tracker has."""
        t = self.find(name)
        if t is None:
            raise TrackerError(f"there's no {_norm(name)} tracker. Say \"make me a {_norm(name)} tracker\" first")
        fields = self.fields(t)
        vals = {}
        rest = text
        for f in fields:
            m = re.search(rf"(?i)(?:,\s*|\b)(?:{re.escape(f)})\s*(?:[:=]|is)?\s*([^,;]+)", rest)
            if m and m.start() > 0:
                vals[f] = m.group(1).strip()
                rest = rest[:m.start()] + rest[m.end():]
        title = rest.strip(" ,;")
        vals.setdefault("status", "open")
        with self.db.conn:
            cur = self.db.conn.execute("INSERT INTO task (title, status, data, source) VALUES (?, ?, ?, 'tracker')",
                                       (title, vals["status"], json.dumps({"tracker": t, "fields": vals})))
        return {"id": cur.lastrowid, "title": title, "fields": vals, "tracker": t}

    def items(self, name: str) -> list[dict]:
        t = self.find(name)
        if t is None:
            raise TrackerError(f"there's no {_norm(name)} tracker")
        rows = self.db.conn.execute("SELECT * FROM task WHERE source = 'tracker' AND json_extract(data, '$.tracker') = "
                                    "? ORDER BY id", (t,)).fetchall()
        return [{"id": r["id"], "title": r["title"], "status": r["status"],
                 "fields": json.loads(r["data"]).get("fields", {})} for r in rows]

    def _item(self, name: str, said: str) -> dict:
        items = self.items(name)
        s = said.strip().lower()
        hits = [i for i in items if i["title"].lower() == s] or [i for i in items if s in i["title"].lower()]
        if len(hits) != 1:
            raise TrackerError(f"I can't tell which item you mean by \"{said}\"" if hits else
                               f"there's no \"{said}\" in your {self.find(name)} tracker")
        return hits[0]

    def update(self, name: str, said: str, field: str, value: str) -> dict:
        it = self._item(name, said)
        it["fields"][field.lower()] = value
        status = it["fields"].get("status", it["status"])
        with self.db.conn:
            self.db.conn.execute("UPDATE task SET status = ?, data = ?, updated_at = datetime('now', 'localtime') "
                                 "WHERE id = ?", (status, json.dumps({"tracker": self.find(name),
                                                                       "fields": it["fields"]}), it["id"]))
        return {**it, "status": status}

    def remove(self, name: str, said: str) -> dict:
        it = self._item(name, said)
        with self.db.conn:
            self.db.conn.execute("DELETE FROM task WHERE id = ?", (it["id"],))
        return it

    def show(self, name: str) -> str:
        t = self.find(name)
        items = self.items(name)
        if not items:
            return f"Your {t} tracker is empty. Say \"add <item> to my {t} tracker\"."
        lines = [f"{t.capitalize()} tracker ({len(items)}):"]
        for i in items:
            extra = ", ".join(f"{k} {v}" for k, v in i["fields"].items() if k != "status" and v)
            lines.append(f"- {i['title']} · {i['status']}" + (f" · {extra}" if extra else ""))
        return "\n".join(lines)
