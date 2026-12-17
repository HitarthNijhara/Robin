"""Turn date words into real dates: "Jan 10", "10th of January", "tomorrow", "next friday", "this month".

Small and dependency-free. Day-first for numeric dates (10/1 = 10 January), like in India.
A date without a year is the NEXT time it happens (on 15 December, "Jan 10" means next January),
unless the sentence is clearly about the past ("was", "had", "last").
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
    "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
            "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}

_M = r"(?P<mon>" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?"
_D = r"(?P<day>[0-3]?\d)(?:st|nd|rd|th)?"
_Y = r"(?:,?\s+(?P<year>20\d\d))?"
# Full weekday names only ("sat"/"sun"/"wed" are ordinary words too often).
_WD = r"(?P<wd>" + "|".join(k for k in WEEKDAYS if len(k) > 5) + r")"

_PATTERNS = [
    ("iso", re.compile(r"\b(?P<year>20\d\d)-(?P<mon>\d\d)-(?P<day>\d\d)\b")),
    ("month_day", re.compile(rf"\b{_M}\s+{_D}\b{_Y}", re.I)),
    ("day_month", re.compile(rf"\b{_D}(?:\s+of)?\s+{_M}\b{_Y}", re.I)),
    ("numeric", re.compile(r"\b(?P<day>[0-3]?\d)/(?P<mon>[01]?\d)(?:/(?P<year>(?:20)?\d\d))?\b")),
    ("rel", re.compile(r"\b(?P<rel>day after tomorrow|tomorrow|today|tonight)\b", re.I)),
    ("in_n", re.compile(r"\bin (?P<n>\d{1,3}|a|one|two|three) (?P<unit>days?|weeks?)\b", re.I)),
    ("weekday", re.compile(rf"\b(?P<which>next |this |on |coming )?{_WD}\b", re.I)),
]
# "every Thursday", "on Mondays", "Monday, Wednesday and Friday": a repeating schedule, not one date.
_RECURRING = re.compile(r"\bevery\b|\b(?:mon|tues|wednes|thurs|fri|satur|sun)days\b|\bweekly\b|\bdaily\b", re.I)
_PAST = re.compile(r"\b(?:was|were|had|did|went|last|ago|yesterday)\b", re.I)
_WORDNUM = {"a": 1, "one": 1, "two": 2, "three": 3}


@dataclass(frozen=True)
class DateMatch:
    date: date
    start: int
    end: int
    raw: str


def _fix_year(d: date, text: str, today: date, had_year: bool) -> date:
    if had_year or d >= today or _PAST.search(text):
        return d
    try:
        return d.replace(year=d.year + 1)
    except ValueError:  # 29 February
        return d + timedelta(days=365)


def find_date(text: str, today: date | None = None) -> DateMatch | None:
    """The first date mentioned in `text`, or None."""
    today = today or date.today()
    found: list[DateMatch] = []
    for kind, rx in _PATTERNS:
        for m in rx.finditer(text):
            d = _to_date(kind, m, text, today)
            if d is not None:
                found.append(DateMatch(d, m.start(), m.end(), m.group(0).strip()))
                break
    if not found:
        return None
    return min(found, key=lambda f: f.start)


def _to_date(kind: str, m: re.Match, text: str, today: date) -> date | None:
    g = m.groupdict()
    try:
        if kind in ("iso", "month_day", "day_month", "numeric"):
            mon = int(g["mon"]) if g["mon"].isdigit() else MONTHS[g["mon"].lower()]
            year = g.get("year")
            y = int(year) + (2000 if year and len(year) == 2 else 0) if year else today.year
            return _fix_year(date(y, mon, int(g["day"])), text, today, bool(year))
        if kind == "rel":
            rel = g["rel"].lower()
            return today + timedelta(days={"today": 0, "tonight": 0, "tomorrow": 1, "day after tomorrow": 2}[rel])
        if kind == "in_n":
            n = int(g["n"]) if g["n"].isdigit() else _WORDNUM[g["n"].lower()]
            return today + timedelta(days=n * (7 if g["unit"].lower().startswith("week") else 1))
        if kind == "weekday":
            if _RECURRING.search(text) or len(re.findall(_WD, text, re.I)) > 1:
                return None
            target = WEEKDAYS[g["wd"].lower()]
            ahead = (target - today.weekday()) % 7
            if (g.get("which") or "").strip().lower() == "next" and ahead == 0:
                ahead = 7
            return today + timedelta(days=ahead)
    except (ValueError, KeyError):
        return None
    return None


def fmt(d: date, today: date | None = None) -> str:
    """'Sunday 10 January 2027' (year left out when it's this year)."""
    today = today or date.today()
    s = f"{d.strftime('%A')} {d.day} {d.strftime('%B')}"
    return s if d.year == today.year else f"{s} {d.year}"


def short(d: date) -> str:
    """'10 January'."""
    return f"{d.day} {d.strftime('%B')}"


# ---------------------------------------------------------------- periods ("what's coming up this month?")
_PERIOD = re.compile(
    r"\b(?P<p>this week(?:end)?|next week|this month|next month|coming up|upcoming|soon|next few days|"
    r"(?:the )?next (?:\d+|two|few) (?:days|weeks)|today|tomorrow|this semester|before (?:the )?(?:holidays|break))\b",
    re.I,
)


def period_window(text: str, today: date | None = None) -> tuple[date, date, str] | None:
    """(start, end, label) for questions about a time span, else None."""
    today = today or date.today()
    found = [m.group("p").lower() for m in _PERIOD.finditer(text)]
    if not found:
        return None
    vague = ("coming up", "upcoming", "soon")
    p = next((f for f in found if f not in vague), found[0])  # "coming up this month" → this month
    if p == "today":
        return today, today, "today"
    if p == "tomorrow":
        t = today + timedelta(days=1)
        return t, t, "tomorrow"
    if p == "this weekend":
        sat = today + timedelta(days=(5 - today.weekday()) % 7)
        return sat, sat + timedelta(days=1), "this weekend"
    if p == "this week":
        return today, today + timedelta(days=6 - today.weekday()), "this week"
    if p == "next week":
        start = today + timedelta(days=7 - today.weekday())
        return start, start + timedelta(days=6), "next week"
    if p == "this month":
        nxt = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
        return today, nxt - timedelta(days=1), "this month"
    if p == "next month":
        start = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
        end = date(start.year + (start.month == 12), start.month % 12 + 1, 1) - timedelta(days=1)
        return start, end, "next month"
    n = re.search(r"\d+", p)
    if "days" in p and n:
        return today, today + timedelta(days=int(n.group())), f"the next {n.group()} days"
    if "weeks" in p and n:
        return today, today + timedelta(weeks=int(n.group())), f"the next {n.group()} weeks"
    if "few days" in p:
        return today, today + timedelta(days=4), "the next few days"
    return today, today + timedelta(days=30), "the next 30 days"
