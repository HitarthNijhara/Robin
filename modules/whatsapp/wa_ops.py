"""What the WhatsApp module can do (the MCP server and the tests call these). Reading never changes anything.

Sending rules, enforced HERE as well as in Robin's safety gate:
- only after the user's full "yes" in Robin's preview (core/actions/confirm.strict_yes; the gate calls this only then)
- dry run on: only a test to the user's OWN number ("Message yourself" chat) really goes out
- groups: Robin only opens WhatsApp's own chat picker with the text filled in; the user picks the group and presses
  Send. Never automatic, never in dry run.
- text only: media is never sent.
"""

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

from wa_db import ChatDB, DbUnavailable
from wa_errors import WaError
from wa_send import digits


class WaOps:
    def __init__(self, db: ChatDB, sender, *, dry_run: bool = True, self_phones: list[str] | None = None):
        self.db = db
        self.sender = sender
        self.dry_run = dry_run
        self.self_phones = [digits(p) for p in (self_phones or []) if digits(p)]

    def status(self) -> dict:
        try:
            info = self.db.check()
            return {"access": "granted", **info}
        except DbUnavailable as e:
            return {"access": e.kind, "problem": str(e)}

    def chats(self, unread_only: bool = False, limit: int = 20) -> dict:
        items = self.db.chats(unread_only=unread_only, limit=limit)
        return {"count": len(items), "chats": items}

    def find_chats(self, ref) -> list[dict]:
        """Every chat (read, unread or archived) that matches `ref`, best first, each with a 0-1 `score`. By id, by
        phone number, then FUZZY by name: any words are taken as a name ("zibble zibble"), typos allowed."""
        chats = self.db.chats(limit=10_000)
        r = str(ref or "").strip()
        if r.isdigit() and len(r) < 7:
            hit = [c for c in chats if c["id"] == int(r)]
            if hit:
                return [{**hit[0], "score": 1.0}]
        d = digits(r)
        if len(d) >= 7:
            hit = [c for c in chats if c["phone"] and digits(c["phone"]).endswith(d[-10:])]
            if hit:
                return [{**hit[0], "score": 1.0}]
        want = norm_name(r)
        if not want:
            return []
        scored = [(name_score(want, norm_name(c["name"])), c) for c in chats]
        scored = sorted(((sc, c) for sc, c in scored if sc >= 0.6), key=lambda x: -x[0])
        return [{**c, "score": round(sc, 2)} for sc, c in scored]

    def find(self, chat) -> dict:
        """{"matches": up to 3 chats, "ambiguous": True when 2-3 are about as good (Robin asks which)}."""
        found = self.find_chats(chat)
        if not found:
            return {"matches": [], "ambiguous": False}
        top = found[0]["score"]
        close = [c for c in found if c["score"] >= top - 0.05][:3]
        return {"matches": close if len(close) > 1 else found[:1], "ambiguous": len(close) > 1}

    def find_chat(self, ref) -> dict:
        """The best chat for `ref` (by id, number or fuzzy name)."""
        found = self.find_chats(ref)
        if not found:
            raise WaError(f"no chat matches \"{str(ref or '').strip()}\"")
        return found[0]

    def messages(self, chat, limit: int = 30, since_hours: float = 0, since: str = "", until: str = "") -> dict:
        """Messages of one chat; `since`/`until` are ISO times (e.g. today = since local midnight)."""
        c = self.find_chat(chat)
        if since_hours and not since:
            since = (datetime.now(timezone.utc) - timedelta(hours=since_hours)).isoformat()
        msgs = self.db.messages(c["id"], limit=limit, since=since, until=until)
        return {"chat": c, "count": len(msgs), "messages": msgs}

    def search(self, text: str = "", sender_phone: str = "", days: int = 30, limit: int = 20) -> dict:
        since = (datetime.now(timezone.utc) - timedelta(days=max(1, days))).isoformat()
        found = self.db.search(text=text, sender_phone=sender_phone, since=since, limit=limit)
        return {"count": len(found), "messages": found}

    def sent(self, limit: int = 300) -> dict:
        items = self.db.sent(limit=limit)
        return {"count": len(items), "messages": items}

    def send(self, text: str, phone: str = "", group: str = "", test_to_self: bool = False) -> dict:
        if not (text or "").strip():
            raise WaError("there's no text to send")
        if group:
            if self.dry_run:
                raise WaError("dry run is on, so nothing is sent to groups")
            out = self.sender.open_picker(text)
            return {**out, "group": group, "note": f"WhatsApp's chat picker is open with your text: pick \"{group}\" "
                                                   "and press Send yourself."}
        d = digits(phone)
        if not d:
            raise WaError("there's no phone number to send to")
        mine = any(d.endswith(s[-10:]) or s.endswith(d[-10:]) for s in self.self_phones)
        if test_to_self and not mine:
            raise WaError("a test can only go to your own number (set it with  uv run robin setup whatsapp)")
        if self.dry_run and not (test_to_self and mine):
            raise WaError("dry run is on, so nothing is sent (only a test to your own number is allowed)")
        try:  # the chat's name, for the title check before Send is pressed
            names = [self.find_chat(phone)["name"]]
        except WaError:
            names = []
        try:
            out = self.sender.send_to_chat(phone, text, names=names,
                                           verify=lambda: self.sent_recently(phone, text))
        except Exception:  # whatever happened: the database says what really went out
            out = {"status": "sent", "to": phone, "verified": True} if self.sent_recently(phone, text) else {
                "status": "unsure", "to": phone}
        return out

    def sent_recently(self, phone: str, text: str, seconds: int = 60) -> bool:
        """Is this exact text in that chat from the user within the last ~60 s? (honest send results)"""
        since = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
        try:
            c = self.find_chat(phone)
        except WaError:
            return False
        want = " ".join((text or "").split())
        return any(m["from_me"] and " ".join(m["text"].split()) == want
                   for m in self.db.messages(c["id"], limit=20, since=since))

    def _my_last(self, phone: str) -> tuple:
        """(id, text) of the user's newest message in that chat (to verify a send landed)."""
        try:
            c = self.find_chat(phone)
            mine = [m for m in self.db.messages(c["id"], limit=10) if m["from_me"]]
            return (mine[-1]["id"], mine[-1]["text"].strip()) if mine else (0, "")
        except WaError:
            return (0, "")


_NOISE = re.compile(r"\b(?:the|my|our|group|grp|chat|on whats ?app|whats ?app|today|yesterday|this week)\b", re.I)


def norm_name(text: str) -> str:
    """'Zibble Zibble 🌸' → 'zibble zibble' (emoji, punctuation and filler words like 'group' removed)."""
    t = "".join(ch for ch in unicodedata.normalize("NFKC", text or "") if ch.isalnum() or ch.isspace())
    return re.sub(r"\s+", " ", _NOISE.sub(" ", t.lower())).strip()


def name_score(want: str, name: str) -> float:
    """How well what the user said matches a chat name (0-1). Whole words beat parts of words; typos are allowed,
    and each word of the name can match only one word of what was said."""
    if not want or not name:
        return 0.0
    if want == name:
        return 1.0
    if name.startswith(want + " "):
        return 0.92
    if f" {want} " in f" {name} ":
        return 0.9
    wt, nt = want.split(), name.split()
    if all(w in nt for w in wt):
        return 0.88
    if name.startswith(want) or want in name:
        return 0.8  # part of a word ("class" in "classmate")
    free, per = list(nt), []
    for w in wt:  # one-to-one: a name word is used once
        best = max(free, key=lambda n: SequenceMatcher(None, w, n).ratio(), default="")
        per.append(SequenceMatcher(None, w, best).ratio() if best else 0)
        if best:
            free.remove(best)
    token = sum(per) / len(per) if per else 0
    whole = SequenceMatcher(None, want, name).ratio()
    return max(token * 0.85 if token >= 0.8 else 0, whole * 0.8 if whole >= 0.75 else 0)
