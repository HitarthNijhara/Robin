"""One-line email summaries without a model: who sent it, the point in one sentence, and any deadline / date /
action ("Lab-1 (Biomolecules) due Fri 18 Dec, 11:59 PM"). Used by "my last 5 emails" and "summarise my X email".
"""

import re
from datetime import datetime

from core.mail import triage
from core.mail.text import norm_subject, split_signature, strip_quoted

_GREETING = re.compile(r"^\s*(?:hi|hello|hey|dear|respected|good (?:morning|afternoon|evening)|greetings)\b[^\n]{0,60}$",
                       re.I)
_PLEASANTRY = re.compile(r"^\s*(?:i hope (?:this|you|my)|hope you|thanks? (?:you )?for (?:your|the) (?:mail|email|"
                         r"message)|greetings|how are you)\b", re.I)
_WHAT_DUE = re.compile(r"^(?:the\s+)?(?P<what>.{3,80}?)\s+(?:is|are|will be|has been)?\s*(?:due|deadline)\b", re.I)
MAX_WORDS = 28


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def point(text: str, subject: str = "") -> str:
    """The email's point in one sentence (greeting, pleasantries and signature skipped)."""
    body, _ = split_signature(strip_quoted(text or ""))
    for s in _sentences(body):
        if _GREETING.match(s) or _PLEASANTRY.match(s) or len(s.split()) < 4:
            continue
        words = s.split()
        return s if len(words) <= MAX_WORDS else " ".join(words[:MAX_WORDS]).rstrip(",;:") + "…"
    return norm_subject(subject).capitalize() if subject else ""


def due(deadline_text: str, subject: str = "", sent: str = "") -> str:
    """'Lab-1 (Biomolecules) due Fri 18 Dec, 11:59 PM' from the deadline sentence ('' when there's no date)."""
    if not deadline_text:
        return ""
    from core.when import now_local, parse

    try:
        base = datetime.fromisoformat((sent or "").replace("Z", "+00:00")).astimezone(now_local().tzinfo)
    except ValueError:
        base = now_local()
    w = parse(deadline_text, base)
    if w is None:
        return ""
    m = _WHAT_DUE.match(deadline_text.strip())
    what = m.group("what").strip(" ,") if m else (re.sub(r"(?i)^(?:re|fwd?)\s*:\s*", "", subject).strip() or "It")
    what = re.sub(r"(?i)\s+(?:for|in)\s+[A-Z][\w+#]*(?: [A-Z][\w+#]*)* \([A-Z]{2,4}\s?-?\d{3}[A-Z]?\)$", "", what)
    when = f"{w.start.strftime('%a')} {w.start.day} {w.start.strftime('%b')}"
    if w.has_time:
        when += ", " + w.start.strftime("%-I:%M %p")
    return f"{what} due {when}"


def action(text: str) -> str:
    """What they ask the user to do, if they ask anything (one sentence)."""
    body, _ = split_signature(strip_quoted(text or ""))
    for s in _sentences(body):
        if (s.endswith("?") and re.search(r"\byou(?:r)?\b", s, re.I)) or triage._ASK.search(s):
            return s if len(s.split()) <= MAX_WORDS else " ".join(s.split()[:MAX_WORDS]) + "…"
    return ""


def line(e: dict) -> str:
    """'1. Prof. Placeholder (professor): <point> · Assignment 3 due Fri 18 Dec, 5:00 PM'."""
    extra = [x for x in (e.get("due"), f"asks: {e['action']}" if e.get("action") and e.get("action") != e.get("point")
                         else "") if x]
    warn = "  WARNING: suspicious, not acted on" if e.get("warning") else ""
    return (f"{e['n']}. {e['from']} ({'contact' if e.get('who') == 'other' else e.get('who', '')}): "
            f"{e.get('point') or e.get('subject') or '(no subject)'}" + "".join(f" · {x}" for x in extra) + warn)
