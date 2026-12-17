"""Setup section "moodle" (Step 7) + the doctor rows. READ-ONLY Moodle.

1. Your Moodle's address (the only Moodle host Robin may contact).
2. Route a, the calendar export link (Moodle → Calendar → Import or export calendars → Export calendar → Get
   calendar URL): pasted with hidden input → Keychain (`moodle_calendar_url`). Always on once set.
3. Route b, the Moodle app token, through the official app login flow: Robin gives you a
   `admin/tool/mobile/launch.php?service=moodle_mobile_app` link, you sign in with Microsoft in YOUR browser, and copy
   the `moodlemobile://token=…` address it ends on (Developer Tools → Network → launch.php → Location). Robin checks it
   was made for this login (an md5 of your Moodle's address + a one-time passport) and that it works, then keeps it in
   the Keychain (`moodle_token`). Fallback: the "Moodle app QR code" on your Moodle profile page, if your college turned
   it on. Your password never touches Robin. Neither works → Robin runs on the calendar only and says so.
4. For the calculators: your college's grade scale (asked, never guessed), the % cutoffs if you know them, this
   semester's credits per course, the attendance rule, your CGPA so far.
Nothing here is printed but counts. Tests use the FAKE Moodle (modules/moodle/moodle_fake.py).
"""

import base64
import hashlib
import re
import secrets as pysecrets
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from core.profile import Profile
from core.setup.registry import SectionResult, SetupIO, SetupSection, register

MODULE = Path(__file__).resolve().parents[2] / "modules" / "moodle"
YES = ("y", "yes", "ok", "sure", "yep", "go ahead")


def _module() -> None:
    if str(MODULE) not in sys.path:
        sys.path.insert(0, str(MODULE))


def normalise_url(raw: str) -> str:
    """'lms.example.edu/my/' → 'https://lms.example.edu' (scheme + host + any sub-folder Moodle lives in)."""
    t = (raw or "").strip()
    if not t:
        return ""
    if "://" not in t:
        t = "https://" + t
    u = urlsplit(t)
    path = re.split(r"/(?:login|my|course|calendar|admin|user|mod)\b", u.path or "")[0].rstrip("/")
    return f"{u.scheme}://{u.netloc}{path}"


def launch_url(base: str, passport: str) -> str:
    return (f"{base}/admin/tool/mobile/launch.php?service=moodle_mobile_app&passport={passport}"
            "&urlscheme=moodlemobile")


class TokenError(ValueError):
    pass


def decode_launch(pasted: str, base: str, passport: str) -> str:
    """'moodlemobile://token=<base64>' → the web-service token, after checking it was made for THIS Moodle and THIS
    login attempt (md5(site address + passport)). Raises TokenError in plain words."""
    t = (pasted or "").strip().strip('"').strip("'")
    m = re.search(r"token=([A-Za-z0-9+/=_-]+)", t)
    if not m:
        raise TokenError("that doesn't look like the moodlemobile://token=… address")
    raw = m.group(1)
    try:
        text = base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        raise TokenError("the token part couldn't be read; copy the whole address again") from None
    parts = text.split(":::")
    if len(parts) < 2 or not re.fullmatch(r"[0-9a-f]{32}", parts[1]):
        raise TokenError("the token part couldn't be read; copy the whole address again")
    sig = parts[0]
    ok = {hashlib.md5(f"{b}{passport}".encode()).hexdigest() for b in (base, base + "/", base.replace("https://",
                                                                                                     "http://"))}
    if sig not in ok:
        raise TokenError("that address came from a different login attempt or a different site: start again")
    return parts[1]


class MoodleChecks:
    """The network side of setup (only your Moodle's host, through core/net). Tests pass a fake transport."""

    def __init__(self, transport=None):
        self.transport = transport

    def client(self, base: str):
        from core.net import guarded_client, host_of

        kw = {"transport": self.transport} if self.transport is not None else {}
        return guarded_client([host_of(base)], **kw)

    def ops(self, base: str, token: str | None, cal: str | None):
        _module()
        from moodle_ops import MoodleOps  # noqa: E402

        return MoodleOps(base, token, cal, self.client(base), pause=0 if self.transport else None)

    def qr_token(self, base: str, qr_text: str) -> str:
        """The 'Moodle app QR code' text → a token (the official QR login exchange; same network, 10 minutes)."""
        q = parse_qs(urlsplit(qr_text.strip().replace("moodlemobile://", "", 1)).query)
        key, uid = (q.get("qrlogin") or [""])[0], (q.get("userid") or [""])[0]
        if not key or not uid:
            raise TokenError("that QR text has no qrlogin key")
        r = self.client(base).post(f"{base}/lib/ajax/service-nologin.php", json=[{
            "index": 0, "methodname": "tool_mobile_get_tokens_for_qr_login",
            "args": {"qrloginkey": key, "userid": int(uid)}}], timeout=30)
        data = (r.json() or [{}])[0]
        token = (data.get("data") or {}).get("token", "")
        if data.get("error") or not re.fullmatch(r"[0-9a-f]{32}", token or ""):
            raise TokenError("Moodle didn't accept that QR code (it lasts 10 minutes and needs the same Wi-Fi)")
        return token


def _pairs(raw: str, number=float) -> dict:
    out = {}
    for k, v in re.findall(r"([A-Za-z0-9][\w+\-]*)\s*[=:]\s*(\d+(?:\.\d+)?)", raw or ""):
        out[k.strip().upper() if len(k) <= 3 else k.strip()] = number(v)
    return out


CAL_STEPS = ("Route a, the calendar link (deadlines). In your browser, on your Moodle:\n"
             "  1. Open {base}/calendar/export.php  (or Calendar → Import or export calendars → Export calendar)\n"
             "  2. Events to export: All events · Time period: Recent and next 60 days\n"
             "  3. Click \"Get calendar URL\" and copy the whole link it shows\n"
             "The link carries a private key, so I'll keep it in your Keychain only.")
TOKEN_STEPS = ("Route b, the Moodle app login (grades, attendance, submission status, outlines). Your password never "
               "touches me:\n"
               "  1. In Chrome, open a new tab and press Cmd+Option+I (Developer Tools) → Network tab → tick "
               "\"Preserve log\"\n"
               "  2. Paste this link in that tab and sign in with Microsoft if asked:\n     {url}\n"
               "  3. The page will try to open the Moodle app and seem to do nothing. In the Network list, click the "
               "last \"launch.php\" → Headers → Response Headers → copy the whole \"Location\" value (it starts "
               "with moodlemobile://token=)\n"
               "  4. Paste it here (hidden). Type qr instead to use the QR code on your Moodle profile page.")


def run_moodle(profile: Profile, io: SetupIO, checks: MoodleChecks | None = None) -> SectionResult:
    from core import secrets
    from core.net import host_of

    checks = checks or MoodleChecks()
    io.say("Moodle, read-only: I'll read your deadlines, and with the app login your grades, attendance and course "
           "outlines. I never submit, upload or change anything there.")
    raw = io.ask(f"Your Moodle's address{f' [{profile.moodle_url}]' if profile.moodle_url else ''} "
                 "(e.g. https://lms.yourcollege.edu), Enter to skip:").strip()
    base = normalise_url(raw) or profile.moodle_url
    if not base:
        io.say("Later, then. Run  uv run robin setup moodle  when you're ready.")
        return SectionResult(profile, "skipped")
    host = host_of(base)
    profile = profile.model_copy(update={"moodle_url": base, "connected_hosts": sorted(
        set(profile.connected_hosts) | {host})})
    worked = []

    # route a: the calendar export
    io.say(CAL_STEPS.format(base=base))
    cal = io.ask_secret("Paste the calendar link (hidden), Enter to skip:").strip()
    if cal:
        if host_of(cal) != host:
            io.say(f"That link isn't on {host}, so I didn't keep it.")
        else:
            st = checks.ops(base, None, cal).status()
            if st["calendar"] == "ok":
                secrets.set_secret("moodle_calendar_url", cal)
                io.say(f"Calendar link works: {st.get('events', 0)} events. Saved to your Keychain.")
                worked.append("calendar")
            else:
                io.say(f"I couldn't read that calendar link ({st['calendar']}). Copy it again from step 3.")
    elif secrets.get_secret("moodle_calendar_url"):
        worked.append("calendar")

    # route b: the app token
    passport = str(pysecrets.randbelow(10**9))
    io.say(TOKEN_STEPS.format(url=launch_url(base, passport)))
    pasted = io.ask_secret("Paste the moodlemobile://token=… address (hidden), or qr, Enter to skip:").strip()
    token = ""
    try:
        if pasted.lower() == "qr":
            io.say("On your Moodle: your name (top right) → Profile → \"Moodle app QR code\". Scan it with your phone's "
                   "camera, copy the link it shows and paste it here within 10 minutes (same Wi-Fi as this Mac).")
            token = checks.qr_token(base, io.ask_secret("QR link (hidden):"))
        elif pasted:
            token = decode_launch(pasted, base, passport)
    except TokenError as e:
        io.say(f"I couldn't use that: {e}.")
    except Exception as e:  # network trouble: plain words, never the token
        io.say(f"I couldn't reach your Moodle to check it ({type(e).__name__}).")
    snap = None
    if token:
        st = checks.ops(base, token, None).status()
        if st["token"] == "valid":
            secrets.set_secret("moodle_token", token)
            io.say(f"The Moodle app login works ({st.get('functions', 0)} read functions open to you). Saved to your "
                   "Keychain.")
            worked.append("token")
            snap = checks.ops(base, token, None).snapshot()
            past = sum(1 for c in snap["courses"] if c.get("past"))
            io.say(f"Found {len(snap['courses']) - past} current courses" + (f" ({past} past)" if past else "") +
                   f", {len(snap['assignments'])} assignments, {len(snap['grades'])} grades. Course files are read "
                   "in the background (uv run robin moodle mirror).")
        else:
            io.say(f"Moodle didn't accept that token ({st['token']}). Try the steps again.")
    elif secrets.get_secret("moodle_token"):
        worked.append("token")
    if not worked:
        io.say("Neither route worked, so Moodle answers stay off for now. Nothing about your password was stored.")
    elif "token" not in worked:
        io.say("I'll run on the calendar link only: deadlines yes; grades, attendance and submission status no.")

    # the calculators: never guessed
    io.say("For grade maths I need your college's own grade scale. I won't guess it.")
    scale = _pairs(io.ask("Grade scale as letter=points, comma-separated (e.g. A=10, A-=9, B=8), Enter to skip:"))
    cut = _pairs(io.ask("Minimum overall % per letter, if your college publishes it (e.g. A=85, A-=80), Enter to "
                        "skip:"))
    codes = [c["code"] for c in (snap or {}).get("courses", []) if not c.get("past")]
    credits = dict(profile.course_credits)
    if codes:
        for code in codes:
            got = io.ask(f"Credits for {code}{f' [{credits[code]:g}]' if code in credits else ''} (Enter to skip):")
            if re.fullmatch(r"\s*\d+(?:\.\d+)?\s*", got or ""):
                credits[code] = float(got)
    else:
        credits.update(_pairs(io.ask("This semester's credits as course=credits (e.g. CS101=4, BIO110=3), Enter "
                                     "to skip:")))
    target = io.ask(f"Minimum attendance your college requires, in % [{profile.attendance_target:g}]:").strip()
    prev = io.ask("Your CGPA so far and the credits it covers (e.g. 8.2 over 40), Enter if this is your first "
                  "semester:")
    m = re.search(r"(\d+(?:\.\d+)?)\D+(\d+(?:\.\d+)?)", prev or "")
    update = {"grade_scale": scale or profile.grade_scale, "grade_cutoffs": cut or profile.grade_cutoffs,
              "course_credits": credits}
    if re.fullmatch(r"\d{2,3}(?:\.\d+)?", target):
        update["attendance_target"] = float(target)
    if m:
        update["cgpa_before"], update["credits_before"] = float(m.group(1)), float(m.group(2))
    profile = profile.model_copy(update=update)
    return SectionResult(profile, "done" if worked else "partial")


def doctor_rows(checks: MoodleChecks | None = None) -> list[tuple[str, str, str]]:
    """Step 7: the calendar link, the app token (valid / expired) and the last sync. Counts only."""
    from core import paths, secrets
    from core.doctor import BAD, OK, WARN
    from core.profile import load_profile

    try:
        profile = load_profile(paths.profile_path())
    except Exception:
        profile = None
    base = getattr(profile, "moodle_url", "") if profile else ""
    from core.setup.moodle_catch import doctor_row as catcher_row

    try:  # the module's manifest must parse, or Robin silently has no Moodle tools (the bug after bbebc58)
        from core.security.manifest import load_manifest

        load_manifest(MODULE / "manifest.toml")
        manifest_row = (OK, "moodle module", "manifest OK")
    except Exception as e:
        manifest_row = (BAD, "moodle module", f"manifest broken ({type(e).__name__}): Moodle tools can't load")
    if not base:
        return [(WARN, "Moodle", "not set up → uv run robin setup moodle"), manifest_row, catcher_row()]
    from core.moodle.connection import moodle_connection

    conn = moodle_connection(profile, live=False)
    rows = [manifest_row, catcher_row(),
            (OK, "moodle connection", "connected" + (" (calendar only)" if conn.mode == "calendar" else ""))
            if conn.ok else (BAD, "moodle connection", conn.reason)]
    cal = secrets.get_secret("moodle_calendar_url")
    token = secrets.get_secret("moodle_token")
    try:
        st = (checks or MoodleChecks()).ops(base, token, cal).status()
    except Exception as e:
        st = {"calendar": f"failed ({type(e).__name__})" if cal else "not set",
              "token": f"failed ({type(e).__name__})" if token else "not set"}
    rows.append((OK, "moodle calendar", f"works ({st.get('events', 0)} events)") if st["calendar"] == "ok" else
                (WARN, "moodle calendar", "not set → uv run robin setup moodle") if st["calendar"] == "not set" else
                (BAD, "moodle calendar", f"{st['calendar']} → paste a new link in  uv run robin setup moodle"))
    rows.append((OK, "moodle token", f"exists, valid ({st.get('functions', 0)} read functions)")
                if st["token"] == "valid"
                else (WARN, "moodle token", "none saved: calendar only → uv run robin setup moodle --catch")
                if st["token"] == "not set" else
                (BAD, "moodle token", f"exists but {st['token']} → log in again: uv run robin setup moodle --catch"))
    try:
        from core.db import DB

        db = DB()
        r = db.conn.execute("SELECT value FROM memory_meta WHERE key = 'timeline.moodle.last_sync'").fetchone()
        db.close()
        rows.append((OK if r else WARN, "moodle last sync", r["value"][:16].replace("T", " ") if r else
                     "never → /sync in Robin (then every 3 hours while it runs)"))
        from core.moodle import mirror

        db2 = DB()
        p = mirror.progress(db2)
        db2.close()
        rows.append((OK if p["files"] and not p["pending"] and not p["failed"] else WARN, "moodle mirror",
                     f"{p['downloaded']}/{p['files']} files, {p['mb']} MB on disk, {p['skipped']} skipped, "
                     f"{p['failed']} failed, {p['chunks']} passages indexed ({p['state']})" if p["files"] else
                     "nothing yet (starts after the first Moodle sync; robin moodle mirror --status)"))
    except Exception:
        rows.append((WARN, "moodle last sync", "couldn't read the database"))
    return rows


register(SetupSection(name="moodle", title="Moodle (read-only: deadlines, grades, attendance) + calculators", step=7,
                      run=run_moodle))
