"""Built-in tools: get_time, system_status (read), fake_send_message (write, only logs). Memory tools: memory/tools.py.

Descriptions follow one pattern so small models pick the right tool: what it does, "Use this when…",
and one short example of what the user might say.
"""

from datetime import datetime

import psutil

from core.actions.send_guard import OutgoingAction
from core.tools.base import Tool, params


def get_time(args: dict) -> dict:
    now = datetime.now().astimezone()
    return {
        "date": now.strftime("%A, %d %B %Y"),
        "time": now.strftime("%H:%M"),
        "timezone": now.tzname(),
        "iso": now.isoformat(timespec="seconds"),
    }


def system_status(args: dict) -> dict:
    gb = 1024**3
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    battery = psutil.sensors_battery()
    out = {
        "cpu_percent": psutil.cpu_percent(interval=0.3),
        "ram_used_percent": vm.percent,
        "ram_available_gb": round(vm.available / gb, 1),
        "disk_free_gb": round(disk.free / gb, 1),
        "disk_used_percent": disk.percent,
    }
    if battery is None:
        out["battery"] = "no battery found"
    else:
        out["battery_percent"] = round(battery.percent)
        out["charging"] = bool(battery.power_plugged)
        if battery.secsleft and battery.secsleft > 0 and not battery.power_plugged:
            out["battery_minutes_left"] = int(battery.secsleft // 60)
    return out


UNDO_DESCRIPTION = ("Undo Robin's last change (an event, reminder, volume, Focus, an app it opened). Use this when the "
                    "user says undo, take that back or revert. Example: 'undo that'")


def undo_tool(executor) -> Tool:
    """'undo that' for the model (the chat also catches it directly). Reverses the last turn's private writes."""

    def undo(args: dict) -> dict:
        done = executor.undo_last()
        if not done:
            return {"status": "nothing_to_undo"}
        return {"status": "undone", "reversed": [w for w, ok, _ in done if ok],
                "failed": [f"{w}: {n}" for w, ok, n in done if not ok]}

    return Tool(name="undo_last", description=UNDO_DESCRIPTION, parameters=params(), kind="local", func=undo,
                tags=["undo", "take that back", "revert", "undo that"], group="core")


def builtin_tools(db, memory=None) -> list[Tool]:
    """get_time, system_status, the memory tools (Step 3, when a MemoryStore is given), fake_send_message."""
    from memory.tools import memory_tools

    def fake_send_message(args: dict) -> dict:
        # Safe test of the safety gate: even with dry run OFF this only records the message locally.
        to, text = str(args.get("to", "")).strip(), str(args.get("text", ""))
        db.record_message("fake", "out", to, text)
        return {"status": "logged only", "to": to, "note": "fake tool: nothing leaves the Mac"}

    return [
        Tool(
            name="get_time",
            description="Current local date, time and timezone. Use this when the user asks the time or date. "
                        "Example: 'what time is it?'",
            parameters=params(),
            kind="read",
            func=get_time,
            tags=["time", "clock", "what date", "what day", "today's date", "date today", "what's the date"],
        ),
        Tool(
            name="system_status",
            description="The Mac's battery level, charging state, CPU, RAM and free disk. Use this when the user asks "
                        "about battery, charge, CPU, memory, storage or how the Mac/laptop is doing. "
                        "Example: 'how's my battery?'",
            parameters=params(),
            kind="read",
            func=system_status,
            tags=["battery", "charge", "charging", "cpu", "ram", "memory usage", "disk", "storage", "laptop", "mac",
                  "system", "power"],
        ),
        *(memory_tools(memory) if memory is not None else []),
        Tool(
            name="fake_send_message",
            description="Send a short text message to a named person. Use this when the user asks to text, message "
                        "or tell someone something. (Test tool: it only logs.) Example: 'tell Rahul I'm running late'",
            parameters=params(
                {"to": {"type": "string", "description": "The person's name, e.g. 'Rahul' or 'Mom'"},
                 "text": {"type": "string", "description": "The exact message text"}},
                ["to", "text"],
            ),
            kind="external_write",
            func=fake_send_message,
            to_action=lambda a: OutgoingAction(
                kind="send", channel="message (test tool, only logged)", recipient=str(a.get("to", "")),
                body=str(a.get("text", "")),
            ),
            tags=["message", "send", "text", "msg", "ping"],  # "tell X" / "let X know": select.py _ACTION
        ),
    ]
