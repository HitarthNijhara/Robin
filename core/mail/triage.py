"""Which emails matter: important flags (deadline, announcement, approval, direct question to the user) and
emails still awaiting the user's reply. Pure Python, no model: fast and testable with fake emails.

Step 8 plugs in here: `flags()` returns the deadline sentence (`deadline_text`) so the inbox-to-tracker skill can turn
it into a deadline row + reminder.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from core.mail.text import norm_subject, strip_quoted
from core.security.untrusted import detect_injection

_DAYS = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
DEADLINE = re.compile(rf"\b(?:due(?: on| by| date)?|deadline|submit(?:ted)? (?:it |them )?(?:by|before|on)|submission|"
                      rf"last date|no later than|extended (?:to|till|until)|by {_DAYS}|before {_DAYS}|"
                      rf"by (?:tomorrow|tonight|end of (?:the )?day|eod))\b", re.I)
ANNOUNCEMENT = re.compile(r"\b(?:announce(?:d|ment)?|notice|circular|schedule|timetable|postponed|cancel(?:l)?ed|"
                          r"rescheduled|moved to|dear (?:students|all|everyone)|all students|important update)\b", re.I)
APPROVAL = re.compile(r"\b(?:approved|approval|sanctioned|granted|accepted|rejected|declined|permission|"
                      r"you can submit|is fine|go ahead)\b", re.I)
_QUESTION_START = re.compile(r"^\s*(?:could|can|would|will|do|did|are|is|have|has|when|what|where|which|why|how|"
                             r"please (?:confirm|let me know|reply|send|share|check))\b", re.I)
_ASK = re.compile(r"\b(?:could you|can you|would you|will you|please (?:confirm|let me know|reply|send|share|check)|"
                  r"let me know|get back to me|awaiting your)\b", re.I)
_BULK = re.compile(r"^\s*(?:dear|hi|hello|hey)\s+(?:all|everyone|students|team|members|folks|guys)\b", re.I | re.M)
WEIGHT = {"professor": 3.0, "TA": 2.5, "admin": 2.0, "club": 1.0, "friend": 1.0, "family": 1.0, "other": 0.0}
SUSPICIOUS_LINK = re.compile(r"\b(?:click (?:this|the|here|on)|verify your (?:account|password|identity)|"
                             r"confirm your (?:password|account)|account will be (?:closed|suspended|locked))\b", re.I)


@dataclass
class Triage:
    flags: list[str] = field(default_factory=list)
    important: bool = False
    why: str = ""
    deadline_text: str = ""
    question: bool = False
    suspicious: list[str] = field(default_factory=list)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def direct_question(body: str, to_me: bool = True) -> bool:
    """Someone asked THE USER something (not a mailing list, not a rhetorical line in a newsletter)."""
    text = strip_quoted(body or "")
    if not to_me or _BULK.search(text):
        return False
    for s in _sentences(text):
        if s.endswith("?") and (re.search(r"\byou(?:r)?\b", s, re.I) or _QUESTION_START.match(s)):
            return True
        if _ASK.search(s):
            return True
    return False


def flags(subject: str, body: str, category: str = "other", *, to_me: bool = True, unread: bool = False) -> Triage:
    text = f"{subject}\n{strip_quoted(body or '')}"
    t = Triage()
    for s in _sentences(strip_quoted(body or "")) + [subject or ""]:  # the body's sentence first (it has the date)
        if DEADLINE.search(s):
            t.deadline_text = t.deadline_text or s[:200]
    if t.deadline_text:
        t.flags.append("deadline")
    if ANNOUNCEMENT.search(text):
        t.flags.append("announcement")
    if APPROVAL.search(text):
        t.flags.append("approval")
    t.question = direct_question(body, to_me)
    if t.question:
        t.flags.append("question for you")
    hits = detect_injection(text)
    if SUSPICIOUS_LINK.search(text):
        hits.append("asks you to click a link / verify an account")
    if hits:
        t.suspicious = hits
        t.flags.append("suspicious")
    score = WEIGHT.get(category, 0.0) + (0.5 if unread else 0.0)
    score += 3 if "deadline" in t.flags else 0
    score += 2 if "approval" in t.flags else 0
    score += 2 if t.question else 0
    score += 1.5 if "announcement" in t.flags else 0
    real_flags = [f for f in t.flags if f != "suspicious"]
    t.important = not t.suspicious and bool(real_flags) and (score >= 3.5 or (t.question and category != "other"))
    if t.important:
        t.why = ", ".join(real_flags) + (f" from a {category}" if category not in ("other", "friend") else "")
    return t


def _when(iso: str) -> datetime:
    try:
        d = datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def awaiting(inbox: list[dict], sent: list[dict], me: list[str]) -> list[dict]:
    """Inbox emails that asked the user something and got no reply: Mail's 'replied' flag is off AND nothing was sent
    to that person (or with that subject) afterwards. inbox items need: from_email, subject, date, replied, body,
    to; sent items: to (addresses), subject, date."""
    me = [m.lower() for m in me]
    out = []
    for m in inbox:
        if m.get("replied") or m.get("suspicious"):
            continue
        to = [a.lower() for a in m.get("to") or []]
        to_me = not me or not to or any(a in me for a in to)
        if not direct_question(m.get("body") or "", to_me):
            continue
        when, key, who = _when(m.get("date", "")), norm_subject(m.get("subject", "")), (m.get("from_email") or "").lower()
        answered = any(_when(s.get("date", "")) > when and (
            (key and norm_subject(s.get("subject", "")) == key) or who in [a.lower() for a in s.get("to") or []])
            for s in sent)
        if not answered:
            out.append(m)
    return out
