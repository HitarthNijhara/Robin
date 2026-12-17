"""macOS notifications shown as "Robin" (Step 8): through Robin's own tiny app (apple/RobinNotifier → ~/Applications/
Robin.app), never osascript (that shows as Script Editor). The text goes in a private file (0600) that the app reads and
removes, never on a command line. If the app isn't installed, only the chat line is shown (doctor says how to fix it).
"""

import json
import os
import plistlib
import subprocess
import tempfile
import uuid
from pathlib import Path

from core import paths

APP_NAME = "Robin.app"
BUNDLE_ID = "local.robin.Notifier"
NOTIFIER_DIR = Path(__file__).resolve().parent.parent / "apple" / "RobinNotifier"
SETTINGS_PATH = "System Settings → Notifications → Robin"


def app_path() -> Path:
    return Path.home() / "Applications" / APP_NAME


def installed(app: Path | None = None) -> bool:
    """Installed and the same version as the repo's (else `robin setup notifications` rebuilds it)."""
    app = app or app_path()
    try:
        with open(app / "Contents" / "Info.plist", "rb") as f:
            have = plistlib.load(f)
        with open(NOTIFIER_DIR / "Info.plist", "rb") as f:
            want = plistlib.load(f)
    except (OSError, ValueError):
        return False
    return have.get("CFBundleIdentifier") == BUNDLE_ID and have.get("CFBundleVersion") == want.get("CFBundleVersion")


def install(run=subprocess.run) -> tuple[bool, str]:
    try:
        r = run(["/bin/bash", str(NOTIFIER_DIR / "build.sh")], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, type(e).__name__
    last = (r.stderr or r.stdout or "").strip().splitlines()
    return r.returncode == 0, last[-1] if last else ""


def _spool() -> Path:
    return paths.subdir("cache")


def notify(title: str, text: str, run=subprocess.run, app: Path | None = None) -> bool:
    """Show one notification as Robin. Returns False (nothing shown) if the app isn't installed."""
    if os.environ.get("ROBIN_NO_NOTIFY") and run is subprocess.run:  # tests
        return False
    app = app or app_path()
    if not installed(app):
        return False
    first = (text.splitlines()[0] if text else "")[:240]
    fd, name = tempfile.mkstemp(prefix="notify-", suffix=".json", dir=_spool())
    with os.fdopen(fd, "w") as f:  # mkstemp makes it 0600
        json.dump({"title": f"{title}" if title else "Robin", "body": first}, f)
    try:
        run(["/usr/bin/open", "-g", "-n", "-a", str(app), "--args", "--file", name], capture_output=True, timeout=15)
        return True
    except (OSError, subprocess.TimeoutExpired):
        Path(name).unlink(missing_ok=True)
        return False


def status(run=subprocess.run, app: Path | None = None) -> str:
    """'allowed' / 'denied' / 'not-asked' / 'not-installed' / 'unknown' (asks the app; shows nothing)."""
    if os.environ.get("ROBIN_NO_NOTIFY") and run is subprocess.run:  # tests never launch the real app
        return "unknown"
    app = app or app_path()
    if not installed(app):
        return "not-installed"
    out = _spool() / f"notify-status-{uuid.uuid4().hex}.txt"
    try:
        run(["/usr/bin/open", "-W", "-g", "-n", "-a", str(app), "--args", "--status", str(out)], capture_output=True,
            timeout=20)
        words = out.read_text().split()
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    finally:
        out.unlink(missing_ok=True)
    if not words:
        return "unknown"
    if words[0] == "allowed" and words[1:2] == ["off"]:
        return "alerts-off"
    return words[0]


def doctor_row(run=subprocess.run, app: Path | None = None) -> tuple[str, str, str]:
    from core.doctor import OK, WARN

    st = status(run, app)
    msg = {"allowed": (OK, "allowed: skills notify as Robin"),
           "alerts-off": (WARN, f"allowed, but alerts are off → {SETTINGS_PATH}: turn on alerts"),
           "denied": (WARN, f"turned off → {SETTINGS_PATH}: Allow notifications"),
           "not-asked": (WARN, "not asked yet → uv run robin setup notifications (macOS asks once)"),
           "not-installed": (WARN, "Robin.app isn't installed (only chat lines) → uv run robin setup notifications"),
           }.get(st, (WARN, f"couldn't check → {SETTINGS_PATH}"))
    return msg[0], "notifications", msg[1]


def setup(io_print=print, run=subprocess.run) -> int:
    """`robin setup notifications`: build + install Robin.app, then one test notification (macOS asks to allow)."""
    if not installed():
        io_print("Building Robin.app (shows notifications as Robin; about a minute)…")
        ok, why = install(run)
        if not ok:
            io_print(f"Couldn't build it: {why}. Xcode command line tools needed:  xcode-select --install")
            return 1
    notify("Robin", "Notifications are working.", run)
    io_print("Sent a test notification. If macOS asks, click Allow. If nothing appeared: " + SETTINGS_PATH + " → Allow "
             "notifications. Check with  uv run robin doctor  (\"notifications\").")
    return 0
