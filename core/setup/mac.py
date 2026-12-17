"""Setup section "mac" (Step 4): permissions for Robin's Mac hands, tested one by one (✅/❌), and the
calendar + reminders list Robin should write to once dry run is off.

macOS gives permissions to the APP that runs Robin (Terminal, VS Code, iTerm…, later the Robin app), not to
Robin itself. Running Robin from another app, or at login (Step 14), means granting them again there.
"""

import os
import subprocess

from core.profile import Profile
from core.setup.registry import SectionResult, SetupIO, SetupSection, register

SETTINGS = "System Settings → Privacy & Security"
FOCUS_SHORTCUTS = ("Robin Focus On", "Robin Focus Off")


def host_app() -> str:
    """Best guess at the app running Robin (the one macOS asks about)."""
    tp = os.environ.get("TERM_PROGRAM", "")
    return {"Apple_Terminal": "Terminal", "vscode": "Visual Studio Code", "iTerm.app": "iTerm",
            "WarpTerminal": "Warp", "ghostty": "Ghostty"}.get(tp, tp or "the app you run Robin from")


class MacChecks:
    """Permission checks. status() never shows a dialog; request() may (once). Tests use a fake."""

    def status(self, kind: str) -> str:
        """'granted' / 'not_determined' / 'denied' / 'restricted' / 'write_only' / 'unavailable'."""
        try:
            import EventKit
        except ImportError:
            return "unavailable"
        t = EventKit.EKEntityTypeEvent if kind == "event" else EventKit.EKEntityTypeReminder
        code = int(EventKit.EKEventStore.authorizationStatusForEntityType_(t))
        return {0: "not_determined", 1: "restricted", 2: "denied", 3: "granted", 4: "write_only"}.get(code, "unknown")

    def request(self, kind: str) -> bool:
        import threading

        import EventKit

        store, done, box = EventKit.EKEventStore.alloc().init(), threading.Event(), {}

        def handler(granted, error):
            box["ok"] = bool(granted)
            done.set()

        if kind == "event":
            store.requestFullAccessToEventsWithCompletion_(handler)
        else:
            store.requestFullAccessToRemindersWithCompletion_(handler)
        done.wait(180)
        return box.get("ok", False)

    def automation(self) -> bool:
        """Asks System Events for the appearance (the first time macOS shows an Allow dialog)."""
        r = subprocess.run(["osascript", "-e", 'tell application "System Events" to get dark mode of appearance '
                            "preferences"], capture_output=True, text=True, timeout=60)
        return r.returncode == 0

    def screen_recording(self, ask: bool = False) -> bool:
        """CGPreflightScreenCaptureAccess (no dialog), or CGRequestScreenCaptureAccess (opens Settings once)."""
        import ctypes

        try:
            cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        except OSError:
            return False
        fn = cg.CGRequestScreenCaptureAccess if ask else cg.CGPreflightScreenCaptureAccess
        fn.restype = ctypes.c_bool
        return bool(fn())

    def focus_shortcuts(self) -> list[str]:
        """Which of Robin's two Focus shortcuts are missing."""
        try:
            r = subprocess.run(["shortcuts", "list"], capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return list(FOCUS_SHORTCUTS)
        have = {line.strip() for line in r.stdout.splitlines()}
        return [s for s in FOCUS_SHORTCUTS if s not in have]

    def calendars(self, kind: str) -> list[str]:
        """Names of writable calendars / reminder lists (only names, shown to the user to pick one)."""
        import EventKit

        store = EventKit.EKEventStore.alloc().init()
        t = EventKit.EKEntityTypeEvent if kind == "event" else EventKit.EKEntityTypeReminder
        return sorted({c.title() for c in store.calendarsForEntityType_(t) or [] if c.allowsContentModifications()})


def _mark(ok: bool) -> str:
    return "✅" if ok else "❌"


def _pick(io: SetupIO, names: list[str], what: str, current: str) -> str:
    names = [n for n in names if n != "Robin Test"]
    if not names:
        io.say(f"I couldn't see any {what}s to choose from. You can run `robin setup mac` again later.")
        return current
    listing = "  ".join(f"{i}. {n}" for i, n in enumerate(names, 1))
    answer = io.ask(f"Which {what} should I use once dry run is off? {listing}  (number, Enter = "
                    f"{'keep ' + current if current else 'decide later'})").strip()
    if answer.isdigit() and 1 <= int(answer) <= len(names):
        return names[int(answer) - 1]
    match = next((n for n in names if n.lower() == answer.lower()), "")
    return match or current


def run_mac(profile: Profile, io: SetupIO, checks: MacChecks | None = None) -> Profile:
    checks = checks or MacChecks()
    app = host_app()
    io.say("Mac permissions. These let me use your calendar, reminders and a few settings. macOS grants them to "
           f"the app I'm running in ({app}), not to me: if you start me from another app, or at login later, "
           "they need granting again there.")
    if io.ask("Set them up now? yes / later: ").strip().lower() not in ("y", "yes", "ok", "sure"):
        io.say("Later, then. Run  uv run robin setup mac  whenever you like.")
        return SectionResult(profile, "skipped")

    results = {}
    for kind, label, pane in (("event", "Calendars", "Calendars"), ("reminder", "Reminders", "Reminders")):
        st = checks.status(kind)
        if st == "not_determined":
            io.say(f"{label}: macOS will now ask. Click Allow (Full Access).")
            checks.request(kind)
            st = checks.status(kind)
        ok = st == "granted"
        results[label] = ok
        io.say(f"{_mark(ok)} {label}" + ("" if ok else f" ({st.replace('_', ' ')}). Fix: {SETTINGS} → {pane} → turn on "
                                         f"{app} (Full Access), then run  uv run robin setup mac  again."))

    io.say("Automation (dark mode): macOS may ask whether I may control System Events. Click OK.")
    ok = checks.automation()
    results["Automation"] = ok
    io.say(f"{_mark(ok)} Automation → System Events" + ("" if ok else f". Fix: {SETTINGS} → Automation → {app} → "
                                                                  "turn on System Events."))

    ok = checks.screen_recording()
    if not ok:
        io.say("Screenshots need Screen Recording. macOS will open the setting; turn it on for "
               f"{app}, then restart {app}.")
        checks.screen_recording(ask=True)
    results["Screen Recording"] = ok
    io.say(f"{_mark(ok)} Screen & System Audio Recording (screenshots)" + (
        "" if ok else f". Fix: {SETTINGS} → Screen & System Audio Recording → {app}."))

    missing = checks.focus_shortcuts()
    results["Focus shortcuts"] = not missing
    io.say(f"{_mark(not missing)} Focus shortcuts" + ("" if not missing else (
        f": create {', '.join(repr(m) for m in missing)} in the Shortcuts app (each is one 'Set Focus' action: "
        "Do Not Disturb on / off). Steps: modules/macos/README.md.")))
    io.say("✅ Accessibility: not needed yet (I don't click or type for you).")

    cal, lst = profile.mac_calendar, profile.mac_reminder_list
    if results.get("Calendars"):
        cal = _pick(io, checks.calendars("event"), "calendar", cal)
    if results.get("Reminders"):
        lst = _pick(io, checks.calendars("reminder"), "reminders list", lst)
    io.say("While dry run is on I only ever write to a calendar and a list named 'Robin Test'. "
           + (f"Once it's off: calendar '{cal}'" if cal else "Once it's off: no calendar chosen yet")
           + (f", reminders list '{lst}'." if lst else ", no reminders list chosen yet."))
    alert = profile.calendar_alert_minutes
    raw = io.ask("Every event I add gets an alert, so your phone notifies you too (Google calendars sync it). "
                 f"Minutes before? (Enter = {alert if alert is not None else 'none'}, 0 = at the start, "
                 "'none' = no alert): ").strip().lower()
    if raw.isdigit():
        alert = int(raw)
    elif raw in ("none", "no", "off"):
        alert = None
    new = profile.model_copy(update={"mac_calendar": cal, "mac_reminder_list": lst, "calendar_alert_minutes": alert})
    return SectionResult(new, "done" if all(results.values()) else "partial")


register(SetupSection(name="mac", title="Mac permissions + default calendar/list", step=4, run=run_mac))
