"""Manual check against the REAL Mac (not part of pytest). Writes only to the "Robin Test" calendar and list,
cleans up after itself, and prints counts / statuses only (never your event titles or file names).

    uv run python modules/macos/manual_check.py            # calendar, reminders, free slots, files, volume read
    uv run python modules/macos/manual_check.py --open     # also opens your 'robin' project in VS Code
"""

import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from core import when as W  # noqa: E402
from mac_calendar import TEST_NAME, CalendarOps, Policy  # noqa: E402
from mac_eventkit import EventKitBackend  # noqa: E402
from mac_files import FileOps  # noqa: E402
from mac_system import SystemOps  # noqa: E402

TITLE = "Robin manual check"


def mark(ok: bool, what: str) -> None:
    print(f"{'✅' if ok else '❌'} {what}")


def main() -> int:
    tz = W.local_tz()
    backend = EventKitBackend(tz)
    for kind, label in (("event", "Calendars"), ("reminder", "Reminders")):
        st = backend.status(kind)
        mark(st == "granted", f"{label} permission: {st}")
        if st != "granted":
            print("   Fix: uv run robin setup mac")
            return 1
    cal = CalendarOps(backend, Policy(dry_run=True), lambda: W.now_local(tz))  # dev sandbox: Robin Test only

    week = cal.list_events("this week")
    mark(True, f"read this week across all calendars: {week['count']} events (titles not shown)")
    ev = cal.create_event(TITLE, "tomorrow at 5")
    mark(ev["status"] in ("created", "clash"), f"create 'tomorrow at 5' → {ev['status']}"
         + (f", {ev.get('assumed', '')}" if ev.get("assumed") else "") + f", calendar {ev.get('calendar', '-')}")
    if ev["status"] == "clash":
        print(f"   clashes with {len(ev['clashes'])} event(s); booking anyway for the check")
        ev = cal.create_event(TITLE, "tomorrow at 5", allow_clash=True)
    rem = cal.create_reminder(TITLE, "30 minutes before tomorrow at 5 pm")
    mark(rem["status"] == "created" and rem["list"] == TEST_NAME, f"reminder 30 min before → {rem['status']}, "
         f"list {rem['list']}")
    ours = [e for e in backend.events(W.now_local(tz), W.now_local(tz) + timedelta(days=2)) if e["title"] == TITLE]
    mark(len(ours) == 1 and ours[0]["calendar"] == TEST_NAME, f"the event is in '{TEST_NAME}' only")
    slots = cal.free_slots("thursday afternoon")
    mark(True, f"free slots Thursday afternoon: {len(slots['slots'])} (busy events: {slots['busy_count']})")
    # clean up (sandbox): delete the test event and reminder
    for e in ours:
        backend.delete_event(e["id"])
    for r in backend.reminders():
        if r["title"] == TITLE and r["list"] == TEST_NAME:
            backend.delete_reminder(r["id"])
    left = [e for e in backend.events(W.now_local(tz), W.now_local(tz) + timedelta(days=2)) if e["title"] == TITLE]
    mark(not left, "cleaned up the test event and reminder")

    files = FileOps().search("resume pdf")
    mark(True, f"Spotlight 'resume pdf' in your home folders: {files['count']} file(s) (names not shown)")
    sysops = SystemOps()
    vol, muted = sysops._volume()
    mark(True, f"volume readable ({'muted' if muted else 'not muted'})")
    missing = [n for n in ("Robin Focus On", "Robin Focus Off") if n not in sysops.run(["shortcuts", "list"])]
    mark(not missing, "Focus shortcuts " + ("found" if not missing else f"missing: {', '.join(missing)}"))
    if "--open" in sys.argv:
        r = sysops.vscode_open("robin")
        mark(r["status"] == "ok", f"opened project '{r['project']}' in VS Code")
    return 0


if __name__ == "__main__":
    sys.exit(main())
