"""`robin setup moodle --catch`: catch the Moodle app token with Robin's own moodlemobile:// handler (Step 7).

Why: some Moodles (SSO) only hand out the mobile-app token right after a fresh login, by redirecting the browser to
`moodlemobile://token=<base64>`. A browser has no handler for that scheme, so the token is lost. Robin's tiny
"Robin Moodle Catcher" app (apple/MoodleCatcher, no Dock icon) is that handler:

1. Robin makes a one-time passport (kept in memory) and listens on a private Unix socket in its data folder
   (moodle_catch.sock, 0600, removed afterwards).
2. You open the launch.php link in a NEW private window, sign in with Microsoft, and click "Open" when the browser
   asks to open Robin Moodle Catcher.
3. The catcher only HANDS the address to the waiting Robin over that socket (it never touches the Keychain), shows
   Robin's answer as a notification and quits. Robin checks the address was made for THIS Moodle and THIS passport
   (md5(site + passport)) within 10 minutes, and is the ONLY writer of the Keychain items "moodle_token" /
   "moodle_privatetoken" (old ones, e.g. made by an older catcher, are deleted first; if macOS won't let Robin
   delete one, it says exactly what to remove in Keychain Access). Then it checks the token with
   core_webservice_get_site_info and prints only the site's name and your name.

The token is never printed, logged or written anywhere but the Keychain.
"""

import base64
import binascii
import hashlib
import json
import os
import re
import secrets as pysecrets
import subprocess
import time
from pathlib import Path
from urllib.parse import unquote

from core import paths

SOCKET = "moodle_catch.sock"
MAX_AGE = 600  # seconds a passport stays valid
WAIT = 300  # seconds Robin waits for the catcher
BUNDLE_ID = "local.robin.MoodleCatcher"
APP_NAME = "Robin Moodle Catcher.app"
SCHEME = "moodlemobile"
CATCHER_DIR = paths.REPO_ROOT / "apple" / "MoodleCatcher"
TOKEN_NAME, PRIVATE_NAME = "moodle_token", "moodle_privatetoken"


class CatchError(ValueError):
    """A plain reason (never contains the token)."""


# ---------------------------------------------------------------- the socket (0600, in the data folder)
def socket_path() -> Path:
    raw = os.environ.get("ROBIN_CATCH_SOCKET")  # tests: a short path (Unix socket paths are limited to 104 bytes)
    return Path(raw) if raw else paths.data_dir() / SOCKET


def _listen(path: Path, poll: float):
    from core.net import unix_listener

    return unix_listener(path, poll)


def _close(srv, path: Path) -> None:
    try:
        srv.close()
    finally:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------- parsing + checking (the catcher's rules)
def parse_url(url: str) -> tuple[str, str, str]:
    """'moodlemobile://token=<base64>' → (signature, token, private token or ''). Accepts missing padding,
    URL-safe base64, percent-encoding and a trailing slash."""
    t = unquote((url or "").strip())
    if not t.lower().startswith(f"{SCHEME}://"):
        raise CatchError("that isn't a moodlemobile:// address")
    m = re.search(r"token=([A-Za-z0-9+/=_-]+)", t)
    if not m:
        raise CatchError("the address has no token part")
    text = ""
    for raw in (m.group(1), m.group(1).rstrip("/")):  # a browser may add a trailing slash
        raw = raw.replace("-", "+").replace("_", "/").rstrip("=")
        try:
            text = base64.b64decode(raw + "=" * (-len(raw) % 4), validate=True).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            continue
        if ":::" in text:
            break
    if ":::" not in text:
        raise CatchError("the token part couldn't be decoded")
    parts = text.split(":::")
    if len(parts) < 2 or not re.fullmatch(r"[0-9a-f]{32}", parts[0]) or not re.fullmatch(r"[0-9A-Za-z]{32}",
                                                                                          parts[1]):
        raise CatchError("the token part isn't in Moodle's format")
    return parts[0], parts[1], parts[2] if len(parts) > 2 and re.fullmatch(r"[0-9A-Za-z]{16,64}", parts[2]) else ""


def signature_ok(sig: str, site: str, passport: str) -> bool:
    site = site.rstrip("/")
    variants = {site, site + "/"}
    if site.startswith("https://"):
        variants.add("http://" + site[len("https://"):])
    return any(hashlib.md5(f"{v}{passport}".encode()).hexdigest() == sig for v in variants)


def check_url(url: str, site: str, passport: str, created: float, now: float | None = None) -> tuple[str, str]:
    """The address the catcher handed over → (token, private token). Raises CatchError with a plain reason."""
    if (time.time() if now is None else now) - created > MAX_AGE:
        raise CatchError("that login attempt is more than 10 minutes old: run  uv run robin setup moodle --catch  "
                         "again")
    sig, token, private = parse_url(url)
    if not signature_ok(sig, site, passport):
        raise CatchError("the address was made for a different login attempt or a different Moodle")
    return token, private


def store_tokens(token: str, private: str = "") -> None:
    """Robin is the ONLY writer of these Keychain items: old ones (maybe made by an older catcher app, with an
    access list Robin can't use) are deleted first. Raises CatchError with exact steps if macOS won't allow it."""
    from core import secrets

    for name in (TOKEN_NAME, PRIVATE_NAME):
        try:
            secrets.delete_secret(name)
        except Exception:
            raise CatchError(f"macOS won't let Robin remove the old Keychain item \"{name}\" (made by the older "
                             "catcher app). Open Keychain Access, search \"robin\", delete \"" + name + "\", then run "
                             " uv run robin setup moodle --catch  again") from None
    try:
        secrets.set_secret(TOKEN_NAME, token)
        if private:
            secrets.set_secret(PRIVATE_NAME, private)
    except Exception as e:
        raise CatchError(f"the Keychain refused to save the token ({type(e).__name__})") from None


# ---------------------------------------------------------------- the app: installed + registered?
def handler_app() -> str:
    """The app macOS opens moodlemobile:// links with ('' if none). Asks LaunchServices; opens nothing."""
    try:
        from AppKit import NSWorkspace
        from Foundation import NSURL

        url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(NSURL.URLWithString_(f"{SCHEME}://check"))
        return str(url.path()) if url is not None else ""
    except Exception:
        return ""


def catcher_installed() -> bool:
    """Installed, registered for moodlemobile://, and the same version as the repo's (else it's rebuilt)."""
    import plistlib

    app = handler_app()
    if not app.endswith(APP_NAME):
        return False
    try:
        with open(Path(app) / "Contents" / "Info.plist", "rb") as f:
            have = plistlib.load(f)
        with open(CATCHER_DIR / "Info.plist", "rb") as f:
            want = plistlib.load(f)
    except (OSError, ValueError):
        return False
    return have.get("CFBundleIdentifier") == BUNDLE_ID and have.get("CFBundleVersion") == want.get("CFBundleVersion")


def install_catcher() -> tuple[bool, str]:
    """Build the catcher, copy it to ~/Applications and register it for moodlemobile:// (apple/MoodleCatcher/build.sh)."""
    try:
        r = subprocess.run(["/bin/bash", str(CATCHER_DIR / "build.sh")], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, type(e).__name__
    last = (r.stderr or r.stdout or "").strip().splitlines()
    return r.returncode == 0, last[-1] if last else ""


# ---------------------------------------------------------------- `robin setup moodle --catch`
STEPS = ("Connecting Moodle with the Moodle app login. Your password never touches me.\n"
         "  1. Open a NEW private window in your browser (Brave: Cmd+Shift+N)\n"
         "  2. Paste this link and press Enter:\n     {url}\n"
         "  3. Sign in with Microsoft\n"
         "  4. When the browser asks to open \"Robin Moodle Catcher\", click Open\n"
         "  5. If macOS asks whether Robin (python) may use \"moodle_token\" from your Keychain, click Always Allow\n"
         "I'll wait here for up to {mins} minutes.")
TIMEOUT = ("Nothing arrived in {mins} minutes, so nothing was saved. Try this:\n"
           "  - Use a NEW private window, so Moodle sees a fresh sign-in (it only gives the token right after one)\n"
           "  - Check the catcher is installed:  uv run robin doctor  (\"moodle catcher\")\n"
           "  - If the browser didn't ask to open Robin Moodle Catcher, open the link in Safari instead\n"
           "  - Then run  uv run robin setup moodle --catch  again (a new link each time; the old one has expired)")


def catch_flow(profile, io, checks=None, *, wait: float = WAIT, poll: float = 1.0, clock=time.time,
               installed=catcher_installed, install=install_catcher):
    """Returns the (updated) profile. Prints only the site name and the user's name, never the token."""
    from core.net import host_of
    from core.setup.moodle import MoodleChecks, launch_url, normalise_url

    base = profile.moodle_url or normalise_url(io.ask("Your Moodle's address (e.g. https://lms.yourcollege.edu):"))
    if not base:
        io.say("I need your Moodle's address first.")
        return profile
    if not installed():
        io.say("Installing Robin Moodle Catcher (a tiny app that hands the Moodle login to me, no Dock icon)…")
        ok, why = install()
        if not ok or not installed():
            io.say("I couldn't install it" + (f" ({why})" if why else "") + ". Run  bash apple/MoodleCatcher/build.sh  "
                   "in the repo and send me what it says. The calendar link route still works.")
            return profile
    start = clock()
    passport = str(pysecrets.randbelow(9 * 10**9) + 10**9)
    path = socket_path()
    srv = _listen(path, poll)
    io.say(STEPS.format(url=launch_url(base, passport), mins=int(wait // 60)))
    got = None
    try:
        while clock() - start < wait:
            try:
                conn, _ = srv.accept()
            except OSError:  # socket.timeout: nothing yet
                continue
            with conn:
                conn.settimeout(10)
                data = b""
                try:
                    while len(data) < 16384:
                        part = conn.recv(4096)
                        if not part:
                            break
                        data += part
                except OSError:
                    pass
                url = data.decode("utf-8", errors="replace").strip()
                try:
                    token, private = check_url(url, base, passport, start, clock())
                    store_tokens(token, private)  # the only Keychain writer
                    conn.sendall(b"ok")
                    got = token
                except CatchError as e:
                    conn.sendall(f"error: {e}".encode())
                    io.say(f"The login didn't go through: {e}.")
                    if "Keychain" in str(e) or "macOS won't let" in str(e):
                        return profile
                    continue  # a stale / wrong address: keep waiting for the right one
            if got:
                break
    finally:
        _close(srv, path)
        url = data = None  # noqa: F841 (nothing of the address kept around)
    if not got:
        io.say(TIMEOUT.format(mins=int(wait // 60)))
        return profile
    from core.setup.moodle import _module

    _module()
    from moodle_ws import MoodleError  # noqa: E402

    try:
        info = (checks or MoodleChecks()).ops(base, got, None).ws.call("core_webservice_get_site_info")
    except MoodleError as e:
        io.say(f"The token arrived, but Moodle didn't accept it ({e.kind}). Run  uv run robin setup moodle --catch  "
               "again.")
        return profile
    except Exception as e:
        io.say(f"The token is saved, but I couldn't reach Moodle to check it ({type(e).__name__}).")
        return profile
    profile = profile.model_copy(update={"moodle_url": base, "connected_hosts": sorted(
        set(profile.connected_hosts) | {host_of(base)})})
    from core.moodle.connection import moodle_connection

    conn_state = moodle_connection(profile)  # the same check sync / mirror / doctor use: they can't disagree
    io.say(f"Connected to {info.get('sitename') or 'your Moodle'} as {info.get('fullname') or 'you'}. "
           + (conn_state.line() if not conn_state.ok else "Run  uv run robin sync  to read it."))
    return profile


def doctor_row() -> tuple[str, str, str]:
    from core.doctor import OK, WARN

    if catcher_installed():
        return OK, "moodle catcher", "installed and registered for moodlemobile:// links"
    other = handler_app()
    return WARN, "moodle catcher", ("another app handles moodlemobile:// (" + Path(other).name + ")" if other else
                                    "not installed") + " → uv run robin setup moodle --catch"
