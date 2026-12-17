"""Setup section "whatsapp" (Step 6) + the doctor rows.

1. Can Robin read WhatsApp's database? (Full Disk Access for the app running Robin; counts only, never a message)
2. Your own number (the ONLY place a WhatsApp test may go while dry run is on: your "Message yourself" chat)
3. With permission: your last ~300 SENT messages → the writing-style profile (counts only shown)
4. Accessibility (so Robin can press Send after your yes) is explained, never forced

Tests never reach the real database: the root conftest points ROBIN_WA_DB at a fake and replaces WaChecks.
"""

import ctypes
import sys
from pathlib import Path

from core.profile import Profile
from core.setup.mac import SETTINGS, host_app
from core.setup.registry import SectionResult, SetupIO, SetupSection, register

WA_MODULE = Path(__file__).resolve().parents[2] / "modules" / "whatsapp"
YES = ("y", "yes", "ok", "sure", "yep", "go ahead")
SENT_LIMIT = 300


def _module() -> None:
    if str(WA_MODULE) not in sys.path:
        sys.path.insert(0, str(WA_MODULE))


class WaChecks:
    """Talks to the real WhatsApp database (read-only, counts only) and asks macOS about Accessibility."""

    def access(self) -> tuple[str, dict]:
        """('granted' / 'no_access' / 'missing' / 'layout' / 'error', counts). Never reads a message."""
        _module()
        from wa_db import ChatDB, DbUnavailable  # noqa: E402

        try:
            return "granted", ChatDB().check()
        except DbUnavailable as e:
            return e.kind, {"problem": str(e)}

    def sent(self, limit: int = SENT_LIMIT) -> list[dict]:
        _module()
        from wa_db import ChatDB  # noqa: E402

        return ChatDB().sent(limit=limit)

    def contacts(self) -> str:
        """macOS Contacts permission: 'granted' / 'denied' / 'not_determined' / 'unavailable' (no dialog)."""
        from core.whatsapp import contacts

        return contacts.permission()

    def ask_contacts(self) -> bool:
        """Shows macOS's Contacts dialog once (read-only use: names and numbers)."""
        from core.whatsapp import contacts

        return contacts.request()

    def accessibility(self) -> bool:
        """Is the app running Robin allowed to press keys (System Events)? Asks macOS WITHOUT showing a dialog."""
        if sys.platform != "darwin":
            return False
        try:
            lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
            lib.AXIsProcessTrusted.restype = ctypes.c_bool
            return bool(lib.AXIsProcessTrusted())
        except (OSError, AttributeError):
            return False


def fda_steps(app: str) -> str:
    return (f"Robin can't open WhatsApp's data yet, because Full Disk Access is off for {app}. Fix it:\n"
            f"  1. {SETTINGS} → Full Disk Access\n"
            f"  2. Turn on {app} (use + to add it if it isn't listed)\n"
            f"  3. Quit {app} completely (Cmd+Q) and open it again\n"
            "  4. Run  uv run robin setup whatsapp  again\n"
            "Only give it to the terminal app that runs Robin (Terminal.app), never to the editor Claude Code runs in.")


def explain(status: str, info: dict, app: str) -> str:
    if status == "no_access":
        return fda_steps(app)
    if status == "missing":
        return ("WhatsApp's database isn't on this Mac yet. Install WhatsApp from the Mac App Store, log in with the QR "
                "code from your phone, let it sync once, then run  uv run robin setup whatsapp  again.")
    if status == "layout":
        return (f"{info.get('problem', 'Unknown layout.')} Nothing was read. Please tell Claude Code the counts above "
                "so Robin can learn this layout.")
    return f"WhatsApp's data couldn't be read ({info.get('problem', status)}). Nothing was changed."


def _number(raw: str) -> str:
    digits = "".join(ch for ch in raw or "" if ch.isdigit())
    return f"+{digits}" if len(digits) >= 10 else ""


def run_whatsapp(profile: Profile, io: SetupIO, checks: WaChecks | None = None, db=None) -> SectionResult:
    from core.db import open_db
    from core.mail.people import PeopleBook
    from memory.style import examples, profile as style

    checks = checks or WaChecks()
    app = host_app()
    io.say("WhatsApp. Robin reads the WhatsApp Mac app's own database, read-only (it never changes it), and sends only "
           "after you type yes in a full preview. Media and voice notes are never opened. Everything stays on this "
           "Mac.")
    if io.ask("Set it up now? yes / later: ").strip().lower() not in YES:
        io.say("Later, then. Run  uv run robin setup whatsapp  whenever you like.")
        return SectionResult(profile, "skipped")
    status, info = checks.access()
    if status != "granted":
        io.say(f"❌ {explain(status, info, app)}")
        return SectionResult(profile, "failed")
    io.say(f"✅ WhatsApp's database is readable ({info.get('layout')} layout, {info.get('chats', 0)} chats, "
           f"{info.get('messages', 0)} messages; only counted).")
    number = _number(io.ask(f"Your own WhatsApp number with the country code, for tests to your 'Message yourself' "
                            f"chat (Enter = keep {profile.whatsapp_number or 'none'}): ")) or profile.whatsapp_number
    missing: list[str] = []
    if number:
        profile = profile.model_copy(update={"whatsapp_number": number})
    else:
        missing.append("your own number (tests to 'Message yourself' stay off)")
    cst = checks.contacts()
    if cst == "not_determined":
        if io.ask("May I look up names in your Mac's Contacts (read-only: names and numbers only), so 'message "
                  "Agra Ka Petha' finds the right chat? yes / no: ").strip().lower() in YES:
            cst = "granted" if checks.ask_contacts() else "denied"
    if cst == "granted":
        io.say("✅ Contacts: Robin can find people by the names you saved (read-only).")
    elif cst == "denied":
        missing.append(f"Contacts ({SETTINGS} → Contacts → turn on {app}), so names you saved are found")
    answer = io.ask(f"May I read your last ~{SENT_LIMIT} SENT WhatsApp messages to learn how you type (length, language "
                    "mix, emojis, lower case)? Only counts are shown. yes / no: ").strip().lower()
    if answer in YES:
        own_db = db is None
        db = db or open_db()
        try:
            sent = checks.sent(SENT_LIMIT)
            people = PeopleBook(db, tuple(profile.mail_college_domains))
            samples = []
            for m in sent:
                group = bool(m.get("group"))
                phone = "" if group else (m.get("to_phone") or _phone_of(m.get("to", "")))
                role = "club" if group else (people.observe_contact(m.get("chat", ""), phone, chatted=True)["category"]
                                             if phone else "friend")
                samples.append({"body": m.get("text", ""), "type": role, "to": phone or f"group:{m.get('chat', '')}",
                                "channel": "whatsapp", "date": m.get("date", "")})
            n = examples.store_samples(db, samples, channel="whatsapp")
            names = tuple(x for x in (profile.full_name, profile.first_name, profile.nickname) if x)
            prof, _ = style.rebuild(db, names)
            chats = len({s["to"] for s in samples})
            from core.whatsapp.lang import describe_mix, language_mix

            mix = language_mix([m.get("text", "") for m in sent])
            io.say(f"✅ Learned from {n} of your messages in {chats} chats." + (
                f" Your chat style: about {prof.chat_words} words, all lower case in {prof.chat_lowercase:.0%}, "
                f"emojis in {prof.chat_emoji:.0%}." if prof is not None and prof.chat_words else "")
                + f" Language mix: {describe_mix(mix)}.")
            if not n:
                missing.append("your sent messages (none found to learn from)")
        finally:
            if own_db:
                db.close()
    else:
        missing.append("how you type (no sent messages read: drafts stay short and plain)")
    if checks.accessibility():
        io.say(f"✅ Accessibility is on for {app}, so Robin can press Send after your yes.")
    else:
        missing.append(f"Accessibility for {app} ({SETTINGS} → Accessibility), so Robin can press Send; until then "
                       "Robin opens the chat with your text typed in and you press Send")
    if missing:  # never a plain "Done, saved." when something was skipped
        io.say("Still missing:\n" + "\n".join(f"  ❌ {m}" for m in missing)
               + "\nRun  uv run robin setup whatsapp  again when you're ready.")
        return SectionResult(profile, "partial")
    return SectionResult(profile, "done")


def _phone_of(jid: str) -> str:
    if "@s.whatsapp.net" not in (jid or ""):
        return ""
    return "+" + "".join(ch for ch in jid.split("@")[0] if ch.isdigit())


def doctor_rows(checks: WaChecks | None = None) -> list[tuple[str, str, str]]:
    """Step 6 doctor rows: database access (Full Disk Access) and the layout check. Counts only."""
    from core.doctor import OK, WARN
    from core.paths import profile_path
    from core.profile import load_profile

    checks = checks or WaChecks()
    app = host_app()
    status, info = checks.access()
    if status == "granted":
        rows = [(OK, "whatsapp db (Full Disk Access)", f"readable by {app} ({info.get('mode', 'read-only')})"),
                (OK, "whatsapp layout", f"{info.get('layout')} layout, {info.get('chats', 0)} chats, "
                                        f"{info.get('messages', 0)} messages")]
    elif status == "no_access":
        rows = [(WARN, "whatsapp db (Full Disk Access)", f"off for {app} → run  uv run robin setup whatsapp  (it "
                                                         "explains the steps)")]
    elif status == "missing":
        rows = [(WARN, "whatsapp db (Full Disk Access)", "WhatsApp Mac app not installed or not logged in yet")]
    else:
        rows = [(WARN, "whatsapp layout", info.get("problem", status)[:120])]
    try:
        p = load_profile(profile_path())
    except Exception:
        p = None
    rows.append((OK, "your WhatsApp number", "saved (tests only go to your 'Message yourself' chat)")
                if p and p.whatsapp_number else (WARN, "your WhatsApp number", "not set → uv run robin setup whatsapp"))
    return rows


register(SetupSection(name="whatsapp", title="WhatsApp (read your chats read-only; send only after a yes)", step=6,
                      run=run_whatsapp))
