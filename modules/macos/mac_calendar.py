"""Calendar + reminders logic on top of a backend (EventKit or the fake): natural times, clash detection,
free slots, and the DEV SANDBOX.

Dev sandbox: while dry run is on (ROBIN_DRY_RUN=1, the default), every write goes ONLY to a calendar and a
reminders list named "Robin Test" (created if missing), and edits/deletes are refused for anything outside
them. Your real calendars and lists are only ever read. With dry run off, writes go to the calendar/list
chosen in `robin setup mac`.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from core import when as W
from mac_errors import OpsError

TEST_NAME = "Robin Test"
DAY_START, DAY_END = time(8, 0), time(22, 0)  # free-slot search window for whole days
NOUN = {"event": "calendar", "reminder": "reminders list"}


@dataclass
class Policy:
    dry_run: bool = True
    calendar: str = ""  # chosen in setup (used only when dry run is off)
    reminder_list: str = ""
    # Every event Robin adds gets this alert (minutes before), so a Google calendar also notifies the phone.
    # None = no default alert. Set in `robin setup mac` (profile.calendar_alert_minutes).
    alert_minutes: int | None = 30


def _span(start: datetime, end: datetime, all_day: bool = False) -> str:
    day = f"{start.strftime('%a')} {start.day} {start.strftime('%b')}"
    if all_day:
        return f"{day} (all day)"
    return f"{day} {W.fmt_time(start)}–{W.fmt_time(end)}"


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in {"the", "a", "my", "an", "event", "reminder"}}


class CalendarOps:
    def __init__(self, backend, policy: Policy, now: Callable[[], datetime] = W.now_local):
        self.b = backend
        self.policy = policy
        self.now = now

    # ------------------------------------------------------------------ permissions + sandbox
    def _need(self, kind: str) -> None:
        st = self.b.status(kind)
        if st != "granted":
            what = "Calendars" if kind == "event" else "Reminders"
            raise OpsError(f"I don't have access to your {what} yet ({st.replace('_', ' ')}). "
                           "Fix: run  uv run robin setup mac")

    def write_target(self, kind: str) -> tuple[str, str]:
        """(id, name) of the calendar/list that writes go to."""
        if self.policy.dry_run:
            return self.b.ensure_calendar(kind, TEST_NAME), TEST_NAME
        name = self.policy.calendar if kind == "event" else self.policy.reminder_list
        if not name:
            raise OpsError(f"no default {NOUN[kind]} chosen yet. Fix: run  uv run robin setup mac")
        for c in self.b.calendars(kind):
            if c["title"] == name and c["writable"]:
                return c["id"], name
        raise OpsError(f"the {NOUN[kind]} '{name}' isn't there (or is read-only). Fix: run  uv run robin setup mac")

    def _check_changeable(self, kind: str, container: str) -> None:
        if self.policy.dry_run and container != TEST_NAME:
            raise OpsError(f"in dev mode (dry run on) I only change the '{TEST_NAME}' {NOUN[kind]}; that one is "
                           f"in '{container}', so I left it alone")

    # ------------------------------------------------------------------ events
    def _brief(self, e: dict) -> dict:
        return {"id": e["id"], "title": e["title"], "when": _span(e["start"], e["end"], e["all_day"]),
                "calendar": e["calendar"], "start": e["start"].isoformat(), "end": e["end"].isoformat()}

    def list_events(self, range_text: str = "today") -> dict:
        self._need("event")
        start, end, label = W.parse_range(range_text, self.now())
        evs = self.b.events(start, end)
        if range_text.strip().lower() in ("next", "what's next"):
            evs = [e for e in evs if not e["all_day"] and e["start"] >= self.now()][:1]
            label = "next"
        return {"range": label, "count": len(evs), "events": [self._brief(e) for e in evs[:25]]}

    def clashes(self, start: datetime, end: datetime, ignore: str = "") -> list[dict]:
        return [e for e in self.b.events(start, end)
                if not e["all_day"] and e["id"] != ignore and e["start"] < end and e["end"] > start]

    def create_event(self, title: str, when: str, duration_minutes: int = 60, location: str = "", notes: str = "",
                     alert_minutes: int | None = None, allow_clash: bool = False) -> dict:
        self._need("event")
        title = title.strip() or "Event"
        w = W.parse(when, self.now(), context=title)
        if w is None:
            return {"status": "need_time", "note": "Nothing was added. Ask the user when it should be."}
        duration = timedelta(minutes=max(5, int(duration_minutes or 60)))
        start, end = w.start, w.start + duration
        all_day = not w.has_time
        if all_day:
            start = start.replace(hour=0, minute=0)
            end = start + timedelta(days=1)
        clashes = [] if all_day else self.clashes(start, end)
        if clashes and not allow_clash:
            return {"status": "clash", "when": w.say(), "clashes": [self._brief(e) for e in clashes],
                    "note": "Nothing was added yet. Tell the user it clashes with the event(s) above and ask whether "
                            "to book it anyway (then call again with allow_clash=true) or pick another time."}
        cid, cname = self.write_target("event")
        if alert_minutes is None:
            alert_minutes = self.policy.alert_minutes  # the default alert (phone notifications via Google)
        elif alert_minutes < 0:
            alert_minutes = None  # the user asked for no alert
        eid = self.b.create_event(cid, title, start, end, all_day=all_day, location=location, notes=notes,
                                  alert_minutes=alert_minutes)
        out = {"status": "created", "title": title, "when": _span(start, end, all_day), "calendar": cname,
               "undo": {"tool": "macos_undo", "args": {"op": "delete_event", "id": eid},
                        "what": f"the event '{title}'"}}
        if w.assumed:
            out["assumed"] = f"took the time as {w.assumed}: say so"
        if clashes:
            out["overlaps"] = [self._brief(e) for e in clashes]
        if alert_minutes is not None:
            out["alert"] = f"{alert_minutes} minutes before"
        return out

    def find_events(self, event: str, when: str | None = None) -> list[dict]:
        now = self.now()
        if when:
            start, end, _ = W.parse_range(when, now)
            if end - start < timedelta(days=1):  # "the study session tomorrow" → the whole day
                start = start.replace(hour=0, minute=0)
        else:
            start, end = now - timedelta(days=1), now + timedelta(days=60)
        want = _words(event)
        evs = self.b.events(start, end)
        exact = [e for e in evs if e["id"] == event or e["title"].strip().lower() == event.strip().lower()]
        if exact:
            return exact
        strict = [e for e in evs if want and want <= _words(e["title"])]
        if strict:
            return strict
        return [e for e in evs if want and len(want & _words(e["title"])) / len(want) >= 0.5]

    def _one(self, event: str, when: str | None) -> dict | dict:
        found = self.find_events(event, when)
        if not found:
            return {"status": "not_found", "note": f"No event matching '{event}'. Nothing was changed."}
        if len(found) > 1:
            return {"status": "choose", "events": [self._brief(e) for e in found[:6]],
                    "note": "Several events match. Nothing was changed; ask the user which one."}
        return found[0]

    def edit_event(self, event: str, when: str | None = None, new_when: str = "", new_title: str = "",
                   duration_minutes: int | None = None, location: str | None = None) -> dict:
        self._need("event")
        e = self._one(event, when)
        if "status" in e:
            return e
        self._check_changeable("event", e["calendar"])
        prev = {"title": e["title"], "start": e["start"].isoformat(), "end": e["end"].isoformat(),
                "location": e.get("location", "")}
        start, end = e["start"], e["end"]
        assumed = ""
        if new_when:
            w = W.parse(new_when, self.now(), context=e["title"])
            if w is None:
                return {"status": "need_time", "note": "Nothing was changed. Ask the user for the new time."}
            start, end, assumed = w.start, w.start + (end - start), w.assumed
        if duration_minutes:
            end = start + timedelta(minutes=int(duration_minutes))
        self.b.update_event(e["id"], title=new_title or None, start=start, end=end, location=location)
        out = {"status": "updated", "title": new_title or e["title"], "when": _span(start, end),
               "undo": {"tool": "macos_undo", "args": {"op": "restore_event", "id": e["id"], "prev": prev},
                        "what": f"the change to '{e['title']}'"}}
        if assumed:
            out["assumed"] = f"took the time as {assumed}: say so"
        return out

    def describe_delete_event(self, event: str, when: str | None = None) -> str:
        e = self._one(event, when)
        if "status" in e:
            return e["note"]
        return f"Delete the event '{e['title']}' · {_span(e['start'], e['end'], e['all_day'])} · calendar '{e['calendar']}'"

    def delete_event(self, event: str, when: str | None = None) -> dict:
        self._need("event")
        e = self._one(event, when)
        if "status" in e:
            return e
        self._check_changeable("event", e["calendar"])
        self.b.delete_event(e["id"])
        return {"status": "deleted", "title": e["title"], "when": _span(e["start"], e["end"], e["all_day"])}

    def free_slots(self, range_text: str, min_minutes: int = 30) -> dict:
        self._need("event")
        start, end, label = W.parse_range(range_text, self.now())
        busy = sorted((e["start"], e["end"]) for e in self.b.events(start, end) if not e["all_day"])
        slots = []
        day = start
        while day < end:
            day_end = min(end, (day + timedelta(days=1)).replace(hour=0, minute=0))
            lo = max(day, day.replace(hour=DAY_START.hour, minute=0)) if (end - start) >= timedelta(days=1) else day
            hi = min(day_end, day.replace(hour=DAY_END.hour, minute=0)) if (end - start) >= timedelta(days=1) else day_end
            cur = lo
            for b0, b1 in busy:
                if b1 <= cur or b0 >= hi:
                    continue
                if b0 - cur >= timedelta(minutes=min_minutes):
                    slots.append((cur, b0))
                cur = max(cur, b1)
            if hi - cur >= timedelta(minutes=min_minutes):
                slots.append((cur, hi))
            day = day_end
        return {"range": label, "free": bool(slots),
                "slots": [_span(a, b) for a, b in slots[:12]], "busy_count": len(busy)}

    # ------------------------------------------------------------------ reminders
    def _rbrief(self, r: dict) -> dict:
        out = {"id": r["id"], "title": r["title"], "list": r["list"]}
        if r.get("due"):
            d = r["due"]
            out["due"] = f"{d.strftime('%a')} {d.day} {d.strftime('%b')}" + (f" {W.fmt_time(d)}" if r.get("has_time") else "")
            out["due_iso"] = d.isoformat() if r.get("has_time") else d.date().isoformat()
        return out

    def create_reminder(self, title: str, when: str = "", notes: str = "") -> dict:
        self._need("reminder")
        title = title.strip() or "Reminder"
        w = W.parse(when, self.now(), context=title) if when else None
        if when and w is None:
            return {"status": "need_time", "note": "Nothing was added. Ask the user when to remind them."}
        lid, lname = self.write_target("reminder")
        rid = self.b.create_reminder(lid, title, w.start if w else None, has_time=bool(w and w.has_time), notes=notes)
        out = {"status": "created", "title": title, "list": lname,
               "undo": {"tool": "macos_undo", "args": {"op": "delete_reminder", "id": rid},
                        "what": f"the reminder '{title}'"}}
        if w:
            out["due"] = w.say()
            if w.assumed:
                out["assumed"] = f"took the time as {w.assumed}: say so"
        return out

    def list_reminders(self, which: str = "today") -> dict:
        self._need("reminder")
        now = self.now()
        items = self.b.reminders()
        which = (which or "today").lower()
        if which == "overdue":
            items = [r for r in items if r.get("due") and r["due"] < now]
        elif which == "today":
            items = [r for r in items if r.get("due") and r["due"].date() <= now.date()]
        items.sort(key=lambda r: (r.get("due") is None, r.get("due") or now))
        return {"which": which, "count": len(items), "reminders": [self._rbrief(r) for r in items[:25]]}

    def _one_reminder(self, reminder: str) -> dict:
        want = _words(reminder)
        found = [r for r in self.b.reminders() if r["id"] == reminder or r["title"].lower() == reminder.strip().lower()]
        found = found or [r for r in self.b.reminders() if want and want <= _words(r["title"])]
        if not found:
            found = [r for r in self.b.reminders() if want and len(want & _words(r["title"])) / len(want) >= 0.5]
        if not found:
            return {"status": "not_found", "note": f"No open reminder matching '{reminder}'. Nothing was changed."}
        if len(found) > 1:
            return {"status": "choose", "reminders": [self._rbrief(r) for r in found[:6]],
                    "note": "Several reminders match. Nothing was changed; ask the user which one."}
        return found[0]

    def complete_reminder(self, reminder: str) -> dict:
        self._need("reminder")
        r = self._one_reminder(reminder)
        if "status" in r:
            return r
        self._check_changeable("reminder", r["list"])
        self.b.complete_reminder(r["id"], True)
        return {"status": "completed", "title": r["title"],
                "undo": {"tool": "macos_undo", "args": {"op": "uncomplete_reminder", "id": r["id"]},
                         "what": f"ticking off '{r['title']}'"}}

    def describe_delete_reminder(self, reminder: str) -> str:
        r = self._one_reminder(reminder)
        if "status" in r:
            return r["note"]
        due = self._rbrief(r).get("due", "no due date")
        return f"Delete the reminder '{r['title']}' · {due} · list '{r['list']}'"

    def delete_reminder(self, reminder: str) -> dict:
        self._need("reminder")
        r = self._one_reminder(reminder)
        if "status" in r:
            return r
        self._check_changeable("reminder", r["list"])
        self.b.delete_reminder(r["id"])
        return {"status": "deleted", "title": r["title"]}
