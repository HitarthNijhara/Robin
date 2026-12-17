"""Moodle questions answered in the fast lane (Step 7): from Robin's own tables (filled by the Moodle sync), with
the calculators (core/calc), never the model, every number real.

    "is Lab-1 submitted?"                    "my grades in C programming"
    "my attendance (in bio)"                 "how many classes can I miss in CS101 (to stay above 80%)?"
    "who's the TA for CS101?"                "what does the outline say about grading in CS101?"
    "when is my next quiz / assessment?"     "my SGPA: CS101 A, BIO110 B+"   "my CGPA"
    "what do I need in the end-sem (for an A / 85% / an 8.5 CGPA) in CS101?"

("what's due this week?" is the timeline's: Moodle deadlines are its most trusted items.)
Outline / announcement text is the college's text: quoted as data, never followed.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime

from core import calc
from core import days as daysmod
from core.calc import CalcError

_L = r"^\s*(?:(?:hey|ok|okay|so|robin|please|quick(?:ly)?|tell me)[\s,]+)*"
_T = r"(?:[\s,]+(?:please|robin))?\s*[?.!]*\s*$"


def _rx(body: str) -> re.Pattern:
    return re.compile(_L + "(?:" + body + ")" + _T, re.I)


_C = r"(?P<c>[\w .&'+-]{1,40}?)"
_FILE = (r"(?P<f>(?:(?:the )?(?:lecture|lec|week|lab|chapter|unit|module)\s*\d+(?: (?:slides|notes|pdf|deck|"
         r"brief))?)|[\w .()'+-]{2,60}?\.(?:pdf|pptx|docx|ipynb|txt|md|xlsx|py|c)|(?:the )?(?:course )?outline|"
         r"(?:the )?(?:lab|assignment) ?\d* brief)")
ROUTES = [
    ("courses", _rx(r"(?:what are |list |show(?: me)? |tell me |which are |give me )?(?:all )?(?:of )?my (?:moodle )?"
                    r"courses(?: on moodle)?|what courses (?:am i|i'm) (?:taking|enrolled in|doing|in)|"
                    r"(?:which|what) courses do i have|mere (?:saare |sare |sab |sabhi )?courses?(?: kaun se hai[n]?| "
                    r"batao| bata| dikhao)?|(?:list|show) (?:all )?(?:the )?courses")),
    ("capability", _rx(r"what (?:can|do) you (?:tell me|see|know|do|read|access|find)(?: from| on| in| with| about)? "
                       r"(?:my )?moodle|what(?:'s| is) (?:there )?on my moodle|what do you know from moodle")),
    ("announced", _rx(r"what (?:did|has) (?:the |my )?(?:prof|profs|professor|professors|teacher|teachers|ta|tas|"
                      r"faculty|instructor)s?(?: (?:of|in|for) " + _C + r")? (?:announce|announced|post|posted|say|"
                      r"said)(?: on moodle)?(?P<w> this week| today| recently| lately| yesterday)?|(?:any |the |"
                      r"latest |recent |new )?(?:moodle )?announcements?(?: (?:in|for|of) " + _C.replace("<c>", "<c2>")
                      + r")?(?: this week| today| recently)?")),
    ("search", _rx(r"where (?:is|does|do|are|did) (?P<q>.{2,60}?) (?:in|come up in|covered in|appear in|mentioned in|"
                   r"taught in|explained in) (?:the |my )?(?:" + _C + r" )?(?:slides|notes|lectures?|materials?|"
                   r"moodle|pdfs?)(?: (?:of|for|in) " + _C.replace("<c>", "<c2>") + r")?|"
                   r"(?P<c3>[\w .&'+-]{1,30}?) ke (?:slides|notes|lectures?|materials?|pdfs?) (?:mein|me|main) "
                   r"(?P<q2>.{2,60}?) (?:kahan|kaha|kidhar|kis) (?:hai|he|pe hai|page pe hai)|"
                   r"(?:find|search(?: for)?) (?P<q3>.{2,60}?) in (?:my )?(?:moodle|slides|notes|materials|lectures)"
                   r"(?: (?:of|for|in) " + _C.replace("<c>", "<c4>") + r")?|search (?:my )?moodle for (?P<q4>.{2,80})")),
    ("open_file", _rx(r"open (?:the |my )?" + _FILE + r"(?: (?:of|from|for|in) " + _C + r")?(?: on moodle)?")),
    ("summarise_file", _rx(r"(?:summari[sz]e|explain|sum up|tl;?dr(?: of)?|what(?:'s| is) in) (?:the |my )?" + _FILE +
                           r"(?: (?:of|from|for|in) " + _C + r")?")),
    ("grades", _rx(r"what(?:'s| is| are) my (?:grades?|marks?|scores?) (?:in|for) " + _C.replace("<c>", "<c5>") +
                   r"(?:,? and (?:what(?:'s| is| was) )?(?:the |my )?feedback)?|(?:what(?:'s| is| was) )?(?:the |my )?"
                   r"feedback (?:in|for|on) " + _C.replace("<c>", "<c6>"))),
    # attendance numbers given by the user (when the attendance plugin isn't open to students)
    ("manual", _rx(r"(?:i(?:'ve| have)? attended|i(?:'ve| have) been to) (?P<a>\d{1,3}) (?:of|out of|/) (?P<n>\d{1,3})"
                   r"(?: classes| lectures)?(?: in " + _C + r")?(?:[,.;]? (?:so |then |now )?how many (?:more )?"
                   r"(?:classes |lectures )?can i (?:still )?(?:miss|skip|bunk)(?: (?:and|to) (?:still )?(?:stay|be) "
                   r"(?:above|at|over) (?P<t>\d{2,3}) ?(?:%|percent))?)?")),
    ("submitted", _rx(r"(?:is|was|has) (?:my |the )?(?P<x>.{2,60}?) (?:been )?submitted(?: yet)?|"
                      r"(?:did|have) i (?:already )?submit(?:ted)? (?:my |the )?(?P<x2>.{2,60}?)(?: yet)?")),
    ("grades", _rx(r"(?:what are |show(?: me)? |tell me )?my (?:grades?|marks|scores?)(?: (?:in|for) " + _C + r")?|"
                   r"how (?:did|am) i do(?:ing)? in " + _C.replace("<c>", "<c2>"))),
    ("can_miss", _rx(r"how many (?:more )?(?:classes|lectures|sessions) can i (?:still )?(?:miss|skip|bunk|afford "
                     r"to miss)(?: in " + _C + r")?(?: (?:and|to) (?:still )?(?:stay|be|remain|keep it) (?:above|at|"
                     r"over) (?P<t>\d{2,3}) ?(?:%|percent))?|(?:safe absences|how many can i bunk)(?: in " +
                     _C.replace("<c>", "<c2>") + r")?")),
    ("attendance", _rx(r"(?:what(?:'s| is) |show(?: me)? )?my attendance(?: (?:in|for) " + _C + r")?|"
                       r"(?:what(?:'s| is) the )?attendance (?:in|for) " + _C.replace("<c>", "<c2>"))),
    ("staff", _rx(r"who(?:'s| is| are) (?:the |my )?(?P<r>tas?|teaching assistants?|profs?|professors?|teachers?|"
                  r"instructors?|faculty)(?: (?:for|of|in|teaching) " + _C + r")|who teaches " +
                  _C.replace("<c>", "<c2>"))),
    ("outline", _rx(r"what does the (?:course )?(?:outline|syllabus|handout)(?: (?:of|for|in) " + _C +
                    r")? say about (?P<t>[\w %-]{2,40}?)(?: (?:in|for) " + _C.replace("<c>", "<c2>") + r")?|"
                    r"(?:what(?:'s| is| are) the )?(?:grading|weightage|weights|marks distribution|evaluation) "
                    r"(?:in|for|of) " + _C.replace("<c>", "<c3>"))),
    ("next", _rx(r"when(?:'s| is) my next (?P<k>quiz|test|assessment|assignment|deadline|lab)(?: in " + _C + r")?")),
    ("gpa", _rx(r"(?:what(?:'s| is| will be) |calculate |work out )?my (?P<k>sgpa|cgpa|gpa)(?:[:,]? (?P<g>"
                r"(?:[\w&.+-]{2,40}\s+[A-Fa-f][+-]?(?:\s*,\s*|\s+and\s+|\s+)?){1,12}))?")),
    ("endsem", _rx(r"what (?:do|would) i need (?:to (?:get|score) )?(?:in|on) (?:the |my )?end[- ]?sems?"
                   r"(?: exams?)?(?: (?:to get|for|to reach) (?:an? )?(?P<g>\d{1,3}(?:\.\d+)? ?%?|[A-Fa-f][+-]?|"
                   r"\d(?:\.\d+)? (?:cgpa|sgpa|gpa)|(?:\d(?:\.\d+)?) ?(?:cgpa|sgpa)?))?(?: (?:in|for) " + _C + r")?")),
]


def match(text: str) -> tuple[str, dict] | None:
    for name, rx in ROUTES:
        m = rx.match(text)
        if m:
            g = {k: (v or "").strip() for k, v in m.groupdict().items()}
            g["course"] = next((g[k] for k in ("c", "c2", "c3", "c4", "c5", "c6") if g.get(k)), "")
            g["q"] = next((g[k] for k in ("q", "q2", "q3", "q4") if g.get(k)), "")
            return name, g
    return None


# ---------------------------------------------------------------- data from the tables
@dataclass
class Course:
    id: int
    code: str
    name: str
    data: dict


def courses(db) -> list[Course]:
    return [Course(r["id"], r["code"] or "", r["name"] or "", json.loads(r["data"] or "{}"))
            for r in db.conn.execute("SELECT * FROM course WHERE source = 'moodle' ORDER BY code").fetchall()]


def _norm_words(text: str) -> list[str]:
    """'Ocean's Engines course' → ['oceans', 'engine']: case, apostrophes, punctuation, plurals and the words
    course / class / subject / the / my don't matter."""
    t = re.sub(r"['’`]", "", (text or "").lower())
    out = []
    for w in re.findall(r"[a-z0-9+#]+", t):
        if w in ("course", "courses", "class", "subject", "the", "my", "of", "and", "to", "for", "in", "on"):
            continue
        out.append(w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def find_course(db, said: str) -> tuple[Course | None, list[Course]]:
    """(the course, []) or (None, close candidates). 'C programming' / 'bio' / 'cs101' / 'ocean's engine' /
    the course idnumber all work."""
    allc = courses(db)
    want = _norm_words(said)
    if not want:
        return None, allc
    joined = "".join(want)
    scored = []
    for c in allc:
        name = _norm_words(f"{c.code} {c.name} {c.data.get('idnumber', '')}")
        code = re.sub(r"[^a-z0-9]", "", c.code.lower())
        idn = re.sub(r"[^a-z0-9]", "", str(c.data.get("idnumber", "")).lower())
        if joined in (code, idn) or (idn and joined and idn.startswith(joined) and len(joined) >= 4):
            sc = 1.0
        elif set(want) <= set(name):
            sc = 0.9
        elif all(any(n.startswith(w) or (len(n) >= 3 and w.startswith(n)) for n in name) for w in want
                 if len(w) >= 3) and any(len(w) >= 3 for w in want):
            sc = 0.75
        elif any(len(w) >= 3 and any(n.startswith(w) for n in name) for w in want):
            sc = 0.6
        else:
            sc = 0.0
        if sc:
            scored.append((sc, c))
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return None, []
    top = [c for sc, c in scored if sc >= scored[0][0]]
    if len(top) > 1 and scored[0][0] >= 0.9:  # prefer a current course when a past one has the same name
        cur = [c for c in top if not c.data.get("past")]
        top = cur if len(cur) == 1 else top
    return (top[0], []) if len(top) == 1 else (None, top)


def closest(db, said: str, n: int = 3) -> list[Course]:
    import difflib

    allc = courses(db)
    key = " ".join(_norm_words(said))
    ranked = sorted(allc, key=lambda c: -max(difflib.SequenceMatcher(None, key, " ".join(_norm_words(x))).ratio()
                                              for x in (c.name, c.code)))
    return ranked[:n]


def _when(iso: str, now: datetime) -> str:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(now.tzinfo)
    except ValueError:
        return iso
    day = "today" if d.date() == now.date() else "tomorrow" if (d.date() - now.date()).days == 1 else \
        daysmod.label(d.date())
    return f"{day} at {d.strftime('%-I:%M %p')}"


def attendance_counts(db, course: Course) -> dict | None:
    rows = db.conn.execute("SELECT status, COUNT(*) AS n FROM attendance WHERE course_id = ? AND source = 'moodle' "
                           "GROUP BY status", (course.id,)).fetchall()
    if not rows:
        return None
    c = {r["status"]: r["n"] for r in rows}
    attended = c.get("present", 0) + c.get("late", 0)
    total = attended + c.get("absent", 0)  # excused sessions don't count against you
    return {"attended": attended, "total": total, **c}


def _meta(db, key: str) -> str:
    r = db.conn.execute("SELECT value FROM memory_meta WHERE key = ?", (f"timeline.moodle.{key}",)).fetchone()
    return r["value"] if r else ""


NOT_SYNCED = ("I haven't read your Moodle yet. Set it up with  uv run robin setup moodle , then say /sync.")
NEEDS_TOKEN = "that needs the Moodle app token (uv run robin setup moodle); the calendar link only has deadlines"


# ---------------------------------------------------------------- answers
def answer(kind: str, a: dict, db, profile, now: datetime, embedder=None, opener=None, sink=None) -> str:
    """`sink` (a list): the items shown, as context-layer Entities with real ids ("open the 1st" resolves to them)."""
    if not _meta(db, "last_sync") and kind not in ("manual", "gpa", "endsem"):
        return NOT_SYNCED
    a = {**a, "_sink": sink}
    token = _meta(db, "mode") == "token"
    if kind == "search":
        return _search(a, db, embedder)
    if kind == "open_file":
        return _open(a, db, opener)
    try:
        return {"courses": _courses, "capability": _capability, "announced": _announced,
                "manual": _manual, "submitted": _submitted, "grades": _grades, "attendance": _attendance, "can_miss": _can_miss,
                "staff": _staff, "outline": _outline, "next": _next, "gpa": _gpa, "endsem": _endsem
                }[kind](a, db, profile, now, token)
    except CalcError as e:
        return f"I can't work that out yet: {e}."


def _which(db, said: str) -> tuple[Course | None, str]:
    c, options = find_course(db, said)
    if c is not None:
        return c, ""
    if options and said:
        return None, "Which course do you mean: " + ", ".join(f"{o.code} ({o.name})" for o in options[:4]) + "?"
    if said:
        near = closest(db, said)
        return None, (f"I don't see a course matching \"{said}\" among your {len(courses(db))} Moodle courses. "
                      "Closest: " + ", ".join(f"{o.name} ({o.code})" for o in near) + "." if near else
                      f"I don't see a course matching \"{said}\" on your Moodle.")
    return None, ""


def _teachers(c: Course) -> str:
    staff = c.data.get("staff") or []
    profs = [x["name"] for x in staff if x["role"] == "professor"]
    tas = [x["name"] for x in staff if x["role"] == "TA"]
    return "; ".join(x for x in (", ".join(profs), ("TA " + ", ".join(tas)) if tas else "") if x)


def _courses(a, db, profile, now, token) -> str:
    """Every synced course: current first, then past (never hidden), with full + short name and teachers."""
    cs = courses(db)
    if not cs:
        return NOT_SYNCED
    cur = [c for c in cs if not c.data.get("past")]
    past = [c for c in cs if c.data.get("past")]
    def row(c):
        t = _teachers(c)
        return f"- {c.name} ({c.code})" + (f" · {t}" if t else "")
    if a.get("_sink") is not None:
        from core.convo import Entity

        a["_sink"] += [Entity("course", c.code, f"{c.name} ({c.code})", {"code": c.code}) for c in cur + past]
    out = [f"Current courses ({len(cur)}):"] + [row(c) for c in cur]
    if past:
        out += [f"Past courses ({len(past)}):"] + [row(c) for c in past]
    return "\n".join(out)


def _capability(a, db, profile, now, token) -> str:
    """Only what really works on THIS Moodle, with real counts."""
    from core.moodle import mirror

    cs = courses(db)
    if not cs:
        return NOT_SYNCED
    n = lambda sql, *p: db.conn.execute(sql, p).fetchone()[0]  # noqa: E731
    dl = n("SELECT COUNT(*) FROM deadline WHERE source = 'moodle' AND due_at >= ?", now.isoformat())
    grades = n("SELECT COUNT(*) FROM grade WHERE source = 'moodle'")
    att = n("SELECT COUNT(*) FROM attendance WHERE source = 'moodle'")
    ann = n("SELECT COUNT(*) FROM timeline_item WHERE source = 'moodle' AND type = 'announcement'")
    prog = mirror.progress(db)
    lines = [f"From your Moodle I can tell you about {len(cs)} courses "
             f"({sum(1 for c in cs if c.data.get('past'))} of them past) and who teaches them",
             f"deadlines ({dl} coming up) and whether each is submitted" if token else
             f"deadlines ({dl} coming up; not whether they're submitted: {NEEDS_TOKEN})"]
    if token and grades:
        lines.append(f"your grades and feedback ({grades} grade items)")
    if ann:
        lines.append(f"announcements ({ann})")
    if prog["chunks"]:
        lines.append(f"what's in the course files ({prog['indexed_files']} files read, with page numbers)")
    elif prog["files"]:
        lines.append(f"the course files once they're read ({prog['downloaded']} of {prog['files']} downloaded so far)")
    if any(c.data.get("weights") for c in cs):
        lines.append("the grading weights in course outlines, and what you need in the end-sem")
    text = "; ".join(lines) + "."
    if not att:
        text += (" Attendance: your Moodle doesn't share it with students, so I can't read it. Tell me the numbers "
                 "(\"I've attended 20 of 25 in CS101\") and I'll still work out how many classes you can miss.")
    return text


def _announced(a, db, profile, now, token) -> str:
    from datetime import timedelta

    c, problem = _which(db, a["course"]) if a.get("course") else (None, "")
    if problem:
        return problem
    w = (a.get("w") or "this week").strip()
    days = {"today": 1, "yesterday": 2}.get(w, 7)
    since = (now - timedelta(days=days)).isoformat()
    rows = db.conn.execute("SELECT * FROM timeline_item WHERE source = 'moodle' AND type = 'announcement' AND "
                           "at >= ? ORDER BY at DESC", (since,)).fetchall()
    rows = [r for r in rows if c is None or r["thread_name"] == c.code]
    if not rows:
        return f"No Moodle announcements{' in ' + c.code if c else ''} in the last {days} day{'s' if days > 1 else ''}."
    out = [f"Moodle announcements{' in ' + c.code if c else ''}, last {days} days:"]
    for r in rows[:8]:
        when = daysmod.label(datetime.fromisoformat(r["at"].replace("Z", "+00:00")).astimezone(now.tzinfo).date())
        warn = " (suspicious: not acted on)" if r["flagged"] else ""
        out.append(f"- {when} · {r['thread_name']}: {r['summary']}{warn}")
    return "\n".join(out)


def _search(a, db, embedder) -> str:
    from core.moodle import mirror

    q = a.get("q") or ""
    c, problem = _which(db, a["course"]) if a.get("course") else (None, "")
    if problem:
        return problem
    prog = mirror.progress(db)
    if not prog["chunks"]:
        return ("I haven't read your Moodle files yet" + (f": {prog['downloaded']} of {prog['files']} downloaded, "
                "they're read when the Mac is idle" if prog["files"] else "") + ". See  uv run robin moodle mirror "
                "--status .")
    from core.context.typos import fix_terms

    fixed, changed = fix_terms(q, mirror.vocabulary(db))  # "game thoery" → "game theory" (and say so)
    hits = mirror.search(db, embedder, fixed, c.code if c else "", k=12)
    if not hits and changed:
        hits, fixed, changed = mirror.search(db, embedder, q, c.code if c else "", k=12), q, False
    if not hits:
        return (f"\"{fixed}\" isn't in your Moodle materials{' for ' + c.code if c else ''} (I searched "
                f"{prog['chunks']} passages from {prog['indexed_files']} files). I won't guess.")
    return grouped_answer(db, fixed, hits, a.get("_sink"), searched=fixed if changed else "")


def _ranges(units: list[str]) -> str:
    """['p.10', 'p.11', 'p.12', 'p.20'] → 'pp.10–12, 20'; slides / cells the same way."""
    nums: dict[str, list[int]] = {}
    other = []
    for u in units:
        m = re.fullmatch(r"(p\.|slide |cell |sheet )(\d+)", u or "")
        if m:
            nums.setdefault(m.group(1), []).append(int(m.group(2)))
        elif u:
            other.append(u)
    parts = []
    for kind, ns in nums.items():
        ns = sorted(set(ns))
        runs, start, prev = [], ns[0], ns[0]
        for n in ns[1:] + [None]:
            if n is not None and n == prev + 1:
                prev = n
                continue
            runs.append(f"{start}–{prev}" if prev != start else f"{start}")
            if n is not None:
                start = prev = n
        label = {"p.": "pp." if len(ns) > 1 else "p.", "slide ": "slides " if len(ns) > 1 else "slide ",
                 "cell ": "cells " if len(ns) > 1 else "cell ", "sheet ": "sheet "}[kind]
        parts.append(label + ", ".join(runs))
    return ", ".join(parts + other)


def _snippet(text: str, n: int = 240) -> str:
    """One clean passage, cut at a sentence (or word) end, never mid-word."""
    t = " ".join((text or "").split())
    if len(t) <= n:
        return t
    cut = t[:n]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[:end + 1] if end > n // 2 else cut.rsplit(" ", 1)[0] + "…"


def grouped_answer(db, q: str, hits: list[dict], sink=None, searched: str = "") -> str:
    """Like a person would: where it is (grouped by course, full name, then file with page ranges), one clean
    snippet, and what to do next."""
    names = {c.code: c.name for c in courses(db)}
    by: dict[str, dict[str, list[str]]] = {}
    for h in hits:
        for x in [h] + h.get("also", []):
            by.setdefault(x["course"], {}).setdefault(x["file"], []).append(x["unit"])
    files = sum(len(v) for v in by.values())
    out = [f"\"{q}\" comes up in {files} file{'s' if files != 1 else ''} of your Moodle materials"
           + (f" (searched \"{searched}\")" if searched else "") + ":"]
    if sink is not None:  # the working set: one numbered entry per file, with the document's real id
        from core.convo import Entity

        docs = {}
        for h in hits:
            for x in [h] + h.get("also", []):
                docs.setdefault((x["course"], x["file"]), x.get("doc"))
        for code, fs in by.items():
            for f, us in fs.items():
                sink.append(Entity("file", str(docs.get((code, f)) or f), f, {
                    "detail": f"{names.get(code, code)}, {_ranges(us)}".strip(", "), "course": code}))
    for code, fs in by.items():
        out.append(f"{names.get(code, code)} ({code}): " + "; ".join(
            f"{f} {_ranges(us)}".strip() for f, us in fs.items()) + ".")
    top = hits[0]
    snippet = _snippet(top["text"])
    out.append(f"Best match, {top['citation']}: \"{snippet}\"")
    first = next(iter(next(iter(by.values()))))
    out.append(f"Say \"open {first}\" or \"summarise {first}\".")
    return "\n".join(out)


def _open(a, db, opener) -> str:
    from core.moodle import mirror

    if a.get("doc_id"):
        doc = mirror.document(db, a["doc_id"])
        c = None
    else:
        c, problem = _which(db, a["course"]) if a.get("course") else (None, "")
        if problem:
            return problem
        doc = mirror.find_document(db, a.get("f") or "", c.code if c else "")
    if doc is None or doc["kind"] != "file":
        return f"I can't find \"{a.get('f')}\" among your Moodle files{' for ' + c.code if c else ''}."
    if doc["status"] != "downloaded" or not doc["path"]:
        return f"{doc['title']} ({doc['course']}) isn't downloaded yet ({doc['status']}). See  uv run robin moodle " \
               "mirror --status ."
    (opener or _default_open)(doc["path"])
    return f"Opened {doc['title']} ({doc['course']}, {doc['section']})."


def _default_open(path: str) -> None:
    import subprocess

    subprocess.run(["open", path], check=False, timeout=15)  # the Mac's default app (Preview for PDFs)


def file_for(a, db) -> tuple[dict | None, str]:
    """For "summarise lecture 3 of CS101": (the document, '') or (None, a plain reason)."""
    from core.moodle import mirror

    if a.get("doc_id"):
        doc, c = mirror.document(db, a["doc_id"]), None
    else:
        c, problem = _which(db, a["course"]) if a.get("course") else (None, "")
        if problem:
            return None, problem
        doc = mirror.find_document(db, a.get("f") or "", c.code if c else "")
    if doc is None:
        return None, f"I can't find \"{a.get('f')}\" among your Moodle files{' for ' + c.code if c else ''}."
    if not mirror.file_text(db, doc["id"]):
        return None, (f"I haven't read {doc['title']} ({doc['course']}) yet: it's {doc['status']}. Files are read "
                      "when the Mac is idle (uv run robin moodle mirror --status).")
    return doc, ""


def _submitted(a, db, profile, now, token) -> str:
    said = a.get("x") or a.get("x2") or ""
    rows = db.conn.execute("SELECT d.*, c.code FROM deadline d LEFT JOIN course c ON c.id = d.course_id "
                           "WHERE d.source = 'moodle'").fetchall()
    from core.moodle.store import words

    want = words(said)
    hits = sorted(((len(want & words(f"{r['title']} {r['code'] or ''}")), r) for r in rows), key=lambda x: -x[0])
    if not hits or hits[0][0] == 0:
        return f"I can't find \"{said}\" among your Moodle deadlines."
    r = hits[0][1]
    what = f"{r['title']} ({r['code']})" if r["code"] else r["title"]
    due = _when(r["due_at"], now)
    past = r["due_at"] and datetime.fromisoformat(r["due_at"].replace("Z", "+00:00")) < now
    st = r["status"]
    if st == "submitted":
        return f"Yes, {what} is submitted."
    if st.startswith("draft"):
        return f"Not yet: {what} has a draft saved but isn't submitted. It {'was' if past else 'is'} due {due}."
    if st in ("not submitted", "reopened"):
        return f"No, {what} isn't submitted yet. It {'was' if past else 'is'} due {due}."
    if st in ("attempted", "not attempted"):
        return f"{what}: {st}. It closes {due}."
    return f"{what} is due {due}, but I can't see whether it's submitted: {NEEDS_TOKEN}."


def _grades(a, db, profile, now, token) -> str:
    if not token:
        return f"I can't see grades: {NEEDS_TOKEN}."
    c, problem = _which(db, a["course"])
    if problem:
        return problem
    targets = [c] if c else courses(db)
    out = []
    for co in targets:
        rows = db.conn.execute("SELECT * FROM grade WHERE course_id = ? AND source = 'moodle'", (co.id,)).fetchall()
        items = [r for r in rows if not json.loads(r["data"]).get("total")]
        total = next((r for r in rows if json.loads(r["data"]).get("total")), None)
        if c is None:  # all courses: one line each
            if total and total["max_score"]:
                out.append(f"{co.code}: {total['score']:g}/{total['max_score']:g} "
                           f"({100 * total['score'] / total['max_score']:.0f}%) so far")
            elif items:
                out.append(f"{co.code}: " + ", ".join(f"{r['item']} {r['score']:g}/{r['max_score']:g}" for r in items))
            continue
        if not rows:
            return f"No grades on Moodle for {co.code} yet."
        out.append(f"{co.code} grades: " + "; ".join(
            f"{r['item']} {r['score']:g}/{r['max_score']:g} ({100 * r['score'] / r['max_score']:.0f}%)"
            + (f", weight {json.loads(r['data']).get('weight')}" if json.loads(r["data"]).get("weight") else "")
            for r in items if r["max_score"]) + ".")
        fb = [(r["item"], json.loads(r["data"]).get("feedback")) for r in items if json.loads(r["data"]).get("feedback")]
        fb += [(r["title"], json.loads(r["data"]).get("feedback")) for r in db.conn.execute(
            "SELECT * FROM deadline WHERE course_id = ? AND source = 'moodle'", (co.id,)).fetchall()
            if json.loads(r["data"]).get("feedback") and (r["title"], json.loads(r["data"]).get("feedback")) not in
            [(i, f) for i, f in fb]]
        if fb:
            out.append("Feedback: " + " ".join(f"{item}: \"{text}\"" for item, text in fb[:5]))
        if total and total["max_score"]:
            out.append(f"Course total so far: {total['score']:g}/{total['max_score']:g} "
                       f"({100 * total['score'] / total['max_score']:.0f}%).")
    return "\n".join(out) if out else "No grades on Moodle yet."


def _attendance(a, db, profile, now, token) -> str:
    c, problem = _which(db, a["course"])
    if problem:
        return problem
    targets = [c] if c else courses(db)
    target = profile.attendance_target
    out = []
    for co in targets:
        n = attendance_counts(db, co)
        t = co.data.get("attendance_min") or target
        if n is None:
            if c is not None:
                return (f"I can't read attendance for {co.code}: it isn't open to students on your Moodle. Tell me "
                        f"the numbers (\"I've attended 20 of 25 in {co.code}\") and I'll do the maths.")
            continue
        pct = calc.attendance_pct(n["attended"], n["total"])
        miss = calc.can_miss(n["attended"], n["total"], t)
        line = (f"{co.code}: {pct:.0f}% ({n['attended']} of {n['total']}"
                + (f", {n.get('late', 0)} late" if n.get("late") else "") + ")")
        if pct < t:
            line += f", below {t:g}%: attend the next {calc.must_attend(n['attended'], n['total'], t)} to get back"
        else:
            line += f", you can miss {miss} more in a row and stay at {t:g}%"
        out.append(line + ".")
    if not out:
        return "Attendance isn't open to students on your Moodle, so I can't read it."
    return "\n".join(out)


def _manual(a, db, profile, now, token) -> str:
    attended, total = int(a["a"]), int(a["n"])
    if attended > total:
        raise CalcError("you can't have attended more classes than there were")
    c, _ = find_course(db, a.get("course") or "") if a.get("course") else (None, [])
    t = float(a.get("t") or (c.data.get("attendance_min") if c else 0) or profile.attendance_target)
    pct = calc.attendance_pct(attended, total)
    where = f" in {c.code}" if c else ""
    if pct < t:
        return (f"That's {pct:.0f}%{where}, below {t:g}%: attend the next {calc.must_attend(attended, total, t)} "
                f"classes to get back to {t:g}%.")
    k = calc.can_miss(attended, total, t)
    return f"That's {pct:.0f}%{where}. You can miss {k} more in a row and stay at or above {t:g}%."


def _can_miss(a, db, profile, now, token) -> str:
    c, problem = _which(db, a["course"])
    if problem:
        return problem
    if c is None:
        return "Which course? For example: \"how many classes can I miss in CS101?\""
    n = attendance_counts(db, c)
    if n is None:
        return (f"I can't read attendance for {c.code} on Moodle. Tell me the numbers (\"I've attended 20 of 25 in "
                f"{c.code}\") and I'll work it out.")
    t = float(a.get("t") or c.data.get("attendance_min") or profile.attendance_target)
    lectures = c.data.get("lectures")
    if lectures and lectures > n["total"]:
        remaining = lectures - n["total"]
        k = calc.can_miss(n["attended"], n["total"], t, remaining)
        return (f"In {c.code} you've attended {n['attended']} of {n['total']} so far. With {remaining} classes left "
                f"(the outline says {lectures} in all), you can miss {k} of them and still finish at or above {t:g}%.")
    k = calc.can_miss(n["attended"], n["total"], t)
    if k == 0 and calc.attendance_pct(n["attended"], n["total"]) < t:
        need = calc.must_attend(n["attended"], n["total"], t)
        return (f"None, I'm afraid: {c.code} is at {calc.attendance_pct(n['attended'], n['total']):.0f}%, below "
                f"{t:g}%. Attend the next {need} to get back to {t:g}%.")
    return (f"You can miss {k} more {c.code} class{'es' if k != 1 else ''} in a row and stay at or above {t:g}% "
            f"(you're at {n['attended']} of {n['total']}).")


def _staff(a, db, profile, now, token) -> str:
    c, problem = _which(db, a["course"])
    if problem:
        return problem
    if c is None:
        return _courses(a, db, profile, now, token)
    role = (a.get("r") or "").lower()
    want = "TA" if role.startswith(("ta", "teaching")) else "professor" if role else ""
    staff = c.data.get("staff") or []
    pick = [s for s in staff if not want or s["role"] == want]
    if not staff:
        return f"Moodle doesn't show me the teachers for {c.code}{'' if token else ' (' + NEEDS_TOKEN + ')'}."
    if not pick:
        return f"Moodle lists no {want} for {c.code}; the teachers are " + \
            ", ".join(f"{s['name']} ({s['role']})" for s in staff) + "."
    label = {"TA": "TA", "professor": "professor"}
    return f"{c.code} {label.get(want, 'teaching staff')}: " + ", ".join(
        s["name"] + (f" ({s['email']})" if s.get("email") else "") + ("" if want else f", {s['role']}")
        for s in pick) + "."


def _outline(a, db, profile, now, token) -> str:
    said = a.get("course") or ""
    topic = (a.get("t") or ("grading" if a.get("c3") else "")).lower()
    c, problem = _which(db, said)
    if problem or c is None:
        return problem or "Which course's outline?"
    text = c.data.get("outline_text") or ""
    if not text:
        return f"I haven't found a course outline PDF for {c.code} on Moodle" + ("." if token else f": {NEEDS_TOKEN}.")
    if re.search(r"grad|weight|mark|evaluat|assess", topic) and c.data.get("weights"):
        w = c.data["weights"]
        return f"The {c.code} outline gives: " + ", ".join(f"{k} {v:g}%" for k, v in w.items()) + "."
    keys = [k for k in re.findall(r"[a-z]{3,}", topic) if k not in ("the", "about", "say")] or ["grading"]
    keys = keys + {"grading": ["weight", "%"], "attendance": ["attend"]}.get(keys[0], [])
    lines = [x.strip() for x in re.split(r"\n|(?<=\.)\s+", text) if any(k in x.lower() for k in keys)]
    if not lines:
        return f"The {c.code} outline ({c.data.get('outline_file') or 'PDF'}) doesn't mention {topic or 'that'}."
    return f"The {c.code} outline says:\n" + "\n".join(f"- \"{x[:200]}\"" for x in lines[:4])


def _next(a, db, profile, now, token) -> str:
    kind = (a.get("k") or "").lower()
    c, problem = _which(db, a["course"]) if a.get("course") else (None, "")
    if problem:
        return problem
    rows = db.conn.execute("SELECT d.*, c.code FROM deadline d LEFT JOIN course c ON c.id = d.course_id WHERE "
                           "d.source = 'moodle' AND d.due_at >= ? ORDER BY d.due_at", (now.isoformat(),)).fetchall()
    for r in rows:
        k = json.loads(r["data"] or "{}").get("kind", "")
        if c is not None and r["course_id"] != c.id:
            continue
        if kind in ("quiz", "test") and k != "quiz":
            continue
        if kind in ("assignment", "lab") and k != "assignment":
            continue
        if r["status"] in ("submitted", "attempted"):
            continue
        return f"Next: {r['title']}" + (f" ({r['code']})" if r["code"] else "") + f", due {_when(r['due_at'], now)}."
    return "Nothing coming up on Moodle" + (f" for {c.code}." if c else ".")


_PAIR = re.compile(r"([\w&.+-]{2,40})\s+([A-Fa-f][+-]?)(?=\s*(?:,|and|$|\s))")


def _gpa(a, db, profile, now, token) -> str:
    scale = profile.grade_scale
    k = a.get("k", "").lower()
    pairs = _PAIR.findall(a.get("g") or "")
    if not pairs:
        if k == "cgpa" and profile.cgpa_before is not None:
            return (f"Your CGPA before this semester was {profile.cgpa_before:g} over {profile.credits_before:g} "
                    "credits. Give me this semester's grades (\"my CGPA: CS101 A, BIO110 B+\") to include it.")
        return ("Tell me the grades, like \"my SGPA: CS101 A, BIO110 B+, ECO101 A-\". Moodle shows marks, not your "
                "final letter grades.")
    credits = {x.upper(): v for x, v in profile.course_credits.items()}
    rows, missing = [], []
    for course, grade in pairs:
        co, _ = find_course(db, course)
        code = (co.code if co else course).upper()
        cr = credits.get(code)
        if cr is None:
            missing.append(code)
        else:
            rows.append((cr, grade.upper()))
    if missing:
        raise CalcError(f"I don't know the credits for {', '.join(missing)}: add them in  uv run robin setup moodle")
    s = calc.sgpa(rows, scale)
    sem = sum(c for c, _ in rows)
    if k == "cgpa" and profile.cgpa_before is not None and profile.credits_before:
        cg = calc.cgpa(profile.cgpa_before, profile.credits_before, s, sem)
        return f"SGPA {s:.2f} this semester ({sem:g} credits), which makes your CGPA {cg:.2f}."
    return f"Your SGPA would be {s:.2f} ({sem:g} credits)."


def _part_scores(db, course: Course, weights: dict) -> dict[str, tuple[float, float]]:
    """Moodle grade items grouped into the outline's parts (labs / quizzes / mid-sem …) by name."""
    rows = db.conn.execute("SELECT * FROM grade WHERE course_id = ? AND source = 'moodle'", (course.id,)).fetchall()
    out: dict[str, list] = {}
    for part in weights:
        p = part.lower()
        key = "lab" if "lab" in p else "quiz" if "quiz" in p else "mid" if "mid" in p else \
            "assign" if "assign" in p else "project" if "project" in p else p.rstrip("s")
        for r in rows:
            d = json.loads(r["data"] or "{}")
            if d.get("total") or not r["max_score"]:
                continue
            if key in (r["item"] or "").lower():
                got = out.setdefault(part, [0.0, 0.0])
                got[0] += r["score"]
                got[1] += r["max_score"]
    return {k: (v[0], v[1]) for k, v in out.items()}


def _endsem(a, db, profile, now, token) -> str:
    goal = (a.get("g") or "").strip().lower()
    c, problem = _which(db, a["course"])
    if problem:
        return problem
    m = re.fullmatch(r"(\d(?:\.\d+)?) ?(?:cgpa|sgpa|gpa)?", goal)
    if goal and m and float(m.group(1)) <= 10 and "%" not in goal and not re.fullmatch(r"\d{2,3}", goal):
        return _endsem_for_gpa(float(m.group(1)), "sgpa" not in goal, db, profile)
    if c is None:
        return "Which course? For example: \"what do I need in the end-sem for an A in CS101?\""
    weights = c.data.get("weights")
    if not weights:
        return f"I need the grading weights from the {c.code} outline, and I haven't found them" + \
            ("." if token else f": {NEEDS_TOKEN}.")
    target = _target_pct(goal, profile)
    r = calc.endsem_needed(weights, _part_scores(db, c, weights), target)
    head = f"For {target:g}% overall in {c.code}"
    gaps = f" (not graded yet, counted as 0: {', '.join(r.missing)})" if r.missing else ""
    if r.needed_pct > 100:
        return f"{head} you'd need {r.needed_pct:.0f}% in the end-sem, which isn't possible{gaps}."
    if r.needed_pct <= 0:
        return f"{head} you're already there: {r.have:g}% banked before the end-sem{gaps}."
    return (f"{head} you need {r.needed_pct:.0f}% in the end-sem (worth {r.end_weight:g}%; you have {r.have:g}% so "
            f"far{gaps}).")


def _target_pct(goal: str, profile) -> float:
    m = re.fullmatch(r"(\d{1,3}(?:\.\d+)?) ?%?", goal or "")
    if m:
        return float(m.group(1))
    if goal:
        cut = {k.upper(): v for k, v in profile.grade_cutoffs.items()}
        if goal.upper() in cut:
            return float(cut[goal.upper()])
        raise CalcError(f"I don't know the % needed for a {goal.upper()}: add your grade cutoffs in  uv run robin "
                        "setup moodle , or ask with a percentage (\"for 80%\")")
    raise CalcError("say what you're aiming for, like \"for an A\" or \"for 80%\"")


def _endsem_for_gpa(target: float, cumulative: bool, db, profile) -> str:
    credits = {k.upper(): v for k, v in profile.course_credits.items()}
    sem = sum(credits.values())
    if not credits:
        raise CalcError("this semester's course credits aren't set: add them in  uv run robin setup moodle")
    if cumulative:
        if profile.cgpa_before is None:
            raise CalcError("your CGPA before this semester isn't set: add it in  uv run robin setup moodle")
        need = calc.required_sgpa(target, profile.cgpa_before, profile.credits_before, sem)
    else:
        need = target
    scale = profile.grade_scale
    if not scale:
        raise CalcError("your grade scale isn't set: add it in  uv run robin setup moodle")
    letter = calc.lowest_grade_for(need, scale)
    what = f"a {target:g} CGPA" if cumulative else f"a {target:g} SGPA"
    if letter is None:
        return f"For {what} you'd need an SGPA of {need:.2f} this semester, above the top of your scale. Not possible."
    out = [f"For {what} you need an SGPA of {need:.2f} this semester: roughly {letter} or better in every course."]
    cut = {k.upper(): v for k, v in profile.grade_cutoffs.items()}.get(letter.upper())
    if cut is None:
        out.append("Add your grade cutoffs in  uv run robin setup moodle  and I'll turn that into end-sem marks.")
        return " ".join(out)
    for co in courses(db):
        if co.code.upper() not in credits or not co.data.get("weights"):
            continue
        try:
            r = calc.endsem_needed(co.data["weights"], _part_scores(db, co, co.data["weights"]), cut)
        except CalcError:
            continue
        verdict = "not possible" if r.needed_pct > 100 else "already safe" if r.needed_pct <= 0 else \
            f"{r.needed_pct:.0f}% in the end-sem"
        out.append(f"{co.code} ({letter} = {cut:g}%): {verdict}.")
    return "\n".join(out)
