"""Fakes for tests (and ROBIN_MACOS_FAKE=<state.json> servers): same methods as the real backends, no Mac
APIs, no permissions, nothing touched. State can be saved to a JSON file so a test can look inside a real
MCP server process."""

import itertools
import json
from datetime import datetime
from pathlib import Path

from mac_errors import BackendError, OpsError


class FakeCalendarBackend:
    def __init__(self, state_file: str | Path | None = None, access: str = "granted"):
        self.state_file = Path(state_file) if state_file else None
        self.access = {"event": access, "reminder": access}
        self.cals = {"event": [{"id": "cal-home", "title": "Home", "writable": True},
                               {"id": "cal-uni", "title": "University", "writable": True}],
                     "reminder": [{"id": "list-main", "title": "Reminders", "writable": True}]}
        self.items: dict[str, dict] = {}
        self._ids = itertools.count(1)
        self._load()

    # persistence (only for server-process tests)
    def _load(self):
        if self.state_file and self.state_file.exists():
            data = json.loads(self.state_file.read_text())
            self.cals = data["cals"]
            self.items = {k: self._decode(v) for k, v in data["items"].items()}
            self._ids = itertools.count(data["next"])

    def _save(self):
        if self.state_file:
            nxt = next(self._ids)
            self._ids = itertools.count(nxt)
            self.state_file.write_text(json.dumps({"cals": self.cals, "next": nxt,
                                                   "items": {k: self._encode(v) for k, v in self.items.items()}}))

    @staticmethod
    def _encode(v):
        return {k: (x.isoformat() if isinstance(x, datetime) else x) for k, x in v.items()}

    @staticmethod
    def _decode(v):
        return {k: (datetime.fromisoformat(x) if k in ("start", "end", "due") and x else x) for k, x in v.items()}

    def _new_id(self, prefix):
        return f"{prefix}-{next(self._ids)}"

    # permissions
    def status(self, kind):
        return self.access[kind]

    def request(self, kind, timeout=0):
        return self.access[kind] == "granted"

    # calendars
    def calendars(self, kind):
        return [dict(c) for c in self.cals[kind]]

    def ensure_calendar(self, kind, title):
        for c in self.cals[kind]:
            if c["title"] == title:
                return c["id"]
        cid = self._new_id("cal" if kind == "event" else "list")
        self.cals[kind].append({"id": cid, "title": title, "writable": True})
        self._save()
        return cid

    def _title(self, kind, cid):
        return next((c["title"] for c in self.cals[kind] if c["id"] == cid), "")

    # events
    def add_event(self, calendar_title, title, start, end, all_day=False):
        """Test helper: an existing event in one of the user's calendars."""
        cid = self.ensure_calendar("event", calendar_title)
        return self.create_event(cid, title, start, end, all_day=all_day)

    def events(self, start, end):
        evs = [dict(v) for v in self.items.values() if v["type"] == "event" and v["start"] < end and v["end"] > start]
        return sorted(evs, key=lambda e: e["start"])

    def get_event(self, eid):
        v = self.items.get(eid)
        return dict(v) if v and v["type"] == "event" else None

    def create_event(self, calendar_id, title, start, end, *, all_day=False, location="", notes="", alert_minutes=None):
        eid = self._new_id("ev")
        self.items[eid] = {"type": "event", "id": eid, "title": title, "start": start, "end": end, "all_day": all_day,
                           "location": location, "notes": notes, "alert_minutes": alert_minutes,
                           "calendar_id": calendar_id, "calendar": self._title("event", calendar_id)}
        self._save()
        return eid

    def update_event(self, eid, *, title=None, start=None, end=None, location=None):
        if eid not in self.items:
            raise BackendError("that event no longer exists")
        for k, v in (("title", title), ("start", start), ("end", end), ("location", location)):
            if v is not None:
                self.items[eid][k] = v
        self._save()

    def delete_event(self, eid):
        self.items.pop(eid, None)
        self._save()

    # reminders
    def reminders(self, include_completed=False):
        out = [dict(v) for v in self.items.values() if v["type"] == "reminder"]
        return [r for r in out if include_completed or not r["completed"]]

    def get_reminder(self, rid):
        v = self.items.get(rid)
        return dict(v) if v and v["type"] == "reminder" else None

    def create_reminder(self, list_id, title, due, *, has_time=True, notes=""):
        rid = self._new_id("rem")
        self.items[rid] = {"type": "reminder", "id": rid, "title": title, "due": due, "has_time": has_time,
                           "completed": False, "list_id": list_id, "list": self._title("reminder", list_id),
                           "notes": notes}
        self._save()
        return rid

    def complete_reminder(self, rid, done=True):
        if rid not in self.items:
            raise BackendError("that reminder no longer exists")
        self.items[rid]["completed"] = done
        self._save()

    def delete_reminder(self, rid):
        self.items.pop(rid, None)
        self._save()


class FakeRunner:
    """Records commands instead of running them. `replies` maps a command prefix to its output."""

    def __init__(self, replies: dict[tuple, str] | None = None, fail: set[tuple] | None = None):
        self.calls: list[list[str]] = []
        self.replies = replies or {}
        self.fail = fail or set()

    def __call__(self, args: list[str], timeout: float = 20) -> str:
        self.calls.append(list(args))
        for prefix in sorted(self.replies, key=len, reverse=True):
            if tuple(args[:len(prefix)]) == prefix:
                return self.replies[prefix]
        for prefix in self.fail:
            if tuple(args[:len(prefix)]) == prefix:
                raise OpsError(f"{args[0]} failed")
        return ""


class FakeApps:
    """Installed + running apps, without AppKit."""

    def __init__(self, installed=("Safari", "Spotify", "Visual Studio Code", "Notes", "Calendar", "Terminal"),
                 running=("Finder", "Safari")):
        self.installed_names = list(installed)
        self.running = set(running)
        self.quit_calls: list[str] = []

    def installed(self) -> dict[str, str]:
        return {n: f"/Applications/{n}.app" for n in self.installed_names}

    def running_apps(self) -> list[str]:
        return sorted(self.running)

    def quit(self, name: str) -> bool:
        self.quit_calls.append(name)
        self.running.discard(name)
        return True

    def trash(self, path: str) -> None:
        """Like the real one: MOVE to a Trash folder (here a fake one next to the file), never delete."""
        p = Path(path)
        bin_ = p.parent / ".FakeTrash"
        bin_.mkdir(exist_ok=True)
        p.rename(bin_ / p.name)
