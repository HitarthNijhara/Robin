"""Calendar + Reminders through Apple's EventKit (pyobjc). Plain dicts in, plain dicts out.

Only used on a Mac with the Calendars / Reminders permission granted to the app running Robin
(Terminal, VS Code…). Tests use mac_fakes.FakeCalendarBackend instead (same methods).
"""

import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import EventKit
from Foundation import NSCalendar, NSDate, NSTimeZone

from mac_errors import BackendError

KIND = {"event": EventKit.EKEntityTypeEvent, "reminder": EventKit.EKEntityTypeReminder}
STATUS = {0: "not_determined", 1: "restricted", 2: "denied", 3: "granted", 4: "write_only"}
_UNITS = 4 | 8 | 16  # year | month | day
_UNITS_TIME = _UNITS | 32 | 64  # + hour | minute


def _ns(dt: datetime) -> NSDate:
    return NSDate.dateWithTimeIntervalSince1970_(dt.timestamp())


class EventKitBackend:
    def __init__(self, tz: ZoneInfo):
        self.tz = tz
        self.store = EventKit.EKEventStore.alloc().init()

    def _dt(self, ns) -> datetime | None:
        return datetime.fromtimestamp(ns.timeIntervalSince1970(), self.tz) if ns is not None else None

    # ------------------------------------------------------------------ permissions
    def status(self, kind: str) -> str:
        return STATUS.get(int(EventKit.EKEventStore.authorizationStatusForEntityType_(KIND[kind])), "unknown")

    def request(self, kind: str, timeout: float = 120) -> bool:
        """Shows macOS's permission dialog (once). True if granted."""
        done, box = threading.Event(), {}

        def handler(granted, error):
            box["ok"] = bool(granted)
            done.set()

        if kind == "event":
            self.store.requestFullAccessToEventsWithCompletion_(handler)
        else:
            self.store.requestFullAccessToRemindersWithCompletion_(handler)
        done.wait(timeout)
        self.store = EventKit.EKEventStore.alloc().init()  # a fresh store sees the new permission
        return box.get("ok", False)

    # ------------------------------------------------------------------ calendars / lists
    def calendars(self, kind: str) -> list[dict]:
        return [{"id": c.calendarIdentifier(), "title": c.title(), "writable": bool(c.allowsContentModifications())}
                for c in self.store.calendarsForEntityType_(KIND[kind]) or []]

    def ensure_calendar(self, kind: str, title: str) -> str:
        for c in self.calendars(kind):
            if c["title"] == title and c["writable"]:
                return c["id"]
        cal = EventKit.EKCalendar.calendarForEntityType_eventStore_(KIND[kind], self.store)
        cal.setTitle_(title)
        default = (self.store.defaultCalendarForNewEvents() if kind == "event"
                   else self.store.defaultCalendarForNewReminders())
        sources = [default.source()] if default is not None else []
        sources += [s for s in self.store.sources() if s.sourceType() == EventKit.EKSourceTypeLocal]
        for src in sources:
            cal.setSource_(src)
            ok, err = self.store.saveCalendar_commit_error_(cal, True, None)
            if ok:
                return cal.calendarIdentifier()
        raise BackendError(f"couldn't create the '{title}' {'calendar' if kind == 'event' else 'list'}")

    # ------------------------------------------------------------------ events
    def _event(self, e) -> dict:
        cal = e.calendar()
        return {"id": e.eventIdentifier(), "title": e.title() or "(no title)", "start": self._dt(e.startDate()),
                "end": self._dt(e.endDate()), "all_day": bool(e.isAllDay()), "location": e.location() or "",
                "calendar": cal.title() if cal else "", "calendar_id": cal.calendarIdentifier() if cal else ""}

    def events(self, start: datetime, end: datetime) -> list[dict]:
        pred = self.store.predicateForEventsWithStartDate_endDate_calendars_(_ns(start), _ns(end), None)
        evs = [self._event(e) for e in self.store.eventsMatchingPredicate_(pred) or []]
        return sorted(evs, key=lambda e: e["start"])

    def get_event(self, eid: str) -> dict | None:
        e = self.store.eventWithIdentifier_(eid)
        return self._event(e) if e is not None else None

    def create_event(self, calendar_id: str, title: str, start: datetime, end: datetime, *, all_day: bool = False,
                     location: str = "", notes: str = "", alert_minutes: int | None = None) -> str:
        e = EventKit.EKEvent.eventWithEventStore_(self.store)
        e.setTitle_(title)
        e.setStartDate_(_ns(start))
        e.setEndDate_(_ns(end))
        e.setAllDay_(all_day)
        e.setCalendar_(self.store.calendarWithIdentifier_(calendar_id))
        if location:
            e.setLocation_(location)
        if notes:
            e.setNotes_(notes)
        if alert_minutes is not None:
            e.addAlarm_(EventKit.EKAlarm.alarmWithRelativeOffset_(-60 * int(alert_minutes)))
        ok, err = self.store.saveEvent_span_commit_error_(e, EventKit.EKSpanThisEvent, True, None)
        if not ok:
            raise BackendError(f"Calendar refused the event: {err}")
        return e.eventIdentifier()

    def update_event(self, eid: str, *, title=None, start=None, end=None, location=None) -> None:
        e = self.store.eventWithIdentifier_(eid)
        if e is None:
            raise BackendError("that event no longer exists")
        if title is not None:
            e.setTitle_(title)
        if start is not None:
            e.setStartDate_(_ns(start))
        if end is not None:
            e.setEndDate_(_ns(end))
        if location is not None:
            e.setLocation_(location)
        ok, err = self.store.saveEvent_span_commit_error_(e, EventKit.EKSpanThisEvent, True, None)
        if not ok:
            raise BackendError(f"Calendar refused the change: {err}")

    def delete_event(self, eid: str) -> None:
        e = self.store.eventWithIdentifier_(eid)
        if e is None:
            return
        ok, err = self.store.removeEvent_span_commit_error_(e, EventKit.EKSpanThisEvent, True, None)
        if not ok:
            raise BackendError(f"Calendar refused to delete it: {err}")

    # ------------------------------------------------------------------ reminders
    def _calendar(self) -> NSCalendar:
        cal = NSCalendar.currentCalendar()
        cal.setTimeZone_(NSTimeZone.timeZoneWithName_(str(self.tz)))
        return cal

    def _reminder(self, r) -> dict:
        comps = r.dueDateComponents()
        due, has_time = None, False
        if comps is not None:
            due = self._dt(self._calendar().dateFromComponents_(comps))
            has_time = comps.hour() != 0x7FFFFFFFFFFFFFFF and comps.hour() < 24  # NSDateComponentUndefined
        cal = r.calendar()
        return {"id": r.calendarItemIdentifier(), "title": r.title() or "(no title)", "due": due,
                "has_time": has_time, "completed": bool(r.isCompleted()), "list": cal.title() if cal else "",
                "list_id": cal.calendarIdentifier() if cal else ""}

    def reminders(self, include_completed: bool = False) -> list[dict]:
        pred = self.store.predicateForRemindersInCalendars_(None)
        done, box = threading.Event(), {}

        def handler(items):
            box["items"] = list(items or [])
            done.set()

        self.store.fetchRemindersMatchingPredicate_completion_(pred, handler)
        done.wait(30)
        out = [self._reminder(r) for r in box.get("items", [])]
        return [r for r in out if include_completed or not r["completed"]]

    def get_reminder(self, rid: str) -> dict | None:
        r = self.store.calendarItemWithIdentifier_(rid)
        return self._reminder(r) if r is not None else None

    def create_reminder(self, list_id: str, title: str, due: datetime | None, *, has_time: bool = True,
                        notes: str = "") -> str:
        r = EventKit.EKReminder.reminderWithEventStore_(self.store)
        r.setTitle_(title)
        r.setCalendar_(self.store.calendarWithIdentifier_(list_id))
        if notes:
            r.setNotes_(notes)
        if due is not None:
            comps = self._calendar().components_fromDate_(_UNITS_TIME if has_time else _UNITS, _ns(due))
            r.setDueDateComponents_(comps)
            if has_time:
                r.addAlarm_(EventKit.EKAlarm.alarmWithAbsoluteDate_(_ns(due)))
        ok, err = self.store.saveReminder_commit_error_(r, True, None)
        if not ok:
            raise BackendError(f"Reminders refused it: {err}")
        return r.calendarItemIdentifier()

    def complete_reminder(self, rid: str, done: bool = True) -> None:
        r = self.store.calendarItemWithIdentifier_(rid)
        if r is None:
            raise BackendError("that reminder no longer exists")
        r.setCompleted_(done)
        ok, err = self.store.saveReminder_commit_error_(r, True, None)
        if not ok:
            raise BackendError(f"Reminders refused the change: {err}")

    def delete_reminder(self, rid: str) -> None:
        r = self.store.calendarItemWithIdentifier_(rid)
        if r is None:
            return
        ok, err = self.store.removeReminder_commit_error_(r, True, None)
        if not ok:
            raise BackendError(f"Reminders refused to delete it: {err}")
