"""Calendar days for PAST things ("what happened yesterday / on Monday / the day before / previous 2 days").

Rules (Step 6.5, B2):
- Days are LOCAL midnight-to-midnight (the user's time zone, Asia/Kolkata here), never UTC, never a rolling 24 hours.
- A bare weekday for past things = the most recent PAST one ("Monday" on Wed 16 Dec = Mon 14 Dec). Future things
  ("remind me Monday") are core/when.py's job and take the NEXT one.
- Follow-ups move from the range being discussed: "the day before" = the day before its first day, "previous 2 days"
  = the two days before it, "the day after" = the day after its last day (never past today).
- Every answer names the real dates ("Tue 15 Dec"), so 2:39 AM can never be misread.

Code, not the model, does this maths: the model only passes the user's own words.
"""

import re
from datetime import date, datetime, time, timedelta

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
# full names (and tues/thurs): "sun", "sat", "wed" are ordinary words and chat names too often
_WD = r"(?:monday|tues(?:day)?|wednesday|thurs(?:day)?|friday|saturday|sunday)"
_MONTHS = {m: i for i, ms in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                        "dec"], 1) for m in (ms,)}
_MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|" \
       r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "a couple of": 2, "couple of": 2,
        "a few": 3, "few": 3}
_N = r"(?P<n>\d{1,2}|one|two|three|four|five|six|seven|a couple of|couple of|a few|few)"
MAX_DAYS = 14  # never more than two weeks of day blocks


def label(d: date) -> str:
    """Tue 15 Dec"""
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def labels(days: list[date]) -> str:
    if not days:
        return ""
    if len(days) == 1:
        return label(days[0])
    return f"{label(days[0])} – {label(days[-1])}"


def bounds(d: date, tz) -> tuple[str, str]:
    """Local midnight to the next local midnight, as ISO times with the offset (never UTC days)."""
    start = datetime.combine(d, time(0, 0), tz)
    end = datetime.combine(d + timedelta(days=1), time(0, 0), tz)
    return start.isoformat(), end.isoformat()


def past_weekday(name: str, today: date) -> date:
    """The most recent PAST day with that name (strictly before today)."""
    target = next(i for i, w in enumerate(WEEKDAYS) if w.startswith(name.lower()[:3]))
    back = (today.weekday() - target) % 7 or 7
    return today - timedelta(days=back)


def _n(s: str) -> int:
    s = s.lower()
    return int(s) if s.isdigit() else _NUM[s]


def _span(first: date, last: date) -> list[date]:
    n = min((last - first).days + 1, MAX_DAYS)
    return [first + timedelta(days=i) for i in range(max(n, 1))] if last >= first else []


# Absolute phrases (relative to today). Each: (pattern, function(match, today) -> list[date]).
_ABS: list[tuple[re.Pattern, object]] = [
    (re.compile(r"\b(?:the )?day before yesterday\b|\bparso\b", re.I), lambda m, t: [t - timedelta(days=2)]),
    (re.compile(r"\byesterday(?:'s)?\b|\bkal\b(?= (?:ka|ke|ki|wale|wala)\b)", re.I), lambda m, t: [t - timedelta(days=1)]),
    (re.compile(r"\btoday(?:'s)?\b|\baaj\b|\bthis morning\b|\bsince midnight\b", re.I), lambda m, t: [t]),
    (re.compile(rf"\b{_N} days? ago\b", re.I), lambda m, t: [t - timedelta(days=_n(m["n"]))]),
    (re.compile(rf"\b(?:the )?(?:last|past|previous) {_N} days\b", re.I),
     lambda m, t: _span(t - timedelta(days=_n(m["n"]) - 1), t)),
    (re.compile(r"\blast week(?:'s)?\b|\bthe week before\b(?! that)", re.I),
     lambda m, t: _span(t - timedelta(days=t.weekday() + 7), t - timedelta(days=t.weekday() + 1))),
    (re.compile(r"\bthis week(?:'s)?\b", re.I), lambda m, t: _span(t - timedelta(days=t.weekday()), t)),
    (re.compile(r"\b(?:the )?(?:last|past) (?:2|two) days\b", re.I), lambda m, t: _span(t - timedelta(days=1), t)),
    (re.compile(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)? (?:of )?(?P<mon>{_MON})\b|\b(?P<mon2>{_MON}) (?P<d2>\d{{1,2}})"
                rf"(?:st|nd|rd|th)?\b", re.I), lambda m, t: _date_of(m, t)),
    (re.compile(r"\b(?P<d>\d{1,2})/(?P<mo>\d{1,2})\b"), lambda m, t: _date_num(m, t)),
    (re.compile(rf"\b(?:on |last |this past )?(?P<wd>{_WD})(?:'s)?\b", re.I),
     lambda m, t: [past_weekday(m["wd"], t)]),
]


def _date_of(m, today: date) -> list[date]:
    d = int(m["d"] or m["d2"])
    mon = _MONTHS[(m["mon"] or m["mon2"]).lower()[:3]]
    try:
        x = date(today.year, mon, d)
    except ValueError:
        return []
    return [x if x <= today else x.replace(year=today.year - 1)]  # past things: never a future date


def _date_num(m, today: date) -> list[date]:
    try:
        x = date(today.year, int(m["mo"]), int(m["d"]))
    except ValueError:
        return []
    return [x if x <= today else x.replace(year=today.year - 1)]


def find_past(text: str, today: date) -> tuple[list[date], str] | None:
    """The first past-day phrase in `text`: (days, the matched words). None if there's none."""
    best = None
    for rx, fn in _ABS:
        m = rx.search(text)
        if m and (best is None or m.start() < best[0].start() or (m.start() == best[0].start() and
                                                                     m.end() > best[0].end())):
            best = (m, fn)
    if best is None:
        return None
    m, fn = best
    days = [d for d in fn(m, today) if d <= today]
    return (days, m.group(0)) if days else None


def extract(text: str, today: date) -> tuple[list[date], str]:
    """(days, the text without the date words and the possessives around them). No phrase → ([], text)."""
    hit = find_past(text, today)
    if hit is None:
        return [], text
    days, words = hit
    rest = text.replace(words, " ", 1)
    rest = re.sub(r"(?i)'s\b", "", rest)
    rest = re.sub(r"(?i)\b(?:from|on|of|for|in|at|during)\s*(?=[?.!]*\s*$)", "", rest)
    rest = re.sub(r"(?i)\s+(?:messages?|msgs?|texts?|chats?)(?=\s*[?.!]*\s*$)", "", rest)
    rest = re.sub(r"(?i)\s+(?:from|on|of|for|in|at|during)\s*(?=[?.!]*\s*$)", "", rest)
    return days, " ".join(rest.split())


# Follow-ups that move from the range being discussed.
_REL: list[tuple[re.Pattern, object]] = [
    (re.compile(rf"^(?:the |a )?(?:previous|prior|preceding|earlier|last) {_N} days(?: before(?: that| this| it)?)?$",
                re.I), lambda m, cur, t: _span(cur[0] - timedelta(days=_n(m["n"])), cur[0] - timedelta(days=1))),
    (re.compile(rf"^(?:the )?{_N} days (?:before|prior to|earlier than) (?:that|this|it|then)$", re.I),
     lambda m, cur, t: _span(cur[0] - timedelta(days=_n(m["n"])), cur[0] - timedelta(days=1))),
    (re.compile(r"^(?:the |a )?(?:day|one) (?:before|earlier)(?: that| this| it| then| this day| that day| that one)?$|"
                r"^(?:the )?previous day$|^(?:the )?day prior$|^(?:a|one) day (?:earlier|before)$|"
                r"^(?:the )?(?:day )?before (?:that|this|it|this day|that day)$", re.I),
     lambda m, cur, t: [cur[0] - timedelta(days=1)]),
    (re.compile(r"^(?:the |a )?(?:day|one) after(?: that| this| it| this day| that day)?$|^(?:the )?next day$", re.I),
     lambda m, cur, t: [d for d in [cur[-1] + timedelta(days=1)] if d <= t]),
    (re.compile(r"^(?:the )?week before(?: that| this| it)?$|^(?:the )?previous week$", re.I),
     lambda m, cur, t: _span(cur[0] - timedelta(days=7), cur[0] - timedelta(days=1))),
]


def relative(phrase: str, current: list[date], today: date) -> list[date] | None:
    """A follow-up phrase measured from the days being discussed ("the day before", "previous 2 days")."""
    p = " ".join(phrase.lower().strip(" ?.!,").split())
    if not current:
        return None
    for rx, fn in _REL:
        m = rx.match(p)
        if m:
            return fn(m, current, today) or None
    return None
