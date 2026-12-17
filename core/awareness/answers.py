"""Answering from the timeline (Step 6.5, C3), in the fast lane: no model, every line from a stored item with its
real date and where it came from. For "what did X say about Y" the top items' ORIGINAL messages are read again for
detail. Item text is the senders' words (data), shown to the user, never followed.

Also the briefing (C4) and the nudges (C5).
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from core import days as daysmod
from core.awareness.rules import ACCEPT
from core.awareness.store import Item, TimelineStore

UNDATED_DAYS = 7  # an item with no date older than this stays out of the briefing
STALE_DAYS = 2  # past due by more than this with no activity: out of the briefing (still in /timeline)

_L = r"^\s*(?:(?:hey|ok|okay|so|robin|please)[\s,]+)*"
_T = r"(?:[\s,]+(?:please|robin))?\s*[?.!]*\s*$"


def _rx(body: str) -> re.Pattern:
    return re.compile(_L + "(?:" + body + ")" + _T, re.I)


ROUTES = [
    ("forgetting", _rx(r"(?:is there )?anything (?:that )?i(?:'m| am)? (?:forgetting|missing|forgot)|what am i forgetting|"
                       r"did i forget (?:anything|something)|am i forgetting (?:anything|something)")),
    ("due", _rx(r"(?:what(?:'s| is| all is)?|anything) due(?P<when> today| tomorrow| this week| next week| soon)?|"
                r"(?:any|my|what) deadlines?(?: do i have)?(?P<when2> today| tomorrow| this week| next week| soon)?")),
    ("asked", _rx(r"(?:did|has) any(?:one|body) ask(?:ed)? me (?:something|anything)|any questions? (?:for|to) me|"
                  r"(?:has|did) anyone (?:asked|ask) me|who asked me (?:something|anything)")),
    ("promises", _rx(r"what (?:did|have) i promised?(?: (?:to )?(?:people|anyone|everyone))?|(?:my|any) (?:open )?promises|"
                     r"what do i owe (?:people|anyone)|what did i say i(?:'d| would) do")),
    ("plans", _rx(r"(?:any|what) plans(?: do i have)?(?P<when3> today| tomorrow| this week| this weekend)?")),
    ("said_about", _rx(r"what did (?P<who>(?!i\b)[\w .'-]{2,30}?) (?:say|said|write|mention|tell me) about "
                       r"(?P<topic>.{2,60}?)")),
    ("going_on", _rx(r"what(?:'s| is) (?:been )?going on(?: lately| these days| with me)?|catch me up|"
                     r"what(?:'s| is) new(?: with me)?|anything important")),
]


def match(text: str) -> tuple[str, dict] | None:
    for name, rx in ROUTES:
        m = rx.match(text)
        if m:
            return name, {k: (v or "").strip() for k, v in m.groupdict().items()}
    return None


def _when(it: Item) -> str:
    try:
        d = datetime.fromisoformat(it.at)
    except ValueError:
        return ""
    return daysmod.label(d.date())


def _due(it: Item) -> str:
    d = it.due_date()
    if d is None:
        return ""
    t = ""
    if len(it.due) > 10:
        try:
            x = datetime.fromisoformat(it.due)
            t = " " + x.strftime("%-I:%M %p").replace(":00", "")
        except ValueError:
            t = ""
    return f"{daysmod.label(d)}{t}"


def line(it: Item, with_due: bool = True) -> str:
    where = it.thread_name or it.source
    due = _due(it) if with_due else ""
    warn = " (suspicious: not acted on)" if it.flagged and "suspicious" not in it.summary else ""
    head = f"{_when(it)}: " if it.summary.startswith(where) else f"{_when(it)} · {where}: "  # 1:1 chats: name once
    return f"- {head}{it.summary}" + (f" → due {due}" if due else "") + warn


def _range(word: str, today: date) -> tuple[date, date, str]:
    w = (word or "this week").strip().lower()
    if w == "today":
        return today, today, "today"
    if w == "tomorrow":
        return today + timedelta(days=1), today + timedelta(days=1), "tomorrow"
    if w == "next week":
        start = today + timedelta(days=7 - today.weekday())
        return start, start + timedelta(days=6), "next week"
    if w in ("this weekend",):
        sat = today + timedelta(days=(5 - today.weekday()) % 7)
        return sat, sat + timedelta(days=1), "this weekend"
    if w == "soon":
        return today, today + timedelta(days=7), "in the next 7 days"
    return today, today + timedelta(days=6 - today.weekday()), "this week"


@dataclass
class Answer:
    text: str
    ids: list[int]  # the items shown (so "forget that" / "forget 2" can remove them)


def answer(kind: str, args: dict, store: TimelineStore, now: datetime, original=None) -> Answer:
    today = now.date()
    if kind == "due":
        a, b, label = _range(args.get("when") or args.get("when2") or "this week", today)
        items = [i for i in store.items(min_conf=ACCEPT, types=("deadline",), due_from=a.isoformat(), due_to=b.isoformat(), limit=40)
                 if not i.flagged]
        items.sort(key=lambda i: i.due)
        if not items:
            return Answer(f"Nothing due {label} in what I've read (chats, email, reminders, saved notes; Moodle isn't "
                          "connected yet).", [])
        return Answer("\n".join([f"Due {label}:"] + [line(i) for i in items[:8]]), [i.id for i in items[:8]])
    if kind == "plans":
        a, b, label = _range(args.get("when3") or "this week", today)
        items = [i for i in store.items(min_conf=ACCEPT, types=("plan", "decision"), due_from=a.isoformat(), due_to=b.isoformat(),
                                        limit=40) if not i.flagged]
        items.sort(key=lambda i: i.due)
        if not items:
            return Answer(f"No plans with a time {label} in what I've read.", [])
        return Answer("\n".join([f"Plans {label}:"] + [line(i) for i in items[:8]]), [i.id for i in items[:8]])
    if kind == "asked":
        since = (now - timedelta(days=7)).isoformat()
        items = [i for i in store.items(min_conf=ACCEPT, types=("question",), since=since, limit=40) if "asked you" in i.summary
                 and not _answered(store, i)]
        if not items:
            return Answer("Nobody is waiting on an answer from you (last 7 days, in what I've read).", [])
        return Answer("\n".join([f"{len(items)} question(s) for you, not answered yet (last 7 days):"] +
                                [line(i, False) for i in items[:8]]), [i.id for i in items[:8]])
    if kind == "promises":
        items = [i for i in store.items(min_conf=ACCEPT, types=("promise",),
                                        since=(now - timedelta(days=14)).isoformat(), limit=40) if not stale(i, today)]
        if not items:
            return Answer("I haven't seen you promise anything in the last 14 days.", [])
        return Answer("\n".join([f"What you said you'd do ({len(items)}):"] + [line(i) for i in items[:8]]),
                      [i.id for i in items[:8]])
    if kind == "said_about":
        who, topic = args.get("who", ""), args.get("topic", "")
        items = store.search(topic, person=who, limit=3, min_conf=ACCEPT)
        if not items:
            return Answer(f"I found nothing from {who} about {topic} in what I've read.", [])
        out = [f"{who} about {topic}:"]
        for i in items:
            full = original(i) if original else ""
            out.append(line(i, False) + (f"\n  Full message: {full}" if full and full not in i.summary else ""))
        return Answer("\n".join(out), [i.id for i in items])
    if kind in ("forgetting", "going_on"):
        lines, ids = brief_lines(store, now, since=now - timedelta(days=7), forgetting=kind == "forgetting")
        if not lines:
            return Answer("Nothing outstanding that I can see: no deadlines in the next 7 days, no unanswered "
                          "questions, no open promises.", [])
        head = "Things you may be forgetting:" if kind == "forgetting" else "What's going on:"
        return Answer("\n".join([head] + lines), ids)
    return Answer("", [])


MAX_BRIEF = 6
TRUST = {"moodle": 4, "calendar": 3, "reminder": 3, "memory": 3}  # Moodle: the most trusted source


def stale(it: Item, today: date) -> bool:
    """Past due by more than STALE_DAYS: dropped from the briefing and answers (still in /timeline)."""
    d = it.due_date()
    return d is not None and d < today - timedelta(days=STALE_DAYS)


def trust(it: Item) -> int:
    """Source trust: college mail > other mail / group announcements > casual chat."""
    if it.source == "email":
        return 3 if it.ref.get("trusted") else 2
    if it.source == "whatsapp" and it.type in ("announcement", "deadline") and it.people:
        return 1
    return TRUST.get(it.source, 0)


def urgency(it: Item, now: datetime) -> tuple:
    """Sort key, most urgent first: overdue / due today, then due within 3 days, then later, then undated; inside a
    window the more trusted source first (college mail > announcements > casual chat), then the sooner due date."""
    d = it.due_date()
    days_left = (d - now.date()).days if d else 99
    window = 0 if days_left <= 0 else 1 if days_left <= 3 else 2 if d else 3
    kind = {"deadline": 0, "question": 1, "plan": 2, "promise": 3}.get(it.type, 4)
    return (window, -trust(it), days_left, kind, -it.confidence)


def brief_lines(store: TimelineStore, now: datetime, since: datetime, forgetting: bool = False,
                skip: set[int] | None = None) -> tuple[list, list]:
    """≤ 6 lines, most urgent first: deadlines (college mail first), questions waiting for the user, plans with
    times, important emails, open promises. Only judged/confident, not done, not stale. `skip`: already briefed."""
    today = now.date()
    skip = skip or set()
    pool: list[tuple[Item, bool]] = []  # (item, show the due date)
    pool += [(i, True) for i in store.items(min_conf=ACCEPT, types=("deadline",), due_from=today.isoformat(),
                                            due_to=(today + timedelta(days=7)).isoformat(), limit=30)]
    pool += [(i, True) for i in store.items(min_conf=ACCEPT, types=("deadline",),
                                            due_from=(today - timedelta(days=STALE_DAYS)).isoformat(),
                                            due_to=(today - timedelta(days=1)).isoformat(), limit=10)]
    pool += [(i, False) for i in store.items(min_conf=ACCEPT, types=("question",), since=since.isoformat(), limit=20)
             if "asked you" in i.summary and not _answered(store, i)]
    pool += [(i, True) for i in store.items(min_conf=ACCEPT, types=("plan",), due_from=today.isoformat(),
                                            due_to=(today + timedelta(days=2)).isoformat(), limit=20)]
    if not forgetting:
        pool += [(i, False) for i in store.items(min_conf=ACCEPT, source="email",
                                                 types=("announcement", "question", "deadline"),
                                                 since=since.isoformat(), limit=10) if not i.due]
    pool += [(i, True) for i in store.items(min_conf=ACCEPT, types=("promise",),
                                            since=(now - timedelta(days=14)).isoformat(), limit=10)]
    old = (now - timedelta(days=UNDATED_DAYS)).isoformat()
    pool = [(i, d) for i, d in pool if not i.flagged and not stale(i, today) and i.id not in skip
            and (i.due or i.at >= old)]  # undated and older than a week: /timeline only
    pool.sort(key=lambda x: urgency(x[0], now))
    seen, lines, ids = set(), [], []
    for it, with_due in pool:
        key = (it.source, it.ref_key)
        if key in seen or it.id in ids:  # one line per original message
            continue
        seen.add(key)
        lines.append(line(it, with_due))
        ids.append(it.id)
    return lines[:MAX_BRIEF], ids[:MAX_BRIEF]


def briefing(store: TimelineStore, now: datetime, address: str = "sir") -> tuple[str, list[int]]:
    """'Since you were last here: …' (or the morning version on the first start after 6 AM). '' if nothing.
    Only NEW items or ones that became urgent (due today/tomorrow) since the last briefing: never the same list on
    every start."""
    last = store.meta("last_seen")
    try:
        since = datetime.fromisoformat(last) if last else now - timedelta(days=1)
    except ValueError:
        since = now - timedelta(days=1)
    morning = now.hour >= 6 and store.meta("last_morning") != now.date().isoformat()
    briefed = _briefed(store)
    urgent_day = (now.date() + timedelta(days=1)).isoformat()
    skip = {i for i, day in briefed.items() if not _urgent_again(store, i, urgent_day, day, now)}
    lines, ids = brief_lines(store, now, since, skip=skip)
    if morning:
        store.set_meta("last_morning", now.date().isoformat())
    if not lines:
        return "", []
    briefed.update({i: now.date().isoformat() for i in ids})
    store.set_meta("briefed", ",".join(f"{i}:{d}" for i, d in sorted(briefed.items())[-300:]))
    head = (f"Good morning, {address}. Today is {daysmod.label(now.date())}:" if morning else
            "Since you were last here:")
    return "\n".join([head] + lines), ids


# mail that LOOKS like a deadline but says it's done / informational ("most issues are sorted now")
RESOLVED = re.compile(r"(?i)\b(?:(?:have|has|been|were|was|are) (?:now )?(?:resolved|addressed|sorted|fixed|closed)|"
                      r"resolved (?:most|all|the)|no (?:further )?action (?:is )?(?:needed|required)|for your "
                      r"information|fyi\b|already (?:done|submitted|completed)|(?:deadline|date) (?:has )?(?:passed|"
                      r"closed)|is now closed)")
_NEW_FILE = re.compile(r"^New in (?P<c>[^:]+): (?P<f>.+)$")


def course_names(db) -> dict[str, str]:
    try:
        return {r["code"]: r["name"] for r in db.conn.execute(
            "SELECT code, name FROM course WHERE source = 'moodle'").fetchall() if r["code"] and r["name"]}
    except Exception:
        return {}


def _named(text: str, names: dict[str, str]) -> str:
    for code, name in names.items():
        text = re.sub(rf"\b{re.escape(code)}\b", name, text)
    return text


def _overdue(it: Item, now: datetime) -> str:
    """'overdue since Thu 10 PM' (or '' if not past due)."""
    try:
        due = datetime.fromisoformat(it.due) if len(it.due) > 10 else None
    except ValueError:
        due = None
    if due is not None:
        if due.tzinfo is None and now.tzinfo is not None:
            due = due.replace(tzinfo=now.tzinfo)
        if due < now:
            return "overdue since " + due.strftime("%a %-I:%M %p").replace(":00", "")
        return ""
    d = it.due_date()
    return f"overdue since {d.strftime('%a %-d %b')}" if d is not None and d < now.date() else ""


def _addressed_to_me(it: Item, me: tuple[str, ...], now: datetime) -> bool:
    """A WhatsApp "asked you" only when it's really for the user: a 1:1 chat, or their name in it; group questions
    older than 3 days are dropped. Mail questions count as addressed."""
    if it.source != "whatsapp":
        return True
    sender = it.summary.split(" asked you", 1)[0].strip()
    group = it.ref.get("group") if "group" in it.ref else bool(it.thread_name) and it.thread_name != sender
    if not group:
        return True
    try:
        old = now - datetime.fromisoformat(it.at).replace(tzinfo=now.tzinfo) > timedelta(days=3)
    except ValueError:
        old = False
    named = any(n and re.search(rf"(?i)\b{re.escape(n)}\b", it.summary.split(":", 1)[-1]) for n in me)
    return named and not old


def full_briefing(store: TimelineStore, now: datetime, address: str = "sir", events: list[dict] | None = None,
                  me: tuple[str, ...] = ()) -> str:
    """The WHOLE picture (asked for, or the morning briefing), not a delta: the situation, today's calendar, overdue
    items (with since when), what's due soon, questions really addressed to the user, important mail, Moodle news
    (new files batched per course), plans. Course codes become course names."""
    from core.context import situation as sit

    today = now.date()
    names = course_names(store.db)
    nm = lambda t: _named(t, names)  # noqa: E731
    open_ = lambda i: not i.flagged and not stale(i, today) and not RESOLVED.search(i.summary)  # noqa: E731
    sitn = sit.build(store.db, now)
    if sitn.night:
        opening = f"It's {now.strftime('%-I:%M %p')}, {address}, so this is the picture for the day ahead."
    else:
        opening = f"{'Good morning' if now.hour < 12 else 'Here is your briefing'}, {address}."
    out = [opening + f" Today is {daysmod.label(today)}."]
    if sitn.on_break:
        out.append(sit_line(sitn))
    ev = [e for e in events or [] if str(e.get("start", ""))[:10] == today.isoformat()]
    if ev:
        out.append("Today: " + "; ".join(f"{e.get('title', '')} ({e.get('when', '')})" for e in ev[:6]) + ".")
    dl = [i for i in store.items(min_conf=ACCEPT, types=("deadline",),
                                 due_from=(today - timedelta(days=STALE_DAYS)).isoformat(),
                                 due_to=(today + timedelta(days=7)).isoformat(), limit=40) if open_(i)]
    dl.sort(key=lambda i: urgency(i, now))
    late = [i for i in dl if _overdue(i, now)]
    soon = [i for i in dl if i not in late]
    if late:
        out.append("Overdue:\n" + "\n".join(f"- {nm(i.thread_name or i.source)}: {nm(i.summary)} ({_overdue(i, now)})"
                                              for i in late[:4]))
    if soon:
        out.append(("Coming up:" if late else "Deadlines:") + "\n" + "\n".join(nm(line(i)) for i in soon[:6]))
    asked = [i for i in store.items(min_conf=ACCEPT, types=("question",), since=(now - timedelta(days=7)).isoformat(),
                                    limit=20) if "asked you" in i.summary and not _answered(store, i) and open_(i)
             and _addressed_to_me(i, me, now)]
    if asked:
        out.append("Waiting for your answer:\n" + "\n".join(line(i, False) for i in asked[:3]))
    mail = [i for i in store.items(min_conf=ACCEPT, source="email", types=("announcement", "question", "deadline"),
                                   since=(now - timedelta(days=3)).isoformat(), limit=20) if open_(i) and not i.due]
    mail.sort(key=lambda i: -trust(i))
    if mail:
        out.append("Mail:\n" + "\n".join(line(i, False) for i in mail[:3]))
    news = [i for i in store.items(min_conf=ACCEPT, source="moodle", types=("announcement",),
                                   since=(now - timedelta(days=3)).isoformat(), limit=40) if open_(i)]
    if news:
        files: dict[str, list[str]] = {}
        rest = []
        for i in news:
            m = _NEW_FILE.match(i.summary)
            if m:
                files.setdefault(m.group("c").strip(), []).append(re.sub(r"\.\w{2,5}$", "", m.group("f").strip()))
            else:
                rest.append(i)
        natural = lambda x: [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", x)]  # noqa: E731
        files = {c: sorted(set(fs), key=natural) for c, fs in files.items()}
        lines = [f"- {len(fs)} new file{'s' if len(fs) != 1 else ''} in {names.get(c, c)}: {', '.join(fs[:6])}"
                 + ("…" if len(fs) > 6 else "") for c, fs in files.items()]
        lines += [nm(line(i, False)) for i in rest[:3]]
        out.append("Moodle:\n" + "\n".join(lines))
    plans = [i for i in store.items(min_conf=ACCEPT, types=("plan",), due_from=today.isoformat(),
                                    due_to=(today + timedelta(days=1)).isoformat(), limit=10)
             if open_(i) and i.source != "calendar"]
    if plans:
        out.append("Plans:\n" + "\n".join(line(i) for i in plans[:2]))
    if len(out) == 1 or (len(out) == 2 and sitn.on_break):
        out.append("Nothing due this week and nothing waiting on you: a clear day.")
    return "\n".join(out)


def sit_line(s) -> str:
    where = " at home" if s.at_home else ""
    since = f" since the term ended ({s.term_ended.strftime('%a %-d %b')})" if s.term_ended else ""
    nxt = f"; the next term starts {s.next_term.strftime('%a %-d %b')}" if s.next_term else ""
    return f"You're on break{where}{since}{nxt}, so only what still matters is below."


def _briefed(store: TimelineStore) -> dict[int, str]:
    out = {}
    for part in store.meta("briefed", "").split(","):
        i, _, d = part.partition(":")
        if i.isdigit():
            out[int(i)] = d
    return out


def _urgent_again(store: TimelineStore, item_id: int, urgent_day: str, shown_on: str, now: datetime) -> bool:
    """Shown before, still open, now due by tomorrow, and not shown yet today: worth one more line."""
    if shown_on == now.date().isoformat():
        return False
    it = store.get([item_id])
    return bool(it) and not it[0].done and bool(it[0].due) and it[0].due[:10] <= urgent_day


# ---------------------------------------------------------------- nudges (C5)
NUDGE_GAP = timedelta(minutes=30)
QUESTION_WAIT = timedelta(hours=6)


def nudge(store: TimelineStore, now: datetime, events: list[dict] | None = None) -> tuple[str, int] | None:
    """At most one gentle line: something due within 24 h, a direct question unanswered > 6 h, or a plan in a chat
    that clashes with the calendar. Each item is nudged once. Only informs: any action still needs the user's words
    and the strict yes."""
    if store.meta("nudges", "on") != "on":
        return None
    last = store.meta("last_nudge")
    if last:
        try:
            if now - datetime.fromisoformat(last) < NUDGE_GAP:
                return None
        except ValueError:
            pass
    done = set(store.meta("nudged", "").split(",")) - {""}
    picks: list[tuple[str, int]] = []
    for i in store.items(min_conf=ACCEPT, types=("deadline",), due_from=now.date().isoformat(),
                         due_to=(now + timedelta(days=1)).date().isoformat(), limit=10):
        d = i.due_date()
        if i.flagged or str(i.id) in done or d is None:
            continue
        picks.append((f"Due within a day: {i.summary} ({_due(i)}).", i.id))
    for i in store.items(min_conf=ACCEPT, types=("question",), since=(now - timedelta(days=3)).isoformat(), limit=20):
        if "asked you" not in i.summary or str(i.id) in done:
            continue
        try:
            if now - datetime.fromisoformat(i.at) < QUESTION_WAIT:
                continue
        except ValueError:
            continue
        if not _answered(store, i):
            picks.append((f"Still unanswered since {_when(i)}: {i.summary} ({i.thread_name}).", i.id))
    for i in store.items(min_conf=ACCEPT, types=("plan",), due_from=now.date().isoformat(),
                         due_to=(now + timedelta(days=7)).date().isoformat(), limit=20):
        if i.source == "calendar" or str(i.id) in done or len(i.due) <= 10:
            continue
        clash = _clash(i, events or [])
        if clash:
            picks.append((f"A plan in {i.thread_name} ({_due(i)}) clashes with \"{clash}\" on your calendar.", i.id))
    if not picks:
        return None
    text, item_id = picks[0]
    store.set_meta("last_nudge", now.isoformat())
    store.set_meta("nudged", ",".join(sorted(done | {str(item_id)})))
    return text, item_id


def _answered(store: TimelineStore, q: Item) -> bool:
    """Did the user write in that chat after the question? (the indexer keeps the time of the user's last message
    per chat)"""
    mine = store.meta(f"mine.{q.source}.{q.thread_id}")
    return bool(mine) and mine > q.at


def _clash(plan: Item, events: list[dict]) -> str:
    try:
        start = datetime.fromisoformat(plan.due)
    except ValueError:
        return ""
    end = start + timedelta(hours=1)
    for e in events:
        try:
            es, ee = datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"])
        except (KeyError, ValueError):
            continue
        if es < end and ee > start:
            return e.get("title", "an event")
    return ""
