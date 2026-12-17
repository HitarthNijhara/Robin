"""Robin's awareness layer (Step 6.5): a timeline of what matters across the user's sources, kept up to date in the
background, answered from in the fast lane, surfaced as a short briefing and gentle nudges.

    store.py    the timeline_item table (robin.db), search, delete
    rules.py    stage 1: rules PROPOSE candidates (regex, no model), drop obvious non-tasks, give a confidence
    notes.py    daily chat notes (one per chat per day: what happened, mood, open loops, about the user), idle only
    judge.py    stage 2: the model JUDGES chat candidates in one batch (Hinglish few-shot + the user's feedback)
    indexer.py  incremental sync (`robin sync`, automatic every 20 min), completion check, the idle-only judging
    answers.py  fast-lane answers, the briefing, the nudges

Nothing here sends, deletes outside the timeline, or acts on outside text: nudges only inform.
"""

import threading
from collections.abc import Callable
from datetime import datetime

import re

from core.awareness import answers, judge
from core.awareness.indexer import SYNC_MINUTES, Indexer, Owner, ResourceGuard, SyncReport
from core.awareness.store import TimelineStore

__all__ = ["Awareness", "Owner", "SyncReport", "TimelineStore"]


def registry_caller(registry) -> tuple[Callable[..., dict], Callable[[str], bool]]:
    def call(name: str, **args) -> dict:
        tool = registry.get(name)
        if tool is None:
            raise LookupError(name)
        return tool.func(args)

    return call, lambda name: registry.get(name) is not None


class Awareness:
    def __init__(self, db, registry, embedder=None, me: tuple[str, ...] = (), now: Callable[[], datetime] | None = None,
                 owner: Owner | None = None):
        from core.when import now_local

        self.db = db
        self.registry = registry
        self.embedder = embedder
        self.me = me
        self.owner = owner or Owner(tuple(x for x in me if x))
        self.now = now or now_local
        self.store = TimelineStore(db, embedder)
        self.call, self.has = registry_caller(registry)
        self.indexer = Indexer(self.store, self.call, self.has, me, self.now, owner=self.owner)
        from core.awareness.notes import ChatNotes

        self.notes = ChatNotes(self.store, self.indexer, tuple(x for x in me if x))
        self.shown: list[int] = []  # timeline items last shown ("forget that" / "forget 2")
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()  # one sync at a time

    # ------------------------------------------------------------------ sync
    def sync(self, force: bool = True) -> SyncReport:
        """A sync the user asked for (/sync, robin sync): also reads Moodle now (else every 3 hours)."""
        with self._lock:
            return self.indexer.sync(force=force)

    def start_auto(self, minutes: float = SYNC_MINUTES, on_done: Callable[[SyncReport], None] | None = None,
                   brain=None, profile=None, guard: ResourceGuard | None = None, first_delay: float = 5.0) -> None:
        """Sync every `minutes` while Robin runs, on a daemon thread with ITS OWN database connection. The model pass
        for ambiguous items runs only when the guard allows (idle, battery ≥ 30 %, memory free)."""
        if self._thread is not None:
            return

        def loop():
            from core.db import DB

            db = DB(self.db.path)
            store = TimelineStore(db, self.embedder)
            idx = Indexer(store, self.call, self.has, self.me, self.now, owner=self.owner)
            delay = first_delay
            while not self._stop.wait(delay):
                delay = minutes * 60
                try:
                    with self._lock:
                        rep = idx.sync()
                        if brain is not None and profile is not None:
                            rep.refined = idx.refine(brain, profile, guard)
                            if (guard or ResourceGuard()).ok()[0]:  # daily chat notes: idle only (backfill: > 50 %)
                                from core.awareness.notes import ChatNotes

                                from core.brains import translate_brain
                                from core.config import get_settings

                                rep.notes = ChatNotes(store, idx, tuple(x for x in self.me if x)).run(
                                    brain, profile, reader_brain=translate_brain(get_settings(), brain))
                        if self.has("moodle_download"):  # the Moodle mirror: polite downloads; reading when idle
                            from core.moodle import mirror

                            mirror.plan_step(db, self.call, budget_s=120, max_mb=self.owner.moodle_max_mb,
                                             skip_types=self.owner.moodle_skip_types,
                                             college_domains=self.owner.college_domains)
                            mirror.download_step(db, self.call, budget_s=180, max_mb=self.owner.moodle_max_mb)
                            if (guard or ResourceGuard()).ok()[0]:
                                mirror.index_step(db, self.embedder, budget_s=120)
                            pr = mirror.progress(db)
                            if pr["pending"] or pr["planned_courses"] < pr["courses"]:
                                delay = 60  # first full mirror: come back in a minute, not 20
                    if on_done is not None:
                        on_done(rep)
                except Exception:  # never crash Robin from the background
                    from core.logs import setup_logging

                    setup_logging().exception("background sync failed")
            db.close()

        self._thread = threading.Thread(target=loop, name="robin-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------------ answering
    def answer(self, line: str) -> str | None:
        hit = answers.match(line)
        if hit is None or self.store.count() == 0 and not self.store.meta("last_sync"):
            return None if hit is None else ("I haven't read your chats and mail into my timeline yet. Run  uv run "
                                             "robin sync  (or /sync), then ask again.")
        kind, args = hit
        a = answers.answer(kind, args, self.store, self.now(), original=self.original)
        self.shown = a.ids
        return a.text

    def original(self, item) -> str:
        """The original message behind an item, read again (WhatsApp / email), one line. '' if it can't be read."""
        try:
            if item.source == "whatsapp" and self.has("wa_messages"):
                r = self.call("wa_messages", chat=str(item.ref.get("chat_id")), limit=200)
                for m in r.get("messages") or []:
                    if m.get("id") == item.ref.get("message_id"):
                        return " ".join(str(m.get("text") or "").split())[:300]
            if item.source == "email" and self.has("mail_message"):
                r = self.call("mail_message", id=int(item.ref.get("mail_id")), thread=False)
                return " ".join(str(r.get("text") or r.get("body") or "").split())[:300]
        except Exception:
            return ""
        return ""

    def brief(self, address: str = "sir") -> str:
        text, ids = answers.briefing(self.store, self.now(), address)
        if ids:
            self.shown = ids
        return text

    def seen(self) -> None:
        self.store.set_meta("last_seen", self.now().isoformat())

    def nudge(self) -> str | None:
        events = []
        try:
            if self.has("calendar_list"):
                events = self.call("calendar_list", range="the next 7 days").get("events") or []
        except Exception:
            events = []
        hit = answers.nudge(self.store, self.now(), events)
        return hit[0] if hit else None

    # ------------------------------------------------------------------ feedback on shown items
    _DONE = re.compile(r"^\s*(?:(?:it'?s|that'?s|those are|these are|all|mark(?: it| that| them)?)\s+)?(?:(?:number |no\.? ?)?"
                       r"(?P<n>\d{1,2}(?:\s*(?:,|and)\s*\d{1,2})*)\s+(?:is |are )?)?(?:done|finished|completed|"
                       r"ho gaya|kar diya|sorted)(?: already)?(?: \d{1,2})?\s*[.!]*\s*$", re.I)
    _NOT_TASK = re.compile(r"^\s*(?:(?:number |no\.? ?)?(?P<n>\d{1,2}(?:\s*(?:,|and)\s*\d{1,2})*)\s+)?(?:is |are |that'?s |"
                           r"it'?s |those are )?(?:not a task|not tasks|not mine|not for me|not important|irrelevant|"
                           r"ignore (?:that|it|this|those))(?: \d{1,2})?\s*[.!]*\s*$", re.I)
    _IGNORE = re.compile(r"^\s*(?:please\s+)?(?:ignore|mute|stop tracking|never show(?: me)?)\s+(?:(?:the\s+)?"
                         r"(?:group|chat|person)\s+)?(?:from\s+)?(?P<who>(?!that\b|it\b|this\b|those\b)[^\d][\w .'&@-]{1,40}?)"
                         r"(?:\s+(?:group|chat))?(?: from now on| in (?:the )?(?:briefing|timeline))?\s*[.!]*\s*$", re.I)

    def feedback(self, line: str) -> str | None:
        """Right after a briefing / timeline answer: "done" / "2 is done", "not a task" / "3 not a task",
        "ignore <person/group>". Stored, and reused as few-shot examples for the next judging. None if not feedback."""
        m = self._IGNORE.match(line)
        if m:
            who = m.group("who").strip()
            judge.log_label(None, "ignore", line, self.me, (who, *self._known_names()))
            n = self.indexer.ignore(who)
            self.shown = [i for i in self.shown if self.store.get([i])]
            return f"I'll ignore {who} from now on" + (f" (removed {n} item{'s' if n != 1 else ''})." if n else ".")
        for rx, label in ((self._DONE, "done"), (self._NOT_TASK, "not a task")):
            m = rx.match(line)
            if not m or not self.shown:
                continue
            nums = [int(x) for x in re.findall(r"\d+", line)]
            ids = [self.shown[k - 1] for k in nums if 1 <= k <= len(self.shown)] if nums else \
                self.shown[:1] if len(self.shown) == 1 else []
            if not ids:
                return "Which one? Say the number, like \"2 is done\" or \"3 is not a task\"."
            items = self.store.get(ids)
            for it in items:
                judge.add_feedback(self.store, it.summary, label)
                judge.log_label(it, label, line, self.me, self._known_names())
            if label == "done":
                self.store.mark_done(ids)
            else:
                self.store.delete(ids)
            self.shown = [i for i in self.shown if i not in ids]
            what = "Marked done" if label == "done" else "Noted: not a task. Removed"
            return f"{what}: {len(items)} item{'s' if len(items) != 1 else ''}. I'll remember that for next time."
        return None

    def _known_names(self) -> tuple[str, ...]:
        """Every person / chat name in the timeline (so the labels file masks names mentioned inside the text)."""
        import json as _json

        names = set()
        for r in self.store.conn.execute("SELECT people, thread_name FROM timeline_item ORDER BY id DESC LIMIT 2000"):
            names.update(_json.loads(r["people"] or "[]"))
            if r["thread_name"]:
                names.add(r["thread_name"])
        return tuple(n for n in names if n)

    def forget_shown(self, which: list[int] | None = None) -> int:
        """Delete the items last shown (all, or by their position 1-based)."""
        ids = self.shown if not which else [self.shown[i - 1] for i in which if 1 <= i <= len(self.shown)]
        n = self.store.delete(ids)
        self.shown = [i for i in self.shown if i not in ids]
        return n


KIND_ROUTE = {"due": "due", "questions": "asked", "promises": "promises", "plans": "plans", "forgetting": "forgetting",
              "brief": "going_on", "search": "said_about"}


def timeline_tool(aw: "Awareness"):
    """The model's way into the timeline (the fast lane answers the common phrasings without it)."""
    from core.tools.base import Tool, params

    S = {"type": "string"}

    def run(a: dict) -> dict:
        if aw.store.count() == 0 and not aw.store.meta("last_sync"):
            return {"items": [], "note": "The timeline hasn't been synced yet: tell the user to run 'uv run robin "
                                         "sync' (or /sync)."}
        kind = KIND_ROUTE.get(str(a.get("kind") or "search").lower(), "said_about")
        args = {"who": str(a.get("person") or ""), "topic": str(a.get("query") or ""),
                "when": str(a.get("when") or ""), "when2": "", "when3": str(a.get("when") or "")}
        if kind == "said_about" and not args["who"]:
            items = aw.store.search(args["topic"], limit=8)
            aw.shown = [i.id for i in items]
            return {"count": len(items), "items": [answers.line(i)[2:] for i in items]}
        out = answers.answer(kind, args, aw.store, aw.now(), original=aw.original)
        aw.shown = out.ids
        return {"count": len(out.ids), "answer": out.text}

    return Tool(
        "timeline_search", "What's going on across the user's WhatsApp, email, calendar, reminders and saved notes "
        "(Robin's synced timeline, with real dates). Use this for: what's due, anything I'm forgetting, did anyone ask "
        "me something, what did I promise, plans, what did <person> say about <topic>, catch me up. Not for one chat or one "
        "email (use messages_read). kind: due / "
        "questions / promises / plans / forgetting / brief / search",
        params({"kind": {**S, "enum": list(KIND_ROUTE)}, "query": {**S, "description": "topic words (search)"},
                "person": {**S, "description": "who said it, as the user said it"},
                "when": {**S, "description": "today / tomorrow / this week / next week"}}),
        "read", run, outside_content=True, group="memory",
        tags=["due", "deadline", "forgetting", "forget", "promise", "promised", "asked", "plans", "timeline",
              "going on", "brief"])
