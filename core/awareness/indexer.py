"""The awareness indexer: `robin sync` and the automatic sync while Robin is running (every SYNC_MINUTES).

Two stages: rules PROPOSE candidates (rules.py), the model JUDGES chat candidates in one batch when idle
(judge.py, `refine`). The user's own tests ("[Robin test]" mail, mail to themselves, the "Message yourself" chat) and
anyone/any chat the user said to ignore are skipped. A later "done" / "kar diya" / a file sent / "thanks" in the same
chat closes the earlier promise or task (completion check).

Incremental: each source keeps a cursor (the newest time already read) in memory_meta, so a sync only reads what
arrived since the last one (first run: the last FIRST_DAYS days). Rules and regex decide what each message means
(core/awareness/rules.py); the model is used ONLY for batches of ambiguous items, ONLY when the user is idle, NEVER on
battery below 30 %, and only if the resource guard says the Mac has room (`refine`).

Skipped unless the user opts the chat in (/timeline include <chat>): muted, archived, channel and big/broadcast
groups. Reports counts and time only, never content.

Sources come through Robin's own tools (`call(name, **args)`): the WhatsApp and Mail modules (read-only), the macOS
module (calendar, reminders) and the memory table. A source that isn't connected is skipped.
"""

import json
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from core.awareness import judge, rules
from core.awareness.store import Item, TimelineStore

SYNC_MINUTES = 20  # automatic sync while Robin is open (15-30 min)
FIRST_DAYS = 14
REFINE_BATCH = 20
MIN_BATTERY = 30
IDLE_SECONDS = 120
MAIL_RESYNC = "mail_resync_v2"
REJUDGE = "rejudge_v1"  # one-time: every item stored before the smarter rules goes through them again
REJUDGE_BATCHES = 25  # `robin sync --rejudge`: up to 25 × 20 items judged by the model right away  # one-time: read the last FIRST_DAYS days of mail again with the new rules
BODY_FETCHES = 12  # per sync: deadline mails whose preview has no date get their full text read (read-only)
MOODLE_HOURS = 3  # Moodle is read gently: every 3 hours (and on /sync)
MOODLE_BUDGET = 40.0  # seconds for the quick Moodle part of a sync (well under a module call's 60 s limit)
OCR_PHOTOS = 20  # per sync: WhatsApp photos read with on-device OCR (Apple Vision), skipped on low battery
OCR_MAILS = 8  # per sync: emails whose image attachments are read with on-device OCR
_IMAGE_HINT = re.compile(r"\b(?:poster|notice|circular|attached|attachment|pfa|find attached|screenshot|image|"
                         r"brochure|flyer|timetable|schedule)\b", re.I)
_COLLEGE_TLD = re.compile(r"(?:\.edu|\.ac\.[a-z]{2}|\.edu\.[a-z]{2})$", re.I)


@dataclass
class Owner:
    """Who the user is, for telling their own tests and mail-to-self apart (from the profile, never hardcoded)."""
    names: tuple[str, ...] = ()
    emails: tuple[str, ...] = ()
    college_domains: tuple[str, ...] = ()
    phone: str = ""
    moodle_max_mb: float = 50.0
    moodle_skip_types: tuple[str, ...] = ("video", "audio", "archive")

    @classmethod
    def from_profile(cls, p) -> "Owner":
        return cls(tuple(x for x in (p.first_name, p.nickname) if x), tuple(a.lower() for a in p.mail_addresses),
                   tuple(d.lower().lstrip("@") for d in p.mail_college_domains), p.whatsapp_number or "",
                   float(p.moodle_max_mb), tuple(p.moodle_skip_types))

    def college(self, addr: str) -> bool:
        dom = (addr or "").lower().rsplit("@", 1)[-1]
        return bool(dom) and (bool(_COLLEGE_TLD.search(dom)) or any(dom == d or dom.endswith("." + d)
                                                                     for d in self.college_domains))


def _dt(iso: str) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


@dataclass
class SyncReport:
    seconds: float = 0.0
    read: dict = field(default_factory=dict)  # source -> messages/events read
    added: dict = field(default_factory=dict)  # source -> new timeline items
    skipped_chats: int = 0
    errors: dict = field(default_factory=dict)  # source -> short reason (no content)
    refined: int = 0
    ocr: int = 0  # images read with on-device OCR (counts only)
    rejudged: dict = field(default_factory=dict)  # the one-time re-judge of old items (counts only)
    notes: dict = field(default_factory=dict)  # daily chat notes written in the background pass (counts only)
    moodle: dict = field(default_factory=dict)  # what the Moodle sync stored (counts only)

    def line(self) -> str:
        parts = [f"{s} {self.read.get(s, 0)} read → {self.added.get(s, 0)} new" for s in self.read]
        out = f"Synced in {self.seconds:.1f} s: " + ("; ".join(parts) if parts else "no sources connected")
        if self.skipped_chats:
            out += f" ({self.skipped_chats} muted/big chats skipped)"
        if self.moodle:
            m = self.moodle
            past = f" ({m['past_courses']} past)" if m.get("past_courses") else ""
            out += (f"; Moodle{' (partial, continuing in background)' if m.get('continuing') else ''}: "
                    f"{m.get('courses', 0)} courses{past}, {m.get('deadlines', 0)} deadlines "
                    f"({m.get('upcoming', 0)} upcoming, {m.get('not_submitted', 0)} not submitted), "
                    f"{m.get('grades', 0)} grades → timeline {m.get('new_items', 0)} new, "
                    f"{m.get('updated_items', 0)} updated")

        if self.ocr:
            out += f"; {self.ocr} image(s) read on-device"
        if self.rejudged:
            out += "; old items re-checked: " + rejudge_line(self.rejudged)
        if self.refined:
            out += f"; {self.refined} unclear item(s) sorted by the model"
        if self.notes.get("written"):
            out += f"; {self.notes['written']} chat note(s) written"
        if self.errors:
            out += ". Not read: " + ", ".join(f"{k} ({v})" for k, v in self.errors.items())
        return out + "."


class ResourceGuard:
    """Is it OK to run the model in the background? Idle user, battery ≥ 30 % or charging, enough free memory."""

    def __init__(self, idle_seconds: Callable[[], float] | None = None, battery: Callable[[], tuple] | None = None,
                 free_gb: Callable[[], float] | None = None):
        self.idle_seconds = idle_seconds or _hid_idle_seconds
        self.battery = battery or _battery
        self.free_gb = free_gb or _free_gb

    def ok(self) -> tuple[bool, str]:
        pct, plugged = self.battery()
        if pct is not None and not plugged and pct < MIN_BATTERY:
            return False, f"battery {pct:.0f}%"
        if self.idle_seconds() < IDLE_SECONDS:
            return False, "you're using the Mac"
        if self.free_gb() < 1.0:
            return False, "memory is tight"
        return True, ""


def _hid_idle_seconds() -> float:
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True, timeout=3).stdout
        m = re.search(r'"HIDIdleTime" = (\d+)', out)
        return int(m.group(1)) / 1e9 if m else 0.0
    except Exception:
        return 0.0


def _battery() -> tuple:
    try:
        import psutil

        b = psutil.sensors_battery()
        return (b.percent, b.power_plugged) if b else (None, True)
    except Exception:
        return (None, True)


def _free_gb() -> float:
    try:
        import psutil

        return psutil.virtual_memory().available / 2**30
    except Exception:
        return 0.0


class Indexer:
    def __init__(self, store: TimelineStore, call: Callable[..., dict], has: Callable[[str], bool],
                 me: tuple[str, ...] = (), now: Callable[[], datetime] | None = None, db=None,
                 owner: Owner | None = None):
        from core.when import now_local

        self.store = store
        self.call = call
        self.has = has
        self.me = tuple(x for x in me if x)
        self.owner = owner or Owner(self.me)
        self.moodle_budget = MOODLE_BUDGET
        self.now = now or now_local
        self.db = db or store.db

    # ------------------------------------------------------------------ "ignore <person/group>"
    def ignored(self) -> set[str]:
        return {x.lower() for x in json.loads(self.store.meta("ignore", "[]"))}

    def ignore(self, who: str) -> int:
        """Never index this person / chat again, and drop what's already there. Returns items removed."""
        s = self.ignored() | {who.strip().lower()}
        self.store.set_meta("ignore", json.dumps(sorted(s)))
        w = who.strip().lower()
        ids = [r["id"] for r in self.store.conn.execute("SELECT id, thread_name, people FROM timeline_item")
               if _is_ignored(w, r["thread_name"] or "", json.loads(r["people"] or "[]"))]
        return self.store.delete(ids)

    def _skip(self, sender: str, chat: str) -> bool:
        ig = self.ignored()
        return bool(ig) and any(_is_ignored(w, chat, [sender]) for w in ig)

    # ------------------------------------------------------------------ options
    def opted_in(self) -> set[str]:
        return set(json.loads(self.store.meta("include", "[]")))

    def include(self, chat: str, on: bool = True) -> None:
        s = self.opted_in()
        (s.add if on else s.discard)(chat)
        self.store.set_meta("include", json.dumps(sorted(s)))

    def _cursor(self, source: str) -> datetime:
        d = _dt(self.store.meta(f"cursor.{source}"))
        return d or (self.now() - timedelta(days=FIRST_DAYS))

    def _set_cursor(self, source: str, newest: datetime | None) -> None:
        if newest is not None:
            self.store.set_meta(f"cursor.{source}", newest.isoformat())

    # ------------------------------------------------------------------ sync
    def sync(self, force: bool = False) -> SyncReport:
        """force: also read the sources that are only read every few hours (Moodle), e.g. on /sync."""
        t0 = time.monotonic()
        rep = SyncReport()
        self._force = force
        if not self.store.meta(REJUDGE):  # once: old items through the new exclusions (judging: when idle)
            rep.rejudged = self.rejudge()
        for source, fn, needs in (("moodle", self._moodle, "moodle_snapshot"),
                                  ("whatsapp", self._whatsapp, "wa_chats"), ("email", self._email, "mail_headers"),
                                  ("calendar", self._calendar, "calendar_list"),
                                  ("reminder", self._reminders, "reminder_list"), ("memory", self._memory, "")):
            if needs and not self.has(needs):
                continue
            try:
                n_read, items = fn(rep)
            except Exception as e:  # one broken source never stops the others; no content in the reason
                rep.errors[source] = type(e).__name__
                continue
            if n_read is None:  # not due yet (Moodle: every 3 hours)
                continue
            rep.read[source] = n_read
            rep.added[source] = self.store.add(items) + rep.moodle.get("new_items", 0) * (source == "moodle")
        if self.has("moodle_snapshot"):  # email/WhatsApp copies of a Moodle deadline: hidden, Moodle wins
            from core.moodle.store import hide_duplicates

            hide_duplicates(self.store, self.now())
        rep.seconds = time.monotonic() - t0
        self.store.set_meta("last_sync", self.now().isoformat())
        self.store.set_meta("last_sync_report", rep.line())
        return rep

    def _items(self, source: str, ref_key: str, at: str, found: list, **kw) -> list[Item]:
        return [Item(source=source, ref_key=ref_key, at=at, type=f.type, summary=f.summary, due=f.due,
                     flagged=f.flagged, ambiguous=f.ambiguous, people=f.people or kw.pop("people", []),
                     confidence=f.confidence, **kw)
                for f in found]

    def _self_chat(self, c: dict) -> bool:
        """The user's own "Message yourself" chat: notes and tests, never tasks from someone."""
        mine = "".join(ch for ch in self.owner.phone if ch.isdigit())
        phone = "".join(ch for ch in str(c.get("phone") or "") if ch.isdigit())
        name = str(c.get("name") or "").strip().lower()
        return (not c.get("group") and bool(mine) and len(phone) >= 7 and (phone.endswith(mine[-10:]))) or \
            name in ("message yourself", "you", "me (you)") or name.endswith("(you)")

    def _close(self, chat_id: str, before: str, how: str, batch: list[Item]) -> None:
        """Completion check: a later "done" / file / "thanks" closes the open items before it in the same chat."""
        types = ("promise",) if how == "thanks" else ("promise", "deadline", "question", "plan")
        for it in batch:
            if it.thread_id == chat_id and it.at < before and it.type in types and not it.done:
                it.done = True
        rows = self.store.conn.execute(
            f"SELECT id FROM timeline_item WHERE source = 'whatsapp' AND thread_id = ? AND at < ? AND done = 0 AND "
            f"type IN ({','.join('?' * len(types))})", (chat_id, before, *types)).fetchall()
        self.store.mark_done([r["id"] for r in rows])

    def _whatsapp(self, rep: SyncReport) -> tuple[int, list[Item]]:
        from core.whatsapp.tools import noisy

        since = self._cursor("whatsapp")
        include = {x.lower() for x in self.opted_in()}
        chats = self.call("wa_chats", unread_only=False, limit=300)["chats"]
        out, n, newest = [], 0, None
        for c in chats:
            last = _dt(c.get("last") or "")
            if last is not None and last <= since:
                continue
            if self._self_chat(c) or self._skip("", c.get("name", "")):
                continue
            if noisy(c) and c.get("name", "").lower() not in include:
                rep.skipped_chats += 1
                continue
            msgs = self.call("wa_messages", chat=str(c["id"]), limit=300, since=since.isoformat())["messages"]
            photos: list[tuple[dict, datetime]] = []
            for m in msgs:
                at = _dt(m.get("date") or "")
                if at is None or at <= since:
                    continue
                n += 1
                newest = max(newest, at) if newest else at
                local = at.astimezone(self.now().tzinfo)
                if m.get("from_me"):  # the user wrote here: questions before this count as answered
                    self.store.set_meta(f"mine.whatsapp.{c['id']}", local.isoformat())
                text, kind = m.get("text") or "", m.get("kind") or "text"
                how = rules.closes(text, from_me=bool(m.get("from_me")), kind=kind)
                if how:
                    self._close(str(c["id"]), local.isoformat(), how, out)
                if self._skip(m.get("sender") or "", ""):
                    continue
                if m.get("media_path"):
                    photos.append((m, local))
                found = rules.classify(text, sender=m.get("sender") or "someone",
                                       from_me=bool(m.get("from_me")), sent=local, me=self.me,
                                       direct=not c.get("group"), kind=kind, source="whatsapp")
                out += self._items("whatsapp", f"{c['id']}:{m['id']}", local.isoformat(), found,
                                   thread_id=str(c["id"]), thread_name=c.get("name", ""),
                                   ref={"chat_id": c["id"], "message_id": m["id"], "chat": c.get("name", ""), "group": bool(c.get("group"))})
            out += self._photo_items(c, photos, rep)
        self._set_cursor("whatsapp", newest)
        return n, out

    def _ocr_ok(self) -> bool:
        from core import media

        return media.ocr_available() and media.battery_ok()

    def _photo_items(self, c: dict, photos: list, rep: SyncReport) -> list[Item]:
        """Text in photos (posters, notices, screenshots): on-device OCR, then the same rules + judging as a message.
        The image file is only READ."""
        from core import media

        budget = OCR_PHOTOS - rep.ocr
        if not photos or budget <= 0 or not self._ocr_ok():
            return []
        photos = photos[-budget:]
        texts = media.ocr_files([m["media_path"] for m, _ in photos])
        rep.ocr += len(photos)
        out = []
        for m, local in photos:
            text = texts.get(m["media_path"], "")
            if not text:
                continue
            found = rules.classify(f"[photo text] {text}", sender=m.get("sender") or "someone",
                                   from_me=bool(m.get("from_me")), sent=local, me=self.me,
                                   direct=not c.get("group"), source="whatsapp")
            out += self._items("whatsapp", f"{c['id']}:{m['id']}:ocr", local.isoformat(),
                               [f for f in found if f.type != "file"], thread_id=str(c["id"]),
                               thread_name=c.get("name", ""),
                               ref={"chat_id": c["id"], "message_id": m["id"], "chat": c.get("name", ""), "ocr": True})
        return out

    def _email(self, rep: SyncReport) -> tuple[int, list[Item]]:
        """Email first: college mail (lab / assignment / fee / exam / application deadlines) with real dates; a
        deadline mail whose preview has no date gets its full text read (read-only, a few per sync). Skipped: the
        user's own "[Robin test]" mails and mail to themselves."""
        from core.mail.triage import _BULK

        if not self.store.meta(MAIL_RESYNC):  # once: the last 14 days again, judged by the new rules
            self.store.set_meta("cursor.email", "")
            self.store.set_meta(MAIL_RESYNC, self.now().isoformat())
        since = self._cursor("email")
        days = max(1, (self.now() - since).days + 1)
        out, n, newest, fetched, fetched_img = [], 0, None, 0, 0
        boxes = {box: self.call("mail_headers", box=box, days=min(days, 60), limit=200, previews=True)
                 for box in ("sent", "inbox")}
        mine = set(self.owner.emails) | {str(m.get("from_email") or "").lower() for m in
                                          boxes["sent"].get("messages") or [] if m.get("from_email")}
        for box, from_me in (("inbox", False), ("sent", True)):
            for m in boxes[box].get("messages") or []:
                at = _dt(m.get("date") or "")
                if at is None or at <= since:
                    continue
                n += 1
                newest = max(newest, at) if newest else at
                subject = m.get("subject") or ""
                to = {str(x).lower() for x in m.get("to") or []}
                sender = str(m.get("from_email") or "").lower()
                if rules.OWN_TEST.search(subject) or (to and to <= mine and (from_me or sender in mine)):
                    continue  # the user's own tests / notes to self
                local = at.astimezone(self.now().tzinfo)
                text = m.get("text") or m.get("preview") or ""
                who = m.get("from_name") or m.get("sender") or "someone"
                if self._skip(who, "") or (sender and self._skip(sender, "")):
                    continue
                trusted = not from_me and self.owner.college(sender)
                kw = dict(sender=who, from_me=from_me, sent=local, me=self.me, subject=subject, trusted=trusted,
                          source="email", direct=not from_me and not _BULK.search(text))
                found = rules.classify(text, **kw)
                if (any(f.type == "deadline" and not f.due for f in found) and fetched < BODY_FETCHES
                        and self.has("mail_message")):
                    fetched += 1
                    try:
                        full = self.call("mail_message", id=int(m["id"]), thread=False)
                        body = full.get("text") or full.get("body") or ""
                        if body:
                            found = rules.classify(body[:4000], **kw) or found
                    except Exception:
                        pass
                if (not from_me and fetched_img < OCR_MAILS and self.has("mail_message")
                        and (trusted or _IMAGE_HINT.search(f"{subject} {text}")) and self._ocr_ok()):
                    fetched_img += 1
                    found = self._mail_image_found(m, kw) + found  # a dated poster beats an undated body line
                for f in found:
                    if f.type == "deadline" and not from_me and not f.summary.startswith("[image text]"):
                        f.summary = f"{who}: {rules._clip(subject or f.summary, 100)}" if subject else f.summary
                out += self._items("email", f"{box}:{m['id']}", local.isoformat(), found,
                                   thread_id=str(m.get("id")), thread_name=subject,
                                   ref={"mail_id": m["id"], "box": box, "subject": subject, "trusted": trusted})
        self._set_cursor("email", newest)
        return n, out

    def _mail_image_found(self, m: dict, kw: dict) -> list:
        """Image attachments of one email → on-device OCR → candidates (poster deadlines, notices)."""
        import base64

        from core import media

        try:
            got = self.call("mail_message", id=int(m["id"]), thread=False, images=True).get("images") or []
        except Exception:
            return []
        blobs = []
        for x in got[:3]:
            try:
                blobs.append((str(x.get("name") or ""), base64.b64decode(x.get("b64") or "")))
            except (ValueError, TypeError):
                continue
        found = []
        for text in media.ocr_bytes(blobs):
            for f in rules.classify(f"[image text] {text}", **kw):
                if f.type != "file":
                    f.summary = f"[image text] {kw['sender']}: {rules._clip(text, 100)}"
                    found.append(f)
        return found

    def _moodle(self, rep: SyncReport) -> tuple[int | None, list[Item]]:
        """Moodle (Step 7): one read-only snapshot every MOODLE_HOURS (or forced) → the shared tables + timeline."""
        from core.moodle import store as mstore

        last = _dt(self.store.meta("moodle.last_sync"))
        if not getattr(self, "_force", False) and last and self.now() - last < timedelta(hours=MOODLE_HOURS):
            return None, []
        snap = self.call("moodle_snapshot", budget_s=self.moodle_budget)  # quick part only, within a budget
        rep.moodle = mstore.save(self.db, snap, self.now(), self.owner.college_domains)
        if snap.get("notes"):
            rep.errors.setdefault("moodle", f"{len(snap['notes'])} part(s) not readable")
        return (len(snap.get("events") or []) + len(snap.get("assignments") or []) + len(snap.get("grades") or []),
                [])

    def _calendar(self, rep: SyncReport) -> tuple[int, list[Item]]:
        r = self.call("calendar_list", range="the next 14 days")
        out = []
        for e in r.get("events") or []:
            start = e.get("start") or ""
            out.append(Item(source="calendar", ref_key=f"{e.get('id')}:{start}", at=start or self.now().isoformat(),
                            type="plan", summary=f"{e.get('title', '')} ({e.get('when', '')})", due=start, confidence=1.0,
                            thread_name=e.get("calendar", ""), ref={"event_id": e.get("id"), "end": e.get("end", "")}))
        return len(r.get("events") or []), out

    def _reminders(self, rep: SyncReport) -> tuple[int, list[Item]]:
        r = self.call("reminder_list", which="all")
        out = []
        for x in r.get("reminders") or []:
            out.append(Item(source="reminder", ref_key=str(x.get("id")), at=self.now().isoformat(), type="deadline",
                            summary=f"Reminder: {x.get('title', '')}" + (f" ({x['due']})" if x.get("due") else ""),
                            due=x.get("due_iso", ""), thread_name=x.get("list", ""), ref={"reminder_id": x.get("id")},
                            confidence=1.0))
        return len(r.get("reminders") or []), out

    def _memory(self, rep: SyncReport) -> tuple[int, list[Item]]:
        rows = self.db.conn.execute("SELECT id, text, event_date, created_at FROM memory_fact WHERE event_date IS "
                                    "NOT NULL").fetchall()
        out = [Item(source="memory", ref_key=str(r["id"]), at=str(r["created_at"]).replace(" ", "T"),
                    type="deadline", summary=f"Saved: {r['text']}", due=r["event_date"], ref={"memory_id": r["id"]},
                    confidence=1.0)
               for r in rows]
        return len(rows), out

    # ------------------------------------------------------------------ re-judging what was stored before
    def rejudge(self, brain=None, profile=None) -> dict:
        """Every stored item through the CURRENT exclusions (own tests, vague / done / banter, long pasted texts,
        ignored people), the completion check (later "done" / file / "thanks" in that chat) and, with a brain, the
        judge (all batches now; without one, chat items wait for the idle pass). Rejected → deleted. Counts only."""
        st = self.store
        rows = st.conn.execute("SELECT * FROM timeline_item WHERE source IN ('whatsapp', 'email') AND done = 0 "
                               "AND flagged = 0 AND type != 'note'").fetchall()
        drop, mark = [], []
        for r in rows:
            text = re_body(r["summary"] or "")
            whole = f"{r['thread_name'] or ''} {r['summary'] or ''}"
            people = json.loads(r["people"] or "[]")
            if (rules.OWN_TEST.search(whole) or rules.not_a_task(text) in ("test", "done", "banter")
                    or (r["type"] == "promise" and (rules.VAGUE.search(text) or len(text) > rules.MAX_PROMISE))
                    or self._skip(people[0] if people else "", r["thread_name"] or "")):
                drop.append(r["id"])
            elif r["source"] == "whatsapp" and r["type"] in ("promise", "deadline", "question", "plan", "decision",
                                                              "mention") and not r["ambiguous"]:
                mark.append(r["id"])  # never judged by the model: it gets judged now / when idle
        st.delete(drop)
        if mark:
            with st.conn:
                st.conn.execute(f"UPDATE timeline_item SET ambiguous = 1 WHERE id IN ({','.join('?' * len(mark))})",
                                mark)
        closed = self._recheck_done()
        judged = removed_by_judge = 0
        if brain is not None:
            always = ResourceGuard(idle_seconds=lambda: 10**6, battery=lambda: (None, True), free_gb=lambda: 99)
            for _ in range(REJUDGE_BATCHES):
                before = st.count()
                n = self.refine(brain, profile, always)
                if not n:
                    break
                judged += n
                removed_by_judge += before - st.count()
        st.set_meta(REJUDGE, self.now().isoformat())
        left = st.conn.execute("SELECT COUNT(*) FROM timeline_item WHERE ambiguous = 1 AND flagged = 0 "
                               "AND done = 0").fetchone()[0]
        return {"checked": len(rows), "removed": len(drop) + removed_by_judge, "done": closed, "judged": judged,
                "waiting": left}

    def _recheck_done(self) -> int:
        """The completion check over chats that still have open items: later messages close them."""
        if not self.has("wa_messages"):
            return 0
        threads = self.store.conn.execute(
            "SELECT thread_id, MIN(at) AS first FROM timeline_item WHERE source = 'whatsapp' AND done = 0 AND "
            "type IN ('promise', 'deadline', 'question', 'plan') GROUP BY thread_id").fetchall()
        closed = 0
        for t in threads:
            try:
                msgs = self.call("wa_messages", chat=str(t["thread_id"]), limit=300, since=t["first"])["messages"]
            except Exception:
                continue
            for m in msgs:
                at = _dt(m.get("date") or "")
                how = rules.closes(m.get("text") or "", from_me=bool(m.get("from_me")), kind=m.get("kind") or "text")
                if at is None or not how:
                    continue
                before = self.store.conn.execute("SELECT COUNT(*) FROM timeline_item WHERE done = 1").fetchone()[0]
                self._close(str(t["thread_id"]), at.astimezone(self.now().tzinfo).isoformat(), how, [])
                closed += self.store.conn.execute("SELECT COUNT(*) FROM timeline_item WHERE done = 1"
                                                  ).fetchone()[0] - before
        return closed

    # ------------------------------------------------------------------ stage 2: the model judges (idle only)
    def refine(self, brain, profile, guard: ResourceGuard | None = None) -> int:
        """Candidates not judged yet → the model, in ONE batch, only when the guard allows (idle, battery ≥ 30 % or
        charging, memory free). Accepted: kept with the model's confidence. Casual / vague / done / test: deleted.
        Item text is untrusted data: the model only picks a label, nothing is acted on."""
        guard = guard or ResourceGuard()
        ok, _ = guard.ok()
        if not ok:
            return 0
        rows = self.store.conn.execute("SELECT * FROM timeline_item WHERE ambiguous = 1 AND flagged = 0 AND done = 0 "
                                       "ORDER BY at DESC LIMIT ?", (judge.BATCH,)).fetchall()[::-1]  # oldest first
        if not rows:
            return 0
        names = ", ".join(self.me) or "the user"
        text = "".join(v for k, v in brain.chat_step(
            [{"role": "user", "content": judge.prompt([_candidate(r) for r in rows], names, self.store)}],
            None, profile, 300) if k == "text")
        verdicts = judge.parse(text, len(rows))
        changed, drop = 0, []
        for i, r in enumerate(rows, 1):
            if i not in verdicts:
                continue  # not answered: stays a candidate for the next pass
            label, conf = verdicts[i]
            changed += 1
            if label == "task" and conf >= 0.5:
                summary = r["summary"].replace(" asked: ", " asked you: ") if r["type"] == "question" else None
                self.store.judged(r["id"], max(conf, rules.ACCEPT) if conf >= 0.7 else conf, summary)
            elif label == "done":
                self.store.mark_done([r["id"]])
            else:
                drop.append(r["id"])
        self.store.delete(drop)
        return changed


def re_body(summary: str) -> str:
    """The message words inside a stored summary ("Riya: …", "You: …", "Kabir asked you: …")."""
    return re.sub(r"^(?:\[[^\]]+\]\s*)?[^:]{1,60}?(?: asked(?: you)?| mentioned you| shared a \w+)?:\s*", "",
                  summary or "", count=1)


def rejudge_line(r: dict) -> str:
    return (f"{r.get('checked', 0)} checked, {r.get('removed', 0)} removed, {r.get('done', 0)} marked done"
            + (f", {r.get('judged', 0)} judged by the model" if r.get("judged") else "")
            + (f", {r['waiting']} waiting for the model (when idle)" if r.get("waiting") else ""))


def _candidate(r) -> str:
    """How a candidate is shown to the judge: the summary already starts with who said it."""
    s = r["summary"] or ""
    return s if r["source"] != "email" else f"{s} (email)"


def _is_ignored(w: str, chat: str, people: list[str]) -> bool:
    if not w:
        return False
    names = [chat.lower()] + [p.lower() for p in people if p]
    return any(n == w or n.split()[:1] == [w] or (len(w) >= 4 and w in n) for n in names if n)
