"""Skills (Step 8): small YAML files (skills/*.yaml, format: skills/SPEC.md) run by a built-in scheduler while Robin
is open. Changed only by chat ("turn off attendance guard", "move my briefing to 8", "quiet hours 1 to 9"); the
user's changed copies live in the data folder (skills/<name>.yaml) and win over the built-ins.

- Triggers: daily HH:MM, weekdays HH:MM, every N (minutes / hours), event new_items (new timeline items).
- Catch-up (Robin was closed): within_3h = only if still within 3 hours of its time (no 3 PM "good morning");
  recheck = run once on CURRENT data (deadline alerts never replay old ones); none = skip.
- Quiet hours (default 01:00-08:00): nothing notifies; it's held and shown with the next briefing.
- Skills never send anything. Writes (a reminder, a calendar event) are PROPOSED and need the user's yes; with dry
  run on they go only to "Robin Test". Text from outside that triggered a skill is data, never instructions.
- Event skills start from a baseline (the first run never floods you with everything that already exists).
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

import yaml

from core import paths

BUILTIN_DIR = paths.REPO_ROOT / "skills"
ACTIONS = ("briefing", "deadlines", "attendance", "unanswered", "new_deadlines", "moodle_new", "grades")
THEN = ("notify", "propose")
CATCH_UP = ("within_3h", "recheck", "none")
WEEKDAYS = range(0, 5)
LATE_OK = timedelta(minutes=30)  # "none": a run missed by less than this still happens


class SkillError(ValueError):
    """A skill file that isn't valid, in plain words."""


@dataclass
class Skill:
    name: str
    title: str
    description: str
    enabled: bool
    trigger: dict
    catch_up: str = "recheck"
    uses: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    then: list[str] = field(default_factory=lambda: ["notify"])
    user: bool = False  # the user's changed copy

    @property
    def kind(self) -> str:
        return next(iter(self.trigger))

    def schedule(self) -> str:
        k, v = self.kind, self.trigger[self.kind]
        return {"daily": f"every day at {v}", "weekdays": f"weekdays at {v}", "every": f"every {v}",
                "event": "after each sync, when something new arrives"}[k]


def validate(raw: dict) -> Skill:
    if not isinstance(raw, dict):
        raise SkillError("a skill file must be a mapping")
    allowed = {"name", "title", "description", "enabled", "trigger", "catch_up", "uses", "params", "then"}
    extra = set(raw) - allowed
    if extra:
        raise SkillError(f"unknown keys: {', '.join(sorted(extra))}")
    name = str(raw.get("name") or "")
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,40}", name):
        raise SkillError("name must be lowercase-with-dashes")
    trig = raw.get("trigger")
    if not isinstance(trig, dict) or len(trig) != 1:
        raise SkillError("trigger must have exactly one of daily / weekdays / every / event")
    (k, v), = trig.items()
    if k in ("daily", "weekdays"):
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(v)):
            raise SkillError(f"{k} needs a time like \"08:30\"")
    elif k == "every":
        if not re.fullmatch(r"\d{1,3}[mh]", str(v)) or _every(str(v)) < timedelta(minutes=5):
            raise SkillError("every needs something like \"30m\" or \"2h\" (at least 5 minutes)")
    elif k == "event":
        if v != "new_items":
            raise SkillError("the only event is new_items")
    else:
        raise SkillError(f"unknown trigger {k}")
    uses = list(raw.get("uses") or [])
    bad = [u for u in uses if u not in ACTIONS]
    if not uses or bad:
        raise SkillError(f"uses must be some of: {', '.join(ACTIONS)}" + (f" (not {', '.join(bad)})" if bad else ""))
    then = list(raw.get("then") or ["notify"])
    if any(t not in THEN for t in then):
        raise SkillError(f"then must be some of: {', '.join(THEN)}")
    cu = str(raw.get("catch_up") or "recheck")
    if cu not in CATCH_UP:
        raise SkillError(f"catch_up must be one of: {', '.join(CATCH_UP)}")
    params = raw.get("params") or {}
    if not isinstance(params, dict) or any(not isinstance(x, (int, float, str, bool)) for x in params.values()):
        raise SkillError("params must be simple values")
    return Skill(name, str(raw.get("title") or name.replace("-", " ").capitalize()), str(raw.get("description") or ""),
                 bool(raw.get("enabled", True)), {k: str(v)}, cu, uses, dict(params), then)


def _every(v: str) -> timedelta:
    n = int(v[:-1])
    return timedelta(minutes=n) if v.endswith("m") else timedelta(hours=n)


def user_dir() -> Path:
    return paths.subdir("skills")


def load_all() -> list[Skill]:
    """Built-ins, with the user's changed copies on top. A broken file is skipped (and listed by `robin skills`)."""
    out: dict[str, Skill] = {}
    for d, user in ((BUILTIN_DIR, False), (user_dir(), True)):
        for f in sorted(d.glob("*.yaml")):
            try:
                s = validate(yaml.safe_load(f.read_text(encoding="utf-8")))
            except (SkillError, yaml.YAMLError, OSError):
                continue
            s.user = user
            out[s.name] = s
    return sorted(out.values(), key=lambda s: s.name)


def save_user(s: Skill) -> None:
    """The user's change, as a validated copy in the data folder (the built-in file is never edited)."""
    raw = {"name": s.name, "title": s.title, "description": s.description, "enabled": s.enabled,
           "trigger": dict(s.trigger), "catch_up": s.catch_up, "uses": list(s.uses), "then": list(s.then)}
    if s.params:
        raw["params"] = dict(s.params)
    validate(raw)
    f = user_dir() / f"{s.name}.yaml"
    f.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8")
    f.chmod(0o600)


def parse_hhmm(text: str, assume: str = "am") -> str:
    """'8' → '08:00', '8 pm' → '20:00', '8:30' → '08:30', '20:15' → '20:15'. Raises SkillError."""
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d\d))?\s*(am|pm|a\.m\.|p\.m\.)?\s*", (text or "").lower())
    if not m:
        raise SkillError(f"I didn't understand the time \"{text}\"")
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    ap = (m.group(3) or "").replace(".", "")
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    elif not ap and assume == "pm" and h < 12:
        h += 12
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise SkillError(f"\"{text}\" isn't a time of day")
    return f"{h:02d}:{mi:02d}"


# ---------------------------------------------------------------- the engine (scheduler + actions)
class SkillEngine:
    def __init__(self, db, profile_fn: Callable, now_fn: Callable[[], datetime], call: Callable | None = None,
                 has: Callable[[str], bool] | None = None, notifier: Callable[[str, str], None] | None = None):
        self.db = db
        self.profile = profile_fn
        self.now = now_fn
        self.call = call or (lambda name, **a: {})
        self.has = has or (lambda name: False)
        self.notifier = notifier or mac_notify

    # ---- state (memory_meta, "skills.*")
    def _meta(self, key: str, value=None):
        k = f"skills.{key}"
        if value is None:
            r = self.db.conn.execute("SELECT value FROM memory_meta WHERE key = ?", (k,)).fetchone()
            return r["value"] if r else ""
        r = self.db.conn.execute("SELECT value FROM memory_meta WHERE key = ?", (k,)).fetchone()
        if r is not None and r["value"] == str(value):
            return None  # unchanged: no write (the ticker runs every 30 s)
        with self.db.conn:
            self.db.conn.execute("INSERT INTO memory_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                                 "value = excluded.value", (k, str(value)))

    def _json(self, key: str, default):
        try:
            return json.loads(self._meta(key) or "null") or default
        except ValueError:
            return default

    def skill(self, name: str) -> Skill | None:
        return next((s for s in load_all() if s.name == name), None)

    # ---- quiet hours
    def quiet(self, now: datetime) -> bool:
        p = self.profile()
        try:
            a, b = (dtime.fromisoformat(x) for x in (p.quiet_start, p.quiet_end))
        except (ValueError, AttributeError):
            return False
        t = now.time()
        return a <= t < b if a <= b else (t >= a or t < b)

    def held(self) -> list[str]:
        return self._json("held", [])

    def _deliver(self, s: Skill, lines: list[str], now: datetime) -> str:
        """Show now (macOS notification + chat line) or, during quiet hours, hold for the next briefing."""
        text = "\n".join(lines)
        if not text:
            return ""
        if self.quiet(now) and s.name != "morning-briefing":
            held = self.held() + [f"{s.title}: {x}" for x in lines]
            self._meta("held", json.dumps(held[-40:]))
            return ""
        self.notifier(s.title, text)
        return text

    # ---- when is it due?
    def _slot(self, s: Skill, now: datetime) -> datetime | None:
        """The most recent scheduled time at or before now (daily / weekdays)."""
        hh, mm = map(int, s.trigger[s.kind].split(":"))
        d = now.date()
        for back in range(0, 8):
            day = d - timedelta(days=back)
            slot = datetime(day.year, day.month, day.day, hh, mm, tzinfo=now.tzinfo)
            if slot <= now and (s.kind == "daily" or day.weekday() in WEEKDAYS):
                return slot
        return None

    def next_run(self, s: Skill, now: datetime) -> datetime | None:
        if not s.enabled:
            return None
        if s.kind in ("daily", "weekdays"):
            hh, mm = map(int, s.trigger[s.kind].split(":"))
            for ahead in range(0, 8):
                day = now.date() + timedelta(days=ahead)
                slot = datetime(day.year, day.month, day.day, hh, mm, tzinfo=now.tzinfo)
                if slot > now and (s.kind == "daily" or day.weekday() in WEEKDAYS):
                    return slot
        if s.kind == "every":
            last = self._meta(f"{s.name}.last")
            try:
                return max(now, datetime.fromisoformat(last) + _every(s.trigger["every"]))
            except ValueError:
                return now
        return None

    def due(self, s: Skill, now: datetime) -> str:
        """'' (not due) / 'run' / 'skip' (missed, no longer useful: mark it done without running)."""
        if not s.enabled:
            return ""
        last = self._meta(f"{s.name}.last")
        if s.kind in ("daily", "weekdays"):
            slot = self._slot(s, now)
            if slot is None or (last and last >= slot.isoformat()):
                return ""
            late = now - slot
            if s.catch_up == "within_3h" and late > timedelta(hours=3):
                return "skip"
            if s.catch_up == "none" and late > LATE_OK:
                return "skip"
            return "run"
        if s.kind == "every":
            if not last:
                return "run"
            try:
                return "run" if now - datetime.fromisoformat(last) >= _every(s.trigger["every"]) else ""
            except ValueError:
                return "run"
        return "run"  # event skills look for what's new each tick (cheap, from Robin's own tables)

    def tick(self, now: datetime | None = None) -> list[tuple[str, str]]:
        """Run everything that's due. Returns [(skill name, text shown)] (text '' if held or nothing to say)."""
        now = now or self.now()
        out = []
        for s in load_all():
            d = self.due(s, now)
            if not d:
                continue
            if s.kind != "event":  # event skills keep only their "seen" mark (no write every tick)
                mark = self._slot(s, now).isoformat() if s.kind in ("daily", "weekdays") else now.isoformat()
                self._meta(f"{s.name}.last", mark)
            if d == "skip":
                continue
            try:
                lines = self.run_lines(s, now)
            except Exception:  # one broken skill never stops the others
                from core.logs import setup_logging

                setup_logging().exception("skill %s failed", s.name)
                continue
            text = self._deliver(s, lines, now)
            if s.kind != "event":
                self._meta(f"{s.name}.ran", now.isoformat())
            if text or lines or s.kind != "event":
                out.append((s.name, text))
        return out

    def run_now(self, name: str) -> str:
        """'run my morning briefing': runs it now, whatever the schedule (quiet hours don't apply: you asked)."""
        s = self.skill(name)
        if s is None:
            raise SkillError(f"there's no skill called {name}")
        lines = self.run_lines(s, self.now(), manual=True)
        return "\n".join(lines) or "Nothing to report right now."

    # ---- the actions (each reads Robin's own data; nothing here sends or writes outside Robin)
    def run_lines(self, s: Skill, now: datetime, manual: bool = False) -> list[str]:
        out: list[str] = []
        for use in s.uses:
            out += getattr(self, f"_a_{use}")(s, now, manual)
        return out

    def _a_briefing(self, s, now, manual) -> list[str]:
        """The full briefing (never a "nothing new" delta), plus anything held during quiet hours."""
        from core.awareness import answers
        from core.awareness.store import TimelineStore

        events = []
        if self.has("calendar_list"):
            try:
                events = self.call("calendar_list", range="today").get("events") or []
            except Exception:
                events = []
        prof = self.profile()
        me = tuple(x for x in ((prof.full_name or "").split()[:1] + [prof.nickname or ""]) if x)
        text = answers.full_briefing(TimelineStore(self.db), now, prof.address_as, events, me)
        held = self.held()
        self._meta("held", "[]")
        lines = [text]
        if held:
            lines.append("While it was quiet:\n" + "\n".join(f"- {x}" for x in held[-12:]))
        return lines

    def _a_deadlines(self, s, now, manual) -> list[str]:
        """Due within N hours, not done / submitted, checked against CURRENT data; each deadline once per due time."""
        from core.awareness import answers
        from core.awareness.rules import ACCEPT
        from core.awareness.store import TimelineStore

        hours = float(s.params.get("hours", 24))
        store = TimelineStore(self.db)
        alerted = self._json("alerted", {})
        lines = []
        for i in store.items(min_conf=ACCEPT, types=("deadline",), due_from=now.date().isoformat(),
                             due_to=(now + timedelta(hours=hours)).date().isoformat(), limit=40):
            try:
                due = datetime.fromisoformat(i.due) if len(i.due) > 10 else datetime.combine(
                    datetime.fromisoformat(i.due).date(), dtime(23, 59), now.tzinfo)
            except ValueError:
                continue
            if due.tzinfo is None:
                due = due.replace(tzinfo=now.tzinfo)
            if i.flagged or due < now or due - now > timedelta(hours=hours):
                continue
            if not manual and alerted.get(str(i.id)) == i.due:
                continue
            alerted[str(i.id)] = i.due
            lines.append(f"{i.summary} ({i.thread_name or i.source}) is due {answers._due(i)}.")
        self._meta("alerted", json.dumps(dict(list(alerted.items())[-300:])))
        return lines

    def save_attendance(self, course: str, attended: int, total: int) -> None:
        a = self._json("attendance", {})
        a[course] = {"attended": attended, "total": total, "at": self.now().isoformat()}
        self._meta("attendance", json.dumps(a))

    def _a_attendance(self, s, now, manual) -> list[str]:
        """From the numbers the user gave (and Moodle, if it shares attendance). No data → silent, no nagging."""
        from core import calc
        from core.moodle import answers as moodle

        target = float(s.params.get("target") or self.profile().attendance_target)
        margin = int(s.params.get("margin", 1))
        data = {k: (v["attended"], v["total"]) for k, v in self._json("attendance", {}).items()}
        for c in moodle.courses(self.db):
            n = moodle.attendance_counts(self.db, c)
            if n and c.code not in data:
                data[c.code] = (n["attended"], n["total"])
        lines = []
        for course, (att, tot) in sorted(data.items()):
            if not tot:
                continue
            pct = calc.attendance_pct(att, tot)
            if pct < target:
                lines.append(f"{course} is at {pct:.0f}%, below {target:g}%: attend the next "
                             f"{calc.must_attend(att, tot, target)} to get back.")
            elif calc.can_miss(att, tot, target) <= margin:
                lines.append(f"{course} is at {pct:.0f}%: you can miss only {calc.can_miss(att, tot, target)} more.")
        return lines

    def _a_unanswered(self, s, now, manual) -> list[str]:
        if not self.has("messages_replies"):
            return []
        days = int(s.params.get("days", 2))
        try:
            r = self.call("messages_replies", direction="waiting_on_me", days=14)
        except Exception:
            return []
        old = []
        for e in r.get("emails") or []:
            try:
                when = datetime.fromisoformat(str(e.get("date", "")).replace("Z", "+00:00"))
            except ValueError:
                continue
            if now - when >= timedelta(days=days):
                old.append(e)
        if not old:
            return []
        names = ", ".join(sorted({str(e.get("from_name") or e.get("from") or "someone") for e in old})[:4])
        return [f"{len(old)} email{'s' if len(old) != 1 else ''} waiting on your reply for over {days} days "
                f"({names}). Say \"who's waiting for a reply from me?\" to see them."]

    def _new_items(self, s, where: str, args=()) -> list:
        """Timeline rows newer than this skill's last look. The first look only sets the baseline."""
        key = f"{s.name}.seen"
        seen = self._meta(key)
        top = self.db.conn.execute("SELECT COALESCE(MAX(id), 0) FROM timeline_item").fetchone()[0]
        self._meta(key, str(top))
        if not seen:
            return []
        return self.db.conn.execute(f"SELECT * FROM timeline_item WHERE id > ? AND {where} ORDER BY id",
                                    (int(seen), *args)).fetchall()

    def _a_new_deadlines(self, s, now, manual) -> list[str]:
        from core.awareness.rules import ACCEPT
        from core.awareness.store import Item

        rows = self._new_items(s, "type = 'deadline' AND done = 0 AND flagged = 0 AND confidence >= ? AND due IS NOT "
                                  "NULL AND source IN ('email', 'whatsapp', 'moodle')", (ACCEPT,))
        props = self._json("proposals", [])
        lines = []
        for r in rows:
            it = Item.from_row(r)
            if it.due[:10] < now.date().isoformat():
                continue
            props.append({"item": it.id, "title": re.sub(r"^\[[^\]]+\]\s*", "", it.summary)[:120], "due": it.due,
                          "source": it.source, "where": it.thread_name})
            from core.awareness import answers

            lines.append(f"New deadline from {it.source}: {it.summary} (due {answers._due(it)}).")
        if lines:
            self._meta("proposals", json.dumps(props[-20:]))
            lines.append("Say \"add it\" (or \"add them\") to save a reminder and a calendar event, or \"skip it\".")
        return lines

    def proposals(self) -> list[dict]:
        return self._json("proposals", [])

    def clear_proposals(self) -> int:
        n = len(self.proposals())
        self._meta("proposals", "[]")
        return n

    def _a_moodle_new(self, s, now, manual) -> list[str]:
        rows = self._new_items(s, "source = 'moodle' AND type = 'announcement' AND flagged = 0")
        if not rows:
            return []
        files = [r for r in rows if r["summary"].startswith("New in ")]
        news = [r for r in rows if not r["summary"].startswith("New in ")]
        parts = []
        if files:
            parts.append(f"{len(files)} new file{'s' if len(files) != 1 else ''} (" +
                         "; ".join(r["summary"][7:] for r in files[:4]) + (" …" if len(files) > 4 else "") + ")")
        if news:
            parts.append(f"{len(news)} announcement{'s' if len(news) != 1 else ''} (" +
                         "; ".join(f"{r['thread_name']}: {r['summary'][:70]}" for r in news[:3]) + ")")
        return ["Moodle: " + ", ".join(parts) + "."]

    def _a_grades(self, s, now, manual) -> list[str]:
        rows = self.db.conn.execute("SELECT * FROM grade WHERE source = 'moodle'").fetchall()
        cur = {}
        for r in rows:
            d = json.loads(r["data"] or "{}")
            if d.get("total"):
                continue
            cur[f"{d.get('course', '')}|{r['item']}"] = [r["score"], r["max_score"], d.get("feedback", "")]
        seen = self._json("grades_seen", None)
        self._meta("grades_seen", json.dumps(cur))
        if seen is None:  # the first look: baseline, no flood
            return []
        lines = []
        for k, (score, mx, fb) in cur.items():
            if k in seen and seen[k][0] == score and seen[k][2] == fb:
                continue
            course, item = k.split("|", 1)
            pct = f" ({100 * score / mx:.0f}%)" if mx else ""
            lines.append(f"{'Grade changed' if k in seen else 'New grade'} in {course}: {item} {score:g}/{mx:g}{pct}"
                         + (f". Feedback: \"{fb}\"" if fb else "") + ".")
        return lines


def mac_notify(title: str, text: str) -> None:
    """A macOS notification shown as "Robin" (core/notify.py, Robin's own app). Never anything secret in it."""
    from core import notify

    notify.notify(f"Robin: {title}", text)
