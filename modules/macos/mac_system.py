"""Apps + system controls through built-in macOS commands (`open`, `osascript`, `shortcuts`, `screencapture`,
`networksetup`) and AppKit. Every command goes through `run` (a FakeRunner in tests), never a shell string.

Permissions: volume, open/quit apps, Wi-Fi status need none. Dark mode needs Automation → System Events.
Screenshots need Screen & System Audio Recording. Focus needs two shortcuts (see README).
"""

import difflib
import os
import re
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from mac_errors import OpsError

Runner = Callable[..., str]
FOCUS_ON, FOCUS_OFF = "Robin Focus On", "Robin Focus Off"
APP_ALIASES = {"vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "code": "Visual Studio Code",
               "chrome": "Google Chrome", "word": "Microsoft Word", "excel": "Microsoft Excel",
               "powerpoint": "Microsoft PowerPoint", "outlook": "Microsoft Outlook", "teams": "Microsoft Teams",
               "settings": "System Settings", "system preferences": "System Settings", "mail": "Mail",
               "whatsapp": "WhatsApp", "music": "Music"}


def run_command(args: list[str], timeout: float = 20) -> str:
    """The real runner: no shell, short timeout, plain error message."""
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise OpsError(f"{args[0]} didn't run: {e}") from None
    if p.returncode != 0:
        raise OpsError((p.stderr or p.stdout or f"{args[0]} failed").strip()[:200])
    return p.stdout.strip()


class Apps:
    """Installed and running apps (AppKit). Tests use mac_fakes.FakeApps."""

    DIRS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
            str(Path.home() / "Applications"))

    def installed(self) -> dict[str, str]:
        out = {}
        for d in self.DIRS:
            try:
                for name in os.listdir(d):
                    if name.endswith(".app"):
                        out.setdefault(name[:-4], os.path.join(d, name))
            except OSError:
                continue
        return out

    def _running(self):
        from AppKit import NSApplicationActivationPolicyRegular, NSWorkspace

        return [a for a in NSWorkspace.sharedWorkspace().runningApplications()
                if a.activationPolicy() == NSApplicationActivationPolicyRegular and a.localizedName()]

    def running_apps(self) -> list[str]:
        return sorted({a.localizedName() for a in self._running()})

    def quit(self, name: str) -> bool:
        """Polite quit (the app asks to save unsaved work itself)."""
        hits = [a for a in self._running() if a.localizedName() == name]
        return all(a.terminate() for a in hits) and bool(hits)

    def trash(self, path: str) -> None:
        """Move to the Trash (recoverable), never delete."""
        from Foundation import NSURL, NSFileManager

        ok, _, err = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
            NSURL.fileURLWithPath_(path), None, None)
        if not ok:
            raise OpsError(f"couldn't move it to the Trash: {err}")


def best_match(query: str, names: list[str], cutoff: float = 0.55) -> str | None:
    q = query.strip().lower()
    if not q:
        return None
    low = {n.lower(): n for n in names}
    if q in low:
        return low[q]
    starts = [n for n in names if n.lower().startswith(q)]
    if starts:
        return min(starts, key=len)
    contains = [n for n in names if q in n.lower()]
    if contains:
        return min(contains, key=len)
    m = difflib.get_close_matches(q, list(low), n=1, cutoff=cutoff)
    return low[m[0]] if m else None


class SystemOps:
    def __init__(self, run: Runner = run_command, apps=None, home: Path | None = None,
                 projects_dir: Path | None = None, now: Callable[[], datetime] = datetime.now):
        self.run = run
        self.apps = apps or Apps()
        self.home = home or Path.home()
        self.projects_dir = projects_dir or Path(os.environ.get("ROBIN_PROJECTS_DIR", "") or self.home / "Projects")
        self.now = now

    # ------------------------------------------------------------------ volume
    def _volume(self) -> tuple[int, bool]:
        out = self.run(["osascript", "-e", "get volume settings"])
        vol = re.search(r"output volume:(\d+)", out)
        muted = re.search(r"output muted:(true|false)", out)
        return (int(vol.group(1)) if vol else 50), bool(muted and muted.group(1) == "true")

    def volume_set(self, action: str = "set", level: int | None = None) -> dict:
        action = (action or "set").lower()
        old, was_muted = self._volume()
        undo = {"tool": "macos_undo", "args": {"op": "set_volume", "level": old, "muted": was_muted},
                "what": "the volume change"}
        if action in ("mute", "unmute"):
            self.run(["osascript", "-e", f"set volume {'with' if action == 'mute' else 'without'} output muted"])
            return {"status": "ok", "muted": action == "mute", "volume": old, "undo": undo}
        if action == "up":
            new = old + int(level or 10)
        elif action == "down":
            new = old - int(level or 10)
        else:
            if level is None:
                raise OpsError("what level? say a number from 0 to 100")
            new = int(level)
        new = max(0, min(100, new))
        self.run(["osascript", "-e", f"set volume output volume {new} without output muted"])
        return {"status": "ok", "volume": new, "was": old, "undo": undo}

    def restore_volume(self, level: int, muted: bool) -> None:
        self.run(["osascript", "-e", f"set volume output volume {int(level)} {'with' if muted else 'without'} output muted"])

    # ------------------------------------------------------------------ Focus (needs two shortcuts, see README)
    def focus_set(self, on: bool = True) -> dict:
        name = FOCUS_ON if on else FOCUS_OFF
        names = self.run(["shortcuts", "list"]).splitlines()
        if name not in [n.strip() for n in names]:
            raise OpsError(f"the shortcut '{name}' doesn't exist yet. Create '{FOCUS_ON}' and '{FOCUS_OFF}' in the "
                           "Shortcuts app (modules/macos/README.md, 2 minutes)")
        self.run(["shortcuts", "run", name])
        return {"status": "ok", "focus": "on" if on else "off",
                "undo": {"tool": "macos_undo", "args": {"op": "focus", "on": not on},
                         "what": f"turning Focus {'on' if on else 'off'}"}}

    # ------------------------------------------------------------------ Wi-Fi (read)
    def wifi_status(self) -> dict:
        ports = self.run(["networksetup", "-listallhardwareports"])
        m = re.search(r"Hardware Port: Wi-Fi\s*\nDevice: (\w+)", ports)
        dev = m.group(1) if m else "en0"
        power = self.run(["networksetup", "-getairportpower", dev])
        on = power.strip().lower().endswith("on")
        connected = False
        if on:
            try:
                connected = bool(self.run(["ipconfig", "getifaddr", dev]).strip())
            except OpsError:
                connected = False
        return {"wifi": "on" if on else "off", "connected": connected}

    # ------------------------------------------------------------------ screenshot (saved on the Desktop only)
    def screenshot(self) -> dict:
        stamp = self.now().strftime("%Y-%m-%d at %H.%M.%S")
        path = self.home / "Desktop" / f"Robin screenshot {stamp}.png"
        self.run(["screencapture", "-x", str(path)])
        if not path.exists() or path.stat().st_size == 0:
            raise OpsError("macOS blocked the screenshot. Fix: System Settings → Privacy & Security → Screen & "
                           "System Audio Recording → turn on the app running Robin (Terminal or VS Code)")
        return {"status": "ok", "saved": f"~/Desktop/{path.name}", "note": "saved on this Mac only",
                "undo": {"tool": "macos_undo", "args": {"op": "trash_file", "path": str(path)},
                         "what": "the screenshot (moved to the Trash)"}}

    # ------------------------------------------------------------------ dark mode
    def _dark(self) -> bool:
        try:
            return self.run(["defaults", "read", "-g", "AppleInterfaceStyle"]).strip().lower() == "dark"
        except OpsError:
            return False  # the key is missing in light mode

    def dark_mode_set(self, mode: str = "toggle") -> dict:
        was = self._dark()
        want = (not was) if mode == "toggle" else (mode.lower() in ("on", "dark", "true"))
        self.set_dark(want)
        return {"status": "ok", "dark_mode": "on" if want else "off",
                "undo": {"tool": "macos_undo", "args": {"op": "dark_mode", "on": was},
                         "what": "the dark mode change"}}

    def set_dark(self, on: bool) -> None:
        try:
            self.run(["osascript", "-e", 'tell application "System Events" to tell appearance preferences to '
                      f"set dark mode to {'true' if on else 'false'}"])
        except OpsError as e:
            raise OpsError(f"macOS didn't allow it ({e}). Fix: System Settings → Privacy & Security → Automation → "
                           "the app running Robin → turn on System Events") from None

    # ------------------------------------------------------------------ apps
    def resolve_app(self, name: str) -> str:
        installed = self.apps.installed()
        q = APP_ALIASES.get(name.strip().lower(), name)
        hit = best_match(q, list(installed))
        if not hit:
            raise OpsError(f"I couldn't find an app called '{name}' on this Mac")
        return hit

    def app_open(self, name: str) -> dict:
        app = self.resolve_app(name)
        was_running = app in self.apps.running_apps()
        self.run(["open", "-a", self.apps.installed()[app]])
        out = {"status": "ok", "app": app, "was_running": was_running}
        if not was_running:
            out["undo"] = {"tool": "macos_undo", "args": {"op": "quit_app", "name": app}, "what": f"opening {app}"}
        return out

    def app_switch(self, name: str) -> dict:
        app = self.resolve_app(name)
        self.run(["open", "-a", self.apps.installed()[app]])
        return {"status": "ok", "app": app}

    def describe_quit(self, name: str) -> str:
        try:
            app = self.resolve_app(name)
        except OpsError as e:
            return str(e)
        running = app in self.apps.running_apps()
        return (f"Quit {app}. If it has unsaved work it will ask you to save first; anything unsaved may be lost."
                if running else f"{app} isn't running, so there's nothing to quit.")

    def app_quit(self, name: str) -> dict:
        app = self.resolve_app(name)
        if app not in self.apps.running_apps():
            return {"status": "not_running", "app": app}
        ok = self.apps.quit(app)
        return {"status": "ok" if ok else "asked", "app": app,
                "note": "" if ok else "the app may be waiting for you to save something"}

    def app_list(self) -> dict:
        names = self.apps.running_apps()
        return {"count": len(names), "apps": names}

    # ------------------------------------------------------------------ folders + VS Code projects
    def _dirs(self, roots: list[Path]) -> dict[str, Path]:
        out = {}
        for root in roots:
            try:
                for p in sorted(root.iterdir()):
                    if p.is_dir() and not p.name.startswith("."):
                        out.setdefault(p.name, p)
            except OSError:
                continue
        return out

    def resolve_folder(self, name: str) -> Path:
        raw = name.strip().strip("'\"")
        special = {"desktop": "Desktop", "documents": "Documents", "downloads": "Downloads", "projects": "Projects",
                   "home": "", "pictures": "Pictures", "music": "Music", "movies": "Movies"}
        if raw.lower() in special:
            return self.home / special[raw.lower()]
        p = Path(os.path.expanduser(raw))
        if p.is_absolute() and p.is_dir():
            return p
        roots = [self.home / d for d in ("Desktop", "Documents", "Downloads", "Projects")] + [self.home]
        dirs = self._dirs(roots)
        hit = best_match(raw, list(dirs))
        if not hit:
            raise OpsError(f"I couldn't find a folder called '{name}'")
        return dirs[hit]

    def _inside_home(self, p: Path) -> Path:
        p = p.resolve()
        home = self.home.resolve()
        if p != home and home not in p.parents:
            raise OpsError("I only open folders inside your home folder")
        if any(part.startswith(".") for part in p.relative_to(home).parts) or (home / "Library") in [p, *p.parents]:
            raise OpsError("I don't open hidden or Library folders")
        return p

    def folder_open(self, name: str) -> dict:
        p = self._inside_home(self.resolve_folder(name))
        self.run(["open", str(p)])
        return {"status": "ok", "opened": "~/" + str(p.relative_to(self.home.resolve())) if p != self.home.resolve()
                else "~"}

    def vscode_open(self, project: str) -> dict:
        dirs = self._dirs([self.projects_dir])
        hit = best_match(project, list(dirs))
        if not hit:
            raise OpsError(f"no project folder like '{project}' in ~/{self.projects_dir.name}"
                           + (f" (there are: {', '.join(list(dirs)[:8])})" if dirs else ""))
        path = dirs[hit]
        try:
            self.run(["code", str(path)])
        except OpsError:
            self.run(["open", "-a", "Visual Studio Code", str(path)])
        return {"status": "ok", "project": hit, "opened_in": "VS Code"}
