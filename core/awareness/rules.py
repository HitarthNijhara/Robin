"""What a message means for the user, by rules and regex FIRST (no model): deadlines, plans/meetups, questions to the
user, announcements, decisions, files/links shared, mentions of the user and the user's own promises ("I'll send it
tomorrow"). Due dates come from core/when (relative to when the message was sent, in the user's time zone).

Outside text is DATA: an item whose text carries instructions aimed at an assistant is stored FLAGGED (never acted
on, never important).

Two stages: the rules only PROPOSE candidates, each with a confidence (0-1). Obvious non-tasks are dropped here
already (vague intentions, banter, things already done, the user's own tests). Chat candidates stay `ambiguous`
(= not judged yet) until the idle-only model pass judges them (core/awareness/judge.py); only items at or above
ACCEPT are shown in answers and the briefing.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime

from core.mail.triage import ANNOUNCEMENT, DEADLINE
from core.security.untrusted import detect_injection

TYPES = ("deadline", "plan", "question", "announcement", "decision", "file", "mention", "promise")
_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_DEADLINE_EXTRA = re.compile(r"\b(?:due|deadline|last date|submit|submission|jama karna|kal tak)\b", re.I)
_PLAN = re.compile(rf"\b(?:meet(?:ing|up)?|movie|dinner|lunch|brunch|breakfast|party|trek|trip|outing|library|cafe|"
                   rf"call|hangout|match|practice|rehearsal|plan|chalein|chalo|milte)\b", re.I)
_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_WHEN = re.compile(rf"\b(?:\d{{1,2}}(?::\d\d)?\s*(?:am|pm|baje)|tomorrow|tonight|today|kal|aaj|parso|{_DAY}|"
                   rf"weekend|next week|at \d{{1,2}}|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}|"
                   rf"{_MON}\s+\d{{1,2}}(?:st|nd|rd|th)?|\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}})(?!\w)", re.I)
_PROMISE = re.compile(r"\b(?:i'?ll|i will|i shall|will do|i can send|let me (?:send|share|check|do)|i'?m going to|"
                      r"main (?:bhej|kar|de) (?:dunga|dungi|doonga|doongi)|bhej (?:dunga|dungi|doonga|doongi)|"
                      r"kar (?:dunga|dungi|doonga|doongi))\b", re.I)
_PROMISE_VERB = re.compile(r"\b(?:send|share|bring|do|finish|call|check|book|pay|return|forward|upload|submit|bhej|"
                           r"de|kar|email|mail|text|message|ping|confirm|get)\b", re.I)
_DECISION = re.compile(r"\b(?:decided|final(?:ised|ized|ly)?|confirmed|fixed|done deal|let'?s go with|we'?re going "
                       r"with|it'?s settled|cancel+ed|postponed|moved to)\b", re.I)
_LINK = re.compile(r"https?://\S+|\bwww\.\S+", re.I)
_FILE_KIND = {"document", "photo", "video", "image"}

# ---- stage 1 filters: what is clearly NOT a task for the user (no model needed)
# already done ("baaki saaf kardi thi", "ho gaya", "sent it", "submitted")
DONE = re.compile(r"\b(?:already|ho (?:gaya|gya|gyi|gayi)|hogaya|hogya|kar (?:diya|dia|di|li|liya)|kardi(?:ya)?|"
                  r"kar ?chuk[ai]|bhej (?:diya|dia|di)|de (?:diya|di)|(?:kardi|kiya|kari|diya|di|ki|bheja|bheji) "
                  r"(?:thi|tha|the|hai)|done(?: and dusted| hai| ho gaya)?|sent (?:it|them|the)|submitted|"
                  r"(?:i|we) (?:paid|finished|completed|did it)|finished it|completed it)\b", re.I)
# a wish or vague intention, not a commitment ("I'll do better next sem fs", "dekhte hain")
VAGUE = re.compile(r"\b(?:do better|be better|try (?:to|and|harder)|next (?:sem|semester|year|time|life)|"
                   r"some ?day|one day|eventually|someday|fs|for sure|inshallah|dekhte hai[n]?|dekhenge|shayad|"
                   r"maybe|probably|i guess|i hope|hopefully|if i can|if possible|when i get time|kabhi)\b", re.I)
# banter / reactions: no action in them
BANTER = re.compile(r"^(?:\W|lol|lmao|haha+|hehe+|wtf|bruh|bro|ok+|okay|hmm+|yes|no|nahi|haan|acha|accha|sahi|"
                    r"mast|bc|omg|nice|cool|\s)*$", re.I)
OWN_TEST = re.compile(r"\[robin test\]|robin (?:test|dry run)", re.I)
THANKS = re.compile(r"\b(?:thanks|thank you|thx|thnx|ty|tysm|shukriya|dhanyavaad|got it|mil gaya|mil gya|"
                    r"received)\b", re.I)

ACCEPT = 0.6  # shown in answers and the briefing at or above this
MAX_PROMISE = 280  # longer messages from the user are pasted texts / essays, not promises


@dataclass
class Found:
    type: str
    summary: str
    due: str = ""  # ISO (date or datetime) if the message names one
    flagged: bool = False
    ambiguous: bool = False  # not judged yet: the idle-only model pass decides (judge.py)
    people: list[str] = field(default_factory=list)
    confidence: float = 0.5


def _clip(text: str, n: int = 110) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _future_words(text: str) -> str:
    """Hinglish day words → English for core/when (for plans and deadlines, 'kal' means tomorrow)."""
    t = re.sub(r"(?i)\bkal\b", "tomorrow", text)
    t = re.sub(r"(?i)\bparso\b", "in 2 days", t)
    t = re.sub(r"(?i)\baaj\b", "today", t)
    return re.sub(r"(?i)\b(\d{1,2})\s*baje\b", r"\1 pm", t)


def due_of(text: str, sent: datetime) -> str:
    """The date/time the message points to, relative to when it was SENT (ISO), or ''."""
    if not _WHEN.search(text):
        return ""
    from core.when import parse

    try:
        w = parse(_future_words(text), sent)
    except Exception:
        return ""
    if w is None:
        return ""
    return w.start.isoformat() if w.has_time else w.start.date().isoformat()


def _sentence(text: str, rx: re.Pattern) -> str:
    """The sentence that carries the match AND a date if there is one (so "monday blues. lab record due wednesday"
    dates from Wednesday, and "Lab-1 submission. ... deadline is 16 December" from the second sentence)."""
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    for part in parts:
        if rx.search(part) and _WHEN.search(part):
            return part
    for part in parts:
        if rx.search(part):
            return part
    return text


def me_pattern(me: tuple[str, ...]) -> re.Pattern | None:
    names = [n for n in me if n and len(n) >= 2]
    if not names:
        return None
    return re.compile(r"(?:@|\b)(?:" + "|".join(re.escape(n) for n in names) + r")\b", re.I)


def not_a_task(text: str) -> str:
    """Why this text is clearly not something to act on ('' when it may be): done / vague / banter / test."""
    t = " ".join((text or "").split())
    if OWN_TEST.search(t):
        return "test"
    if BANTER.match(t) or len(re.findall(r"[a-zA-Z]{2,}", t)) < 2:
        return "banter"
    if DONE.search(t):
        return "done"
    return ""


def closes(text: str, *, from_me: bool, kind: str = "text") -> str:
    """Does this later message close earlier open items in its chat? 'mine' (the user says done / sends a file or
    link), 'thanks' (the other side thanks / confirms), or ''."""
    t = " ".join((text or "").split())
    if from_me and (kind in _FILE_KIND or _LINK.search(t) or DONE.search(t)):
        return "mine"
    if not from_me and THANKS.search(t):
        return "thanks"
    return ""


def classify(text: str, *, sender: str, from_me: bool, sent: datetime, me: tuple[str, ...] = (),
             direct: bool = False, kind: str = "text", subject: str = "", trusted: bool = False,
             source: str = "whatsapp") -> list[Found]:
    """Every candidate this one message proposes (usually 0 or 1, sometimes 2), each with a confidence. `trusted`:
    college mail (rank: college mail > group announcements > casual chat)."""
    out = _classify(text, sender=sender, from_me=from_me, sent=sent, me=me, direct=direct, kind=kind,
                    subject=subject)
    why = not_a_task(f"{subject} {text}" if subject else text)
    keep = []
    for f in out:
        if f.flagged:
            f.confidence = 0.0
            keep.append(f)
            continue
        if why == "test" or (why in ("done", "banter") and f.type in ("promise", "deadline", "plan", "question",
                                                                       "mention", "decision")):
            continue  # stage 1: clearly not a task
        if f.type == "promise" and (VAGUE.search(text or "") or len(" ".join((text or "").split())) > MAX_PROMISE):
            continue  # "I'll do better next sem fs" / a long pasted text
        f.confidence = _confidence(f, source=source, trusted=trusted, direct=direct, text=text or "")
        f.ambiguous = f.ambiguous or (source == "whatsapp" and f.type in ("promise", "deadline", "plan", "question",
                                                                          "decision"))
        keep.append(f)
    return keep


def _confidence(f: Found, *, source: str, trusted: bool, direct: bool, text: str) -> float:
    """How sure the rules are (the model's judgement replaces this for chat candidates)."""
    dated = bool(f.due)
    if source == "email":
        base = {"deadline": 0.95 if trusted and dated else 0.85 if trusted else 0.75 if dated else 0.55,
                "announcement": 0.8 if trusted else 0.5, "question": 0.75, "decision": 0.6, "plan": 0.6,
                "promise": 0.65 if dated else 0.5, "mention": 0.4, "file": 0.4}
        return base.get(f.type, 0.5)
    vague = bool(VAGUE.search(text))
    base = {"deadline": 0.7 if dated else 0.45, "plan": 0.65 if dated else 0.4, "decision": 0.6,
            "question": 0.4 if f.ambiguous else 0.8 if direct else 0.75, "promise": 0.65 if dated else 0.5,
            "announcement": 0.55, "mention": 0.5, "file": 0.45}.get(f.type, 0.5)
    return round(base - (0.2 if vague else 0.0), 2)


def _classify(text: str, *, sender: str, from_me: bool, sent: datetime, me: tuple[str, ...] = (),
              direct: bool = False, kind: str = "text", subject: str = "") -> list[Found]:
    """Everything this one message means for the user (usually 0 or 1 items, sometimes 2)."""
    body = " ".join((text or "").split())
    full = f"{subject}. {body}" if subject else body
    out: list[Found] = []
    if not full.strip(". "):
        return out
    people = [] if from_me else [sender]
    if detect_injection(full):  # never acted on: kept, flagged, so "what's going on" can warn about it
        return [Found("announcement", "(suspicious instructions in this message, not followed) " + _clip(full, 70),
                      flagged=True, people=people)]
    me_rx = me_pattern(me)
    mentions_me = bool(me_rx and me_rx.search(full)) and not from_me
    if from_me:
        if _PROMISE.search(body) and _PROMISE_VERB.search(body):
            out.append(Found("promise", f"You: {_clip(body)}", due_of(body, sent)))
        return out
    if kind in _FILE_KIND or _LINK.search(body):
        what = kind if kind in _FILE_KIND else "link"
        out.append(Found("file", f"{sender} shared a {what}" + (f": {_clip(body, 80)}" if body and
                                                                 kind not in ("photo", "video") else ""),
                         people=people))
    if DEADLINE.search(full) or _DEADLINE_EXTRA.search(full):
        rx = DEADLINE if DEADLINE.search(full) else _DEADLINE_EXTRA
        out.append(Found("deadline", _clip(full), due_of(_sentence(full, rx), sent), people=people))
    elif _DECISION.search(full) and not body.rstrip().endswith("?"):
        out.append(Found("decision", f"{sender}: {_clip(body)}", due_of(_sentence(body, _DECISION), sent),
                         people=people))
    elif _PLAN.search(full) and _WHEN.search(full):
        out.append(Found("plan", f"{sender}: {_clip(body)}", due_of(body, sent), people=people))
    elif ANNOUNCEMENT.search(full) and not direct:
        out.append(Found("announcement", f"{sender}: {_clip(full)}", people=people))
    if body.rstrip().endswith("?") or re.search(r"(?i)\b(?:can you|could you|will you|did you|are you|have you)\b",
                                                 body):
        if mentions_me or direct:
            out.append(Found("question", f"{sender} asked you: {_clip(body)}", people=people))
        elif not out:
            out.append(Found("question", f"{sender} asked: {_clip(body)}", ambiguous=True, people=people))
    elif mentions_me and not any(f.type == "question" for f in out):
        out.append(Found("mention", f"{sender} mentioned you: {_clip(body)}", people=people))
    return out
