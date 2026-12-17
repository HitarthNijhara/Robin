"""Robin's Mac hands: calendar, reminders, apps, system and files (MCP server, see manifest.toml).

Action levels are in the manifest: read tools run freely, private writes run at once (and return an "undo"
recipe that Robin keeps for "undo that"), dangerous tools only run after the user's yes in Robin's preview.
Dev sandbox: with ROBIN_DRY_RUN on (the default, also when the variable is missing) calendar/reminder writes go
only to "Robin Test" (mac_calendar.py). Files are never deleted.

Environment (set by Robin's core): ROBIN_DRY_RUN, ROBIN_MACOS_CALENDAR / ROBIN_MACOS_REMINDERS (chosen in
setup), ROBIN_MACOS_ALERT_MINUTES (default alert on new events, so Google calendars notify the phone), ROBIN_TIMEZONE. Tests: ROBIN_MACOS_FAKE=<state.json> (fakes, no Mac APIs), ROBIN_MACOS_HOME.
"""

import os
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

sys.path.insert(0, str(Path(__file__).parent))

from core import when as W  # noqa: E402
from mac_calendar import CalendarOps, Policy  # noqa: E402
from mac_errors import OpsError  # noqa: E402
from mac_files import FileOps  # noqa: E402
from mac_system import SystemOps  # noqa: E402


def _dry_run() -> bool:
    return os.environ.get("ROBIN_DRY_RUN", "1").strip().lower() not in ("0", "false", "no", "off")


def build(fake_state: str | None = None):
    """(calendar ops, system ops, file ops) for the real Mac, or fakes when ROBIN_MACOS_FAKE is set."""
    alert = os.environ.get("ROBIN_MACOS_ALERT_MINUTES", "30").strip()
    policy = Policy(dry_run=_dry_run(), calendar=os.environ.get("ROBIN_MACOS_CALENDAR", ""),
                    reminder_list=os.environ.get("ROBIN_MACOS_REMINDERS", ""),
                    alert_minutes=int(alert) if alert.lstrip("-").isdigit() and int(alert) >= 0 else None)
    home = Path(os.environ["ROBIN_MACOS_HOME"]) if os.environ.get("ROBIN_MACOS_HOME") else None
    tz = W.local_tz()
    if fake_state:
        from mac_fakes import FakeApps, FakeCalendarBackend, FakeRunner

        runner = FakeRunner({("osascript", "-e", "get volume settings"): "output volume:50, output muted:false",
                             ("shortcuts", "list"): "Robin Focus On\nRobin Focus Off",
                             ("networksetup", "-getairportpower"): "Wi-Fi Power (en0): On",
                             ("ipconfig",): "192.0.2.10"})
        return (CalendarOps(FakeCalendarBackend(fake_state), policy, lambda: W.now_local(tz)),
                SystemOps(runner, FakeApps(), home=home), FileOps(runner, home=home))
    from mac_eventkit import EventKitBackend

    return (CalendarOps(EventKitBackend(tz), policy, lambda: W.now_local(tz)), SystemOps(home=home),
            FileOps(home=home))


CAL, SYS, FILES = build(os.environ.get("ROBIN_MACOS_FAKE"))
# What Robin itself did this session: undo only ever reverses these (never someone else's events or files).
LEDGER: dict[str, set] = {"events": set(), "reminders": set(), "completed": set(), "apps": set(), "files": set()}

mcp = MCPServer("macos")


def _track(result: dict, key: str) -> dict:
    undo = result.get("undo") if isinstance(result, dict) else None
    if undo:
        args = undo["args"]
        LEDGER[key].add(args.get("id") or args.get("name") or args.get("path"))
    return result


# ---------------------------------------------------------------- calendar
@mcp.tool()
def calendar_list(range: str = "today") -> dict:
    """List calendar events (all calendars). Use this when the user asks what's on, their schedule or what's next.
    range: as the user said it, e.g. 'today', 'tomorrow', 'this week', 'friday', 'next'.
    Example: 'what's on my calendar this week?' → range='this week'"""
    return CAL.list_events(range)


@mcp.tool()
def calendar_create_event(title: str, when: str, duration_minutes: int = 60, location: str = "", notes: str = "",
                          alert_minutes: int | None = None, allow_clash: bool = False) -> dict:
    """Add an event to the user's calendar. Use this when the user wants to add, schedule, block or book time.
    when: the time EXACTLY as the user said it ('tomorrow at 5', 'next Monday morning'); Robin works out the date.
    alert_minutes: leave empty for the usual alert (30 minutes before); a number if the user says one; -1 for none.
    If it clashes, nothing is added: tell the user and ask; only then call again with allow_clash=true.
    Example: 'add a study session tomorrow at 5' → title='Study session', when='tomorrow at 5'"""
    return _track(CAL.create_event(title, when, duration_minutes, location, notes, alert_minutes, allow_clash),
                  "events")


@mcp.tool()
def calendar_edit_event(event: str, new_when: str = "", new_title: str = "", duration_minutes: int | None = None,
                        when: str = "", location: str | None = None) -> dict:
    """Move or change an existing event. Use this when the user wants to move, rename or lengthen an event.
    event: words from its title. new_when: the new time as the user said it.
    Example: 'move the study session to 6' → event='study session', new_when='6'"""
    return _track(CAL.edit_event(event, when or None, new_when, new_title, duration_minutes, location), "events")


@mcp.tool()
def calendar_delete_event(event: str, when: str = "") -> dict:
    """Delete an event (the user confirms in a preview first). Use this when the user wants to delete, cancel or
    remove an event. Example: 'delete the study session' → event='study session'"""
    return CAL.delete_event(event, when or None)


@mcp.tool()
def calendar_free_slots(range: str, min_minutes: int = 30) -> dict:
    """Find free time in the calendar. Use this when the user asks if they're free or when they could fit something.
    range: as the user said it, e.g. 'thursday afternoon', 'tomorrow'.
    Example: 'am I free Thursday afternoon?' → range='thursday afternoon'"""
    return CAL.free_slots(range, min_minutes)


# ---------------------------------------------------------------- reminders
@mcp.tool()
def reminder_create(title: str, when: str = "", notes: str = "") -> dict:
    """Create a reminder. Use this when the user says 'remind me' or wants a to-do with a time.
    when: exactly as the user said it ('in 2 hours', 'tomorrow at 9', '30 minutes before tomorrow at 5 pm').
    Example: 'remind me to call the bank at 4pm' → title='Call the bank', when='at 4pm'"""
    return _track(CAL.create_reminder(title, when, notes), "reminders")


@mcp.tool()
def reminder_list(which: str = "today") -> dict:
    """List open reminders. which: 'today', 'overdue' or 'all'. Use this when the user asks about their reminders or
    to-dos. Example: 'what reminders do I have today?' → which='today'"""
    return CAL.list_reminders(which)


@mcp.tool()
def reminder_complete(reminder: str) -> dict:
    """Tick off a reminder as done. Use this when the user says they did something on their list.
    Example: 'I called the bank, tick it off' → reminder='call the bank'"""
    return _track(CAL.complete_reminder(reminder), "completed")


@mcp.tool()
def reminder_delete(reminder: str) -> dict:
    """Delete a reminder (the user confirms in a preview first). Use this when the user wants a reminder removed.
    Example: 'delete the bank reminder' → reminder='bank'"""
    return CAL.delete_reminder(reminder)


# ---------------------------------------------------------------- apps
@mcp.tool()
def app_open(name: str) -> dict:
    """Open (launch) a Mac app. Use this when the user says open/launch/start an app. Example: 'open spotify'"""
    return _track(SYS.app_open(name), "apps")


@mcp.tool()
def app_quit(name: str) -> dict:
    """Quit an app (the user confirms first; unsaved work may be lost). Use this when the user says quit/close an
    app. Example: 'quit spotify' → name='spotify'"""
    return SYS.app_quit(name)


@mcp.tool()
def app_switch(name: str) -> dict:
    """Bring an open app to the front. Use this when the user says switch to / go to an app.
    Example: 'switch to safari'"""
    return SYS.app_switch(name)


@mcp.tool()
def app_list() -> dict:
    """List the apps that are open right now. Use this when the user asks what's open or running."""
    return SYS.app_list()


@mcp.tool()
def folder_open(name: str) -> dict:
    """Open a folder in Finder. Use this when the user wants to open a folder like Downloads or a project folder.
    Example: 'open my downloads folder' → name='downloads'"""
    return SYS.folder_open(name)


@mcp.tool()
def vscode_open(project: str) -> dict:
    """Open a project folder from ~/Projects in VS Code (fuzzy name match). Use this when the user says open a
    project or open something in VS Code. Example: 'open vs code project robin' → project='robin'"""
    return SYS.vscode_open(project)


# ---------------------------------------------------------------- system
@mcp.tool()
def volume_set(action: str = "set", level: int | None = None) -> dict:
    """Change the Mac's volume. action: 'set' (with level 0-100), 'up', 'down', 'mute' or 'unmute'.
    Use this when the user mentions volume, louder, quieter or mute. Example: 'volume to 30' → action='set', level=30"""
    return SYS.volume_set(action, level)


@mcp.tool()
def focus_set(on: bool = True) -> dict:
    """Turn Focus (Do Not Disturb) on or off. Use this when the user says focus mode, do not disturb or silence
    notifications. Example: 'turn on focus' → on=true"""
    return SYS.focus_set(on)


@mcp.tool()
def wifi_status() -> dict:
    """Whether Wi-Fi is on and connected. Use this when the user asks about Wi-Fi or internet."""
    return SYS.wifi_status()


@mcp.tool()
def screenshot_take() -> dict:
    """Take a screenshot, saved on the Desktop (never sent anywhere). Use this when the user asks for a screenshot."""
    return _track(SYS.screenshot(), "files")


@mcp.tool()
def dark_mode_set(mode: str = "toggle") -> dict:
    """Turn dark mode 'on', 'off' or 'toggle'. Use this when the user mentions dark mode or light mode."""
    return SYS.dark_mode_set(mode)


# ---------------------------------------------------------------- files
@mcp.tool()
def file_search(query: str, kind: str = "") -> dict:
    """Find files in the user's home folders with Spotlight (never ~/Library or hidden folders).
    kind: optional, e.g. 'pdf', 'image', 'slides', 'spreadsheet'. Use this when the user asks to find or locate a
    file. Example: 'find my resume pdf' → query='resume', kind='pdf'"""
    return FILES.search(query, kind)


@mcp.tool()
def file_open(path: str) -> dict:
    """Open a file in its usual app. path: from file_search. Use this when the user wants to open a file."""
    return FILES.open(path)


@mcp.tool()
def file_reveal(path: str) -> dict:
    """Show a file in Finder. path: from file_search. Use this when the user asks where a file is or to show it."""
    return FILES.reveal(path)


@mcp.tool()
def file_move(path: str, destination: str) -> dict:
    """Move or rename a file (the user confirms first; never overwrites, never deletes). destination: a folder like
    '~/Documents/College' or just a new name. Example: 'rename resume.pdf to resume-2026.pdf'"""
    return FILES.move(path, destination)


# ---------------------------------------------------------------- hidden helpers (never offered to the model)
@mcp.tool()
def macos_undo(op: str, id: str = "", prev: dict | None = None, level: int = 50, muted: bool = False,
               on: bool = False, name: str = "", path: str = "") -> dict:
    """Reverse one of Robin's own private writes from this session (used by 'undo that')."""
    if op == "delete_event":
        if id not in LEDGER["events"]:
            raise OpsError("I only undo events I created myself")
        CAL.b.delete_event(id)
    elif op == "restore_event":
        if id not in LEDGER["events"] or not prev:
            raise OpsError("I only undo changes I made myself")
        from datetime import datetime

        CAL.b.update_event(id, title=prev["title"], start=datetime.fromisoformat(prev["start"]),
                           end=datetime.fromisoformat(prev["end"]), location=prev.get("location", ""))
    elif op == "delete_reminder":
        if id not in LEDGER["reminders"]:
            raise OpsError("I only undo reminders I created myself")
        CAL.b.delete_reminder(id)
    elif op == "uncomplete_reminder":
        if id not in LEDGER["completed"]:
            raise OpsError("I only undo what I ticked off myself")
        CAL.b.complete_reminder(id, False)
    elif op == "set_volume":
        SYS.restore_volume(level, muted)
    elif op == "focus":
        SYS.focus_set(on)
    elif op == "dark_mode":
        SYS.set_dark(on)
    elif op == "quit_app":
        if name not in LEDGER["apps"]:
            raise OpsError("I only close apps I opened myself")
        SYS.apps.quit(name)
    elif op == "trash_file":
        if path not in LEDGER["files"]:
            raise OpsError("I only remove files I created myself")
        SYS.apps.trash(path)  # to the Trash, recoverable
    else:
        raise OpsError(f"unknown undo step '{op}'")
    return {"status": "undone", "op": op}


@mcp.tool()
def macos_preview(tool: str, args: dict) -> str:
    """Describe what a dangerous tool would do, for Robin's yes/no preview."""
    if tool == "calendar_delete_event":
        return CAL.describe_delete_event(args.get("event", ""), args.get("when") or None)
    if tool == "reminder_delete":
        return CAL.describe_delete_reminder(args.get("reminder", ""))
    if tool == "app_quit":
        return SYS.describe_quit(args.get("name", ""))
    if tool == "file_move":
        return FILES.describe_move(args.get("path", ""), args.get("destination", ""))
    return f"{tool}: {args}"


if __name__ == "__main__":
    mcp.run()
