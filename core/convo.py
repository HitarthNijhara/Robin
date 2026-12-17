"""The conversation tracker (Step 6.5, B1): what the conversation is about RIGHT NOW, kept per chat session, so a
follow-up is resolved in code BEFORE the model ever sees it.

Real failure it fixes: after "summarise zibble zibble group chat's yesterday's messages" the follow-ups "what about the
day before", "the day before this day", "previous 2 days" and "monday?" reached the model with no tool, and it
invented summaries, day labels and dates. Now each of them becomes a real read of the right local days.

State: the current topic (a chat, a person, an email, an event), the days being discussed, the last list shown (so
"1" / "that one" / "it" resolve) and the last action. `resolve(line, state, today)` turns a follow-up into a
`FollowUp` (or None when the line is a new request).
"""

import re
from dataclasses import dataclass, field
from datetime import date

from core import days as daysmod


@dataclass
class Topic:
    kind: str  # chat / person / email / event / timeline
    name: str
    channel: str = "whatsapp"


@dataclass
class Entity:
    """One thing Robin showed or is talking about, with its REAL id (never made up by the model)."""
    kind: str  # file / email / chat / person / deadline / tracker_row / course / timeline / event
    id: str
    label: str
    meta: dict = field(default_factory=dict)


@dataclass
class Shown:
    """A numbered list exactly as Robin showed it ("list them" prints this again, never a regenerated one)."""
    kind: str  # files / emails / chats / deadlines / tracker / courses / timeline / events
    items: list[Entity]
    title: str = ""
    query: str = ""

    def lines(self) -> list[str]:
        return [f"{n}. {e.label}" + (f" ({e.meta['detail']})" if e.meta.get("detail") else "")
                for n, e in enumerate(self.items, 1)]


@dataclass
class ConversationState:
    topic: Topic | None = None
    days: list[date] = field(default_factory=list)  # the local days being discussed (oldest first)
    last_list: list[str] = field(default_factory=list)  # names/ids last shown, in order
    last_list_kind: str = ""  # chats / emails / timeline
    last_action: str = ""  # e.g. "read chat", "summary", "draft", "timeline"
    # the working set (the context layer, core/context): every list shown + the thing being talked about
    shown: list[Shown] = field(default_factory=list)  # most recent last (kept: 6)
    active: Entity | None = None
    verb: str = ""  # the last thing done to it: search / open / summarise / read / list
    results: list[str] = field(default_factory=list)  # one-line summaries of the last 3 answers
    choices: Shown | None = None  # "Which one: 1. … 2. …" waiting for the user's pick

    def show(self, kind: str, items: list[Entity], title: str = "", query: str = "") -> Shown | None:
        if not items:
            return None
        s = Shown(kind, list(items), title, query)
        self.shown = [x for x in self.shown if x is not s][-5:] + [s]
        self.last_list, self.last_list_kind = [e.label for e in items], kind
        if len(items) == 1:
            self.active = items[0]
        return s

    def focus(self, entity: Entity, verb: str = "") -> None:
        self.active = entity
        if verb:
            self.verb = verb

    def note(self, summary: str) -> None:
        if summary:
            self.results = (self.results + [summary.strip().splitlines()[0][:160]])[-3:]

    def latest(self, kinds: tuple[str, ...] = ()) -> Shown | None:
        for s in reversed(self.shown):
            if not kinds or s.kind in kinds:
                return s
        return None

    def on_chat(self, name: str, days: list[date] | None, action: str = "read chat") -> None:
        self.topic = Topic("chat", name, "whatsapp")
        if days:
            self.days = list(days)
        self.last_action = action

    def on_email(self, ref: str) -> None:
        self.topic = Topic("email", ref, "email")
        self.last_action = "read email"

    def on_list(self, kind: str, names: list[str]) -> None:
        self.last_list, self.last_list_kind = list(names), kind
        if kind == "chats":
            self.show("chats", [Entity("chat", n, n) for n in names], "Chats")


@dataclass
class FollowUp:
    kind: str  # days (same topic, new days) / switch (new chat or person, same days) / read / reply / pick
    days: list[date] = field(default_factory=list)
    name: str = ""
    text: str = ""


# words that wrap a follow-up without changing it: "what about …", "and …?", "how about …", "ok and …"
_WRAP = re.compile(r"^(?:(?:ok(?:ay)?|and|so|hmm|then|also|now|robin)[,\s]+)*(?:(?:what|how) about|what of|and(?: for| on)?|"
                   r"same for|now(?: for)?|for|on|then|also|what happened(?: on)?|anything(?: on)?|"
                   r"(?:what|anything) (?:on|from|for))?\s*", re.I)
_TAIL = re.compile(r"[\s,]*(?:then|too|as well|also|please|instead)?\s*[?.!]*\s*$", re.I)
_READ_IT = re.compile(r"^(?:ok(?:ay)?[,\s]+)?(?:read|open|show(?: me)?) (?:it|that|that one|this|this one|the whole (?:thing|chat))"
                      r"(?: (?:in full|fully|out))?[\s?.!]*$", re.I)
_REPLY = re.compile(r"^(?:ok(?:ay)?[,\s]+)?(?:reply|respond|answer)(?: to)? (?:that|it|them|this|him|her)"
                    r"(?:\s*(?:,|:|saying|that|with)\s*(?P<text>.+))?$", re.I)
_PICK = re.compile(r"^(?:the )?(?:(?P<n>\d{1,2})|(?P<o>first|second|third|fourth|fifth|last))(?: one)?[\s?.!]*$", re.I)
_NOT_NAME = re.compile(r"\b(?:it|that|this|them|me|you|why|how|what|when|who|yes|no|thanks?|ok|okay|sure|"
                       r"email|mail|inbox|calendar|reminder|weather|time|battery|volume|send|draft|remind|"
                       r"schedule|forget|remember|undo|stop|help)\b", re.I)


def _core(line: str) -> str:
    s = " ".join(line.strip().split())
    s = _WRAP.sub("", s, count=1)
    return _TAIL.sub("", s).strip()


def resolve(line: str, state: ConversationState, today: date) -> FollowUp | None:
    """A follow-up to the current topic, resolved in code; None if `line` is a new request."""
    if state.topic is None:
        return None
    if len(line.split()) > 9:
        return None  # long messages are new requests
    if _READ_IT.match(line.strip()):
        return FollowUp("read", list(state.days), state.topic.name)
    m = _REPLY.match(line.strip())
    if m and state.topic.kind in ("chat", "person", "email"):
        return FollowUp("reply", [], state.topic.name, (m.group("text") or "").strip())
    core = _core(line)
    if not core:
        return None
    rel = daysmod.relative(core, state.days, today)
    if rel:
        return FollowUp("days", rel, state.topic.name)
    hit = daysmod.find_past(core, today)
    if hit is not None:
        found, words = hit
        rest = " ".join(core.replace(words, " ", 1).split()).strip(" ,?.!")
        if not rest:  # nothing but a day: same topic, new days
            return FollowUp("days", found, state.topic.name)
    # "what about Riya?" / "and the CS101 group?": same days, another chat or person
    if state.topic.kind in ("chat", "person") and re.match(r"^(?:(?:what|how) about|and(?: for)?|same for|now)\b", line.strip(),
                                                            re.I):
        name = core
        found = daysmod.find_past(name, today)
        new_days = list(state.days)
        if found:
            new_days = found[0]
            name = " ".join(name.replace(found[1], " ", 1).split())
        name = re.sub(r"(?i)^(?:the|my|our)\s+|\s+(?:group|chat|grp)$", "", name).strip(" ,?.!'")
        if name and not _NOT_NAME.search(name) and len(name.split()) <= 4:
            return FollowUp("switch", new_days, name)
    return None


def say_days(found: list[date], today: date, hour: int) -> str:
    """How a range is named back to the user. Between 00:00 and 04:00 the real date is always stated."""
    label = daysmod.labels(found)
    if len(found) == 1 and hour >= 4:
        d = found[0]
        if d == today:
            return f"today ({label})"
        if (today - d).days == 1:
            return f"yesterday ({label})"
    return label
