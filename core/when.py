"""Natural times → real datetimes in the user's time zone: "tomorrow at 5", "next Monday morning", "in 2 hours",
"this Friday evening", "30 minutes before tomorrow at 5 pm", ranges like "Thursday afternoon" / "this week".

The model passes times exactly as the user said them; this code (not the model) works out the date, so
date maths can't be hallucinated. Ambiguous hours ("at 5") get the sensible reading and say so in `assumed`
("5 PM"), which Robin repeats in its confirmation.
"""

import os
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from memory import dates


def local_tz() -> ZoneInfo:
    """ROBIN_TIMEZONE if set, else the Mac's own time zone (/etc/localtime), else UTC."""
    name = os.environ.get("ROBIN_TIMEZONE", "").strip()
    if not name:
        try:
            link = os.readlink("/etc/localtime")
            name = link.split("zoneinfo/", 1)[1] if "zoneinfo/" in link else ""
        except OSError:
            name = ""
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def now_local(tz: ZoneInfo | None = None) -> datetime:
    return datetime.now(tz or local_tz())


# Parts of the day: (default start for an event, range for "am I free … afternoon")
PARTS = {
    "morning": (time(9, 0), time(8, 0), time(12, 0)),
    "afternoon": (time(14, 0), time(12, 0), time(17, 0)),
    "evening": (time(18, 0), time(17, 0), time(21, 0)),
    "tonight": (time(20, 0), time(18, 0), time(23, 0)),
    "night": (time(20, 0), time(18, 0), time(23, 0)),
    "lunch": (time(13, 0), time(12, 0), time(14, 0)),
    "noon": (time(12, 0), time(12, 0), time(13, 0)),
    "midday": (time(12, 0), time(12, 0), time(13, 0)),
    "midnight": (time(0, 0), time(0, 0), time(1, 0)),
}
_PART = re.compile(r"\b(" + "|".join(PARTS) + r")\b", re.I)
_MORNING_WORDS = re.compile(r"\b(?:gym|run|jog|workout|breakfast|walk|yoga|class|lecture|lab|commute)\b", re.I)
_EVENING_WORDS = re.compile(r"\b(?:dinner|party|movie|drinks|night|evening|concert|match|date)\b", re.I)
_TIME = re.compile(
    r"(?:\b(?P<at>at|by|from|around|@)\s*)?\b(?P<h>[01]?\d|2[0-3])(?:[:.](?P<m>[0-5]\d))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)?(?![\w/])",
    re.I,
)
_IN = re.compile(r"\bin\s+(?P<n>\d+(?:\.\d+)?|an?|one|two|three|half an?)\s*(?P<u>minutes?|mins?|hours?|hrs?|days?|weeks?)\b",
                 re.I)
_BEFORE = re.compile(r"^\s*(?P<n>\d+|an?|one|two)\s*(?P<u>minutes?|mins?|hours?|hrs?)\s+(?:before|earlier than)\s+(?P<rest>.+)$",
                     re.I)
_WORDNUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "half an": 0.5, "half a": 0.5}


@dataclass
class When:
    start: datetime  # aware, in the user's time zone
    has_time: bool  # False = only a day was given (all-day / date-only)
    assumed: str = ""  # e.g. "5 PM" when "at 5" was ambiguous: say it in the confirmation

    def say(self) -> str:
        """'Wednesday 16 December at 5:00 PM' (for confirmations)."""
        day = f"{self.start.strftime('%A')} {self.start.day} {self.start.strftime('%B')}"
        if not self.has_time:
            return day
        return f"{day} at {fmt_time(self.start)}"


def fmt_time(dt: datetime | time) -> str:
    h = dt.hour % 12 or 12
    return f"{h}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def _num(raw: str) -> float:
    raw = raw.lower().strip()
    return float(raw) if raw[0].isdigit() else _WORDNUM.get(raw, 1)


def _delta(n: float, unit: str) -> timedelta:
    u = unit.lower()
    if u.startswith(("min",)):
        return timedelta(minutes=n)
    if u.startswith(("hour", "hr")):
        return timedelta(hours=n)
    if u.startswith("day"):
        return timedelta(days=n)
    return timedelta(weeks=n)


def _find_time(text: str, skip: tuple[int, int] | None) -> re.Match | None:
    """A clock time in the text: needs am/pm, minutes, or a word like 'at' (so 'Jan 10' isn't 10 o'clock)."""
    for m in _TIME.finditer(text):
        if skip and m.start("h") < skip[1] and m.end("h") > skip[0]:
            continue  # part of the date ("Jan 10", "10/1")
        if m.group("ap") or m.group("m") or m.group("at"):
            return m
    return None


def parse(text: str, now: datetime | None = None, context: str = "") -> When | None:
    """When does `text` mean? None if there's no time or day in it. `context` = what it's for ("study session")."""
    now = now or now_local()
    tz = now.tzinfo
    text = text.strip()
    if not text:
        return None
    if text.lower() in ("now", "right now"):
        return When(now, True)

    m = _BEFORE.match(text)  # "30 minutes before tomorrow at 5 pm"
    if m:
        base = parse(m.group("rest"), now, context)
        if base is None:
            return None
        start = base.start - _delta(_num(m.group("n")), m.group("u"))
        return When(start, True, base.assumed)

    m = _IN.search(text)  # "in 2 hours"
    if m:
        d = _delta(_num(m.group("n")), m.group("u"))
        start = now + d
        has_time = d < timedelta(days=1) or bool(_find_time(text, None))
        return When(start.replace(second=0, microsecond=0), has_time)

    today = now.date()
    dm = dates.find_date(text, today)
    day: date | None = dm.date if dm else None
    tm = _find_time(text, (dm.start, dm.end) if dm else None)
    part = _PART.search(text)
    part_word = part.group(1).lower() if part else ""
    if part_word == "tonight" and day is None:
        day = today

    if tm is None and not part_word:
        if day is None:
            return None
        return When(datetime.combine(day, time(9, 0), tz), False)

    assumed = ""
    if tm is not None:
        h, mins = int(tm.group("h")), int(tm.group("m") or 0)
        ap = (tm.group("ap") or "").lower().replace(".", "")
        if ap == "pm" and h < 12:
            h += 12
        elif ap == "am" and h == 12:
            h = 0
        elif not ap and 1 <= h <= 12:
            pm = _pick_pm(h, part_word, f"{context} {text}")
            if h != 12:
                h = h + 12 if pm else h
            assumed = fmt_time(time(h, mins)).replace(":00", "")
        clock = time(h, mins)
    else:
        clock = PARTS[part_word][0]

    if day is None:
        day = today
        candidate = datetime.combine(day, clock, tz)
        if candidate <= now:
            if (assumed and clock.hour < 12 and not _MORNING_WORDS.search(f"{context} {text}")
                    and datetime.combine(day, time(clock.hour + 12, clock.minute), tz) > now):
                clock = time(clock.hour + 12, clock.minute)  # "at 5" said at 2 PM → 5 PM today
                assumed = fmt_time(clock).replace(":00", "")
            else:
                day = today + timedelta(days=1)
    return When(datetime.combine(day, clock, tz), True, assumed)


def _pick_pm(h: int, part_word: str, context: str) -> bool:
    if part_word in ("morning",):
        return False
    if part_word in ("afternoon", "evening", "tonight", "night"):
        return True
    if h == 12:
        return False  # noon
    if 1 <= h <= 6:
        return True  # nobody books a study session at 5 AM by default
    return bool(_EVENING_WORDS.search(context))  # 7-11: morning unless it sounds like an evening thing


# ---------------------------------------------------------------- ranges ("am I free Thursday afternoon?")
def parse_range(text: str, now: datetime | None = None) -> tuple[datetime, datetime, str]:
    """(start, end, label) for a span: "today", "tomorrow", "this week", "next week", "Thursday afternoon",
    "the next 3 days", "next" (= the next 24 hours). Defaults to the rest of today."""
    now = now or now_local()
    tz = now.tzinfo
    t = (text or "").strip().lower()
    today = now.date()

    def day_span(d: date, label: str) -> tuple[datetime, datetime, str]:
        part = _PART.search(t)
        if part:
            _, a, b = PARTS[part.group(1).lower()]
            start = datetime.combine(d, a, tz)
            return max(start, now) if d == today else start, datetime.combine(d, b, tz), f"{label} {part.group(1)}"
        start = datetime.combine(d, time(0, 0), tz)
        return (max(start, now) if d == today else start), datetime.combine(d + timedelta(days=1), time(0, 0), tz), label

    if t in ("", "today", "rest of today", "now") or t.startswith("today"):
        return day_span(today, "today")
    if t in ("next", "what's next", "upcoming", "soon"):
        return now, now + timedelta(days=1), "the next 24 hours"
    if "this week" in t or t == "week":
        end = datetime.combine(today + timedelta(days=7 - today.weekday()), time(0, 0), tz)
        return now, end, "this week"
    if "next week" in t:
        start = datetime.combine(today + timedelta(days=7 - today.weekday()), time(0, 0), tz)
        return start, start + timedelta(days=7), "next week"
    m = re.search(r"next (\d+) days", t)
    if m:
        return now, now + timedelta(days=int(m.group(1))), f"the next {m.group(1)} days"
    if "this month" in t:
        nxt = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
        return now, datetime.combine(nxt, time(0, 0), tz), "this month"
    dm = dates.find_date(t, today)
    if dm:
        label = "tomorrow" if dm.date == today + timedelta(days=1) else dm.date.strftime("%A %-d %B")
        return day_span(dm.date, label)
    return day_span(today, "today")
