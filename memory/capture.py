"""Careful auto-capture: after a message, keep only facts the user CLEARLY stated about themselves
(plans, dates, people, preferences). Rules, not a model, so nothing is ever guessed or invented.

Never captured: questions, requests, maybes ("I think", "might", "if"), passing moods ("I'm tired"),
anything about other people's opinions, and secrets (memory/safety.py).

Also: corrections like "actually it's Jan 12" (the chat applies them to the memory it last used).
"""

import re
from datetime import date

from memory import dates
from memory.safety import refuse_reason

_QUESTION_START = re.compile(r"^(?:who|what|when|where|why|how|which|whose|is|are|am|do|does|did|can|could|would|"
                             r"will|should|shall|may|have|has)\b", re.I)
_REQUEST = re.compile(r"^(?:please|pls|can you|could you|would you|tell|send|text|message|remind|set|add|open|show|"
                      r"find|check|draft|email|write|make|give|help|let'?s|ok|okay|hey|robin|remember|note|forget|"
                      r"explain|thanks|thank you)\b", re.I)
_UNSURE = re.compile(r"\b(?:i think|i guess|i suppose|maybe|might|perhaps|probably|possibly|not sure|wondering|"
                     r"if|unless|should i|would i|could i|kind of|sort of|i wish|hypothetically|imagine)\b", re.I)
_MOOD = re.compile(r"^i(?:'m| am| feel|'m feeling| am feeling)\s+(?:so |really |very |a bit |a little |kinda |quite |"
                   r"pretty |super |totally )*(?:tired|exhausted|stressed|anxious|worried|nervous|sad|low|down|bored|"
                   r"hungry|sleepy|sick|ill|fine|ok|okay|good|great|happy|angry|annoyed|busy|done|back|here|free|"
                   r"late|lost|confused|overwhelmed|burnt out|burned out)\b", re.I)
# Passing states ("my laptop is slow today") aren't lasting facts, unless it's an event ("my exam is today").
_TRANSIENT = re.compile(r"\b(?:right now|at the moment|currently|today|tonight|this morning|this evening|rn|atm)\b", re.I)
_EVENT = re.compile(r"\b(?:exam|test|quiz|birthday|deadline|due|appointment|interview|end-?sem|mid-?sem|viva|"
                    r"presentation|submission|flight|lecture|class|lab)\b", re.I)
_OTHERS = re.compile(r"\b(?:he|she|they) (?:thinks?|says?|said|feels?)\b", re.I)

# Statements worth keeping (checked on each sentence, start of sentence).
_KEEP = [
    re.compile(r"^i (?:really |much |strongly )?(?:prefer|like|love|enjoy|hate|dislike|can't stand|cannot stand)\b"
               r" .{3,}", re.I),
    re.compile(r"^i (?:usually|always|never|normally|mostly|tend to)\b .{3,}", re.I),
    re.compile(r"^my favou?rite \w+(?: \w+)? (?:is|are)\b .{2,}", re.I),
    re.compile(r"^i(?:'m| am) allergic to\b .{2,}", re.I),
    re.compile(r"^i(?:'m| am) (?:a|an) (?!bit\b|little\b|lot\b)[a-z\- ]{3,40}$", re.I),
    re.compile(r"^i(?:'ve| have) decided\b .{3,}|^i decided\b .{3,}|^i(?:'m| am) (?:dropping|quitting)\b .{3,}", re.I),
    re.compile(r"^(?:i live|i'm from|i am from|i was born|i study|i work)\b .{3,}", re.I),
    re.compile(r"^my (?:[\w\-']+\s){0,4}?[\w\-']+ (?:is|are|was|falls|starts|ends)\b .{2,}", re.I),
]
# Plans only count with a date or time span ("I'm going to Goa in May", not "I'm going to sleep").
_PLAN = re.compile(r"^(?:i(?:'m| am) (?:going to|planning to|planning on|visiting|travelling|traveling|flying)|"
                   r"i plan to|i will|i'll|i have (?:a|an|my)|i've got (?:a|an|my))\b .{3,}", re.I)
_SPAN = re.compile(r"\b(?:this|next) (?:year|summer|winter|semester|sem|term|break|holidays?|month|week(?:end)?)\b|"
                   r"\bin (?:january|february|march|april|may|june|july|august|september|october|november|december)\b",
                   re.I)


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!;])\s+|\s+(?:and|but|so)\s+(?=i\b|my\b)", text.strip(), flags=re.I)
    return [p.strip().rstrip(".!;").strip() for p in parts if p.strip()]


def extract(message: str, today: date | None = None) -> list[str]:
    """Facts clearly stated in `message`, as short sentences ready to store. Usually an empty list."""
    today = today or date.today()
    if "?" in message or len(message) > 400:
        return []
    out = []
    for s in _sentences(message):
        if len(s) < 8 or _QUESTION_START.match(s) or _REQUEST.match(s) or _UNSURE.search(s) or _MOOD.match(s):
            continue
        if _OTHERS.search(s) or refuse_reason(s) or (_TRANSIENT.search(s) and not _EVENT.search(s)):
            continue
        keep = any(rx.match(s) for rx in _KEEP)
        if not keep and _PLAN.match(s):
            keep = bool(dates.find_date(s, today) or _SPAN.search(s))
        if keep:
            out.append(s)
    return out


# ---------------------------------------------------------------- corrections
_CORRECTION = re.compile(
    r"^\s*(?:actually|no[,.]?|nope[,.]?|sorry[,.]?|correction[:,]?|wait[,.]?|oops[,.]?|my bad[,.]?|i meant|"
    r"update[:,]?|change (?:it|that) to|it(?:'s| is| has been| got| was) (?:moved|postponed|rescheduled|changed|shifted))",
    re.I,
)


def parse_correction(message: str, today: date | None = None) -> dates.DateMatch | None:
    """'Actually it's Jan 12' / 'no, the 12th of Jan' / 'it got moved to Friday' → the new date. Else None."""
    if "?" in message or len(message) > 120 or not _CORRECTION.match(message):
        return None
    return dates.find_date(message, today or date.today())
