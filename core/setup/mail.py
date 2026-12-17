"""Setup sections "mail" and "style" (Step 5).

mail:  checks the Mac Mail app is set up with the college Microsoft 365 account (Microsoft Exchange in Internet
       Accounts) and syncing, that the app running Robin may control Mail (Automation), then asks the user's own
       address(es), full name for signatures and a default signature. Shows ✅/❌.
style: explains what is analysed, asks permission BEFORE reading any sent mail (or takes pasted samples instead),
       builds the writing-style profile locally and shows it in plain words to approve or edit.

Tests never reach the real Mail app: the root conftest replaces MailChecks.
"""

import ctypes
import re
import subprocess
import sys
import time
from pathlib import Path

from core.mail.people import PERSONAL_DOMAINS, PeopleBook, categorise
from core.mail.text import addresses, domain
from core.profile import Profile
from core.setup.mac import SETTINGS, host_app
from core.setup.registry import SectionResult, SetupIO, SetupSection, register

MAIL_MODULE = Path(__file__).resolve().parents[2] / "modules" / "mail"
YES = ("y", "yes", "ok", "sure", "yep", "go ahead")


def _fourcc(s: str) -> int:
    return int.from_bytes(s.encode(), "big")


class MailChecks:
    """Talks to the real Mail app (status, sent samples) and asks macOS about the Automation permission."""

    def automation(self, ask: bool = False) -> str:
        """'granted' / 'denied' / 'not_determined' / 'not_running' / 'unavailable'. ask=False never shows a dialog."""
        if sys.platform != "darwin":
            return "unavailable"
        try:
            cs = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreServices.framework/CoreServices")

            class AEDesc(ctypes.Structure):
                _fields_ = [("descriptorType", ctypes.c_uint32), ("dataHandle", ctypes.c_void_p)]

            desc = AEDesc()
            bid = b"com.apple.mail"
            cs.AECreateDesc.argtypes = [ctypes.c_uint32, ctypes.c_char_p, ctypes.c_long, ctypes.POINTER(AEDesc)]
            if cs.AECreateDesc(_fourcc("bund"), bid, len(bid), ctypes.byref(desc)) != 0:
                return "unavailable"
            fn = cs.AEDeterminePermissionToAutomateTarget
            fn.restype = ctypes.c_int32
            fn.argtypes = [ctypes.POINTER(AEDesc), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_bool]
            code = fn(ctypes.byref(desc), _fourcc("****"), _fourcc("****"), ask)
            cs.AEDisposeDesc(ctypes.byref(desc))
        except (OSError, AttributeError):
            return "unavailable"
        return {0: "granted", -1743: "denied", -1744: "not_determined", -600: "not_running"}.get(code, f"error {code}")

    def _ops(self):
        sys.path.insert(0, str(MAIL_MODULE))
        from mail_backend import real_backend  # noqa: E402  (the module's own code, so setup tests the same path)
        from mail_ops import MailOps  # noqa: E402

        return MailOps(real_backend())

    def status(self) -> dict:
        return self._ops().status()

    def full_disk_access(self) -> str:
        """Can this app read Mail's local index? 'granted' / 'no_access' / 'missing' / 'layout' / 'error'.
        Reads only table names, never an email."""
        mail_errors()
        from mail_index import access_status  # noqa: E402

        return access_status()

    def sent_reader(self, own: list[str], college_domains: list[str], limit: int = 200):
        """Reads ONLY the user's own Sent folders, college first, in batches (modules/mail/mail_ops.SentReader)."""
        mail_errors()
        from mail_backend import real_backend  # noqa: E402
        from mail_ops import SentReader  # noqa: E402

        return SentReader(real_backend(), own, college_domains, limit)

    @staticmethod
    def open_mail() -> None:
        subprocess.run(["open", "-g", "-a", "Mail"], capture_output=True, timeout=20)


def mail_errors():
    """The Mail module's error types (they name the real cause: timeout, permission, Mail not running)."""
    if str(MAIL_MODULE) not in sys.path:
        sys.path.insert(0, str(MAIL_MODULE))
    import mail_errors as me  # noqa: E402

    return me


def explain(e: Exception, app: str, again: str = "uv run robin setup style", where: str = "") -> str:
    """The REAL cause and the REAL fix for a Mail failure (never "run setup mail" when that isn't the problem).
    `where` names the account / folder Mail got stuck on."""
    me = mail_errors()
    if isinstance(e, me.MailTimeout):
        account = where.split(" › ")[0] if where else ""
        return (f"Mail didn't answer in time{f' while reading {where}' if where else ''}. Mail is most likely still "
                f"syncing or downloading {f'your {account} account' if account else 'an account'} (a college account "
                "can take a while after it's added). Wait until it has finished (in Mail: Window → Activity shows "
                f"nothing running), then run  {again}  again.")
    if isinstance(e, me.MailPermission):
        return (f"macOS isn't letting {app} control Mail (Automation is off). Fix: {SETTINGS} → Automation → {app} → "
                f"turn on Mail, then run  {again}  again.")
    if isinstance(e, me.MailNotRunning):
        return f"Mail isn't open and didn't start. Open the Mail app, let it finish loading, then run  {again}  again."
    return f"Mail reported a problem ({str(e)[:120]}). Try again in a minute:  {again}"


FDA_STEPS = ("System Settings → Privacy & Security → Full Disk Access → click + (enter your password) → Applications "
             "→ Utilities → Terminal → Open → make sure its switch is on → quit Terminal (⌘Q) and open it again")


def fda_line(status: str, app: str) -> str:
    """One ✅/❌ line about reading Mail's local index (the fast way), with the exact fix."""
    if status == "granted":
        return f"✅ Full Disk Access for {app}: I read Mail's own index (fast; emails stay on this Mac)"
    if status == "no_access":
        return (f"❌ Full Disk Access is off for {app}, so reading mail is slow (through the Mail app). Fix: "
                f"{FDA_STEPS}, then run  uv run robin setup mail  again. Only give it to Terminal, the app Robin runs "
                "in: never to the app Claude Code runs in.")
    if status == "missing":
        return "⚠️  Mail hasn't built its index yet: open Mail, let it finish syncing, then run  uv run robin setup mail"
    if status == "layout":
        return ("⚠️  Mail's index has a layout I don't know yet, so reading goes through the Mail app (slower). "
                "Mention the doctor line to Claude Code.")
    if status == "unavailable":
        return "⚠️  Full Disk Access check: macOS only"
    return "⚠️  Mail's index couldn't be read just now: reading goes through the Mail app (slower)"


def _mark(ok: bool) -> str:
    return "✅" if ok else "❌"


def _fix_automation(app: str) -> str:
    return f"Fix: {SETTINGS} → Automation → {app} → turn on Mail, then run  uv run robin setup mail  again."


def run_mail(profile: Profile, io: SetupIO, checks: MailChecks | None = None) -> Profile:
    checks = checks or MailChecks()
    app = host_app()
    io.say("Email. I read your mail through the Mac Mail app, where your college Microsoft 365 account (and Gmail, if "
           "you added it) already syncs. Nothing leaves this Mac, I never open links or attachments, and sending "
           "always needs your yes.")
    if io.ask("Set it up now? yes / later: ").strip().lower() not in YES:
        io.say("Later, then. Run  uv run robin setup mail  whenever you like.")
        return SectionResult(profile, "skipped")

    installed = Path("/System/Applications/Mail.app").exists() or sys.platform != "darwin"
    io.say(f"{_mark(installed)} Mail app" + ("" if installed else " not found (it ships with macOS)."))
    st = checks.automation()
    if st == "not_running":
        io.say("Mail isn't open: starting it in the background.")
        checks.open_mail()
        time.sleep(3)
        st = checks.automation()
    if st == "not_determined":
        io.say(f"macOS will now ask whether {app} may control Mail. Click OK (Allow).")
    if st == "denied":
        io.say(f"❌ Automation → Mail is off for {app}. {_fix_automation(app)}")
        return SectionResult(profile, "failed")
    try:
        status = checks.status()  # the first real call: this is when macOS asks (once)
    except Exception as e:  # permission refused, Mail slow or not open…
        io.say("❌ I couldn't read Mail. " + explain(e, app, "uv run robin setup mail"))
        return SectionResult(profile, "failed")
    io.say(f"✅ Automation → Mail allowed for {app} (for drafts and sending)")
    fda = checks.full_disk_access()
    io.say(fda_line(fda, app))
    if app != "Terminal":
        io.say("Note: run me from Terminal.app (the app that gets Full Disk Access), and keep Claude Code in a "
               "different app (VS Code's terminal or iTerm) that does NOT have Full Disk Access.")

    accounts = status.get("accounts") or []
    io.say(f"{_mark(bool(accounts))} Mail accounts: {len(accounts)}"
           + ("" if accounts else ". Fix: System Settings → Internet Accounts → add your account, turn on Mail."))
    # Exchange accounts report type "ews"/"exchange" (or a name saying so); otherwise any account on a non-personal
    # domain counts as the college one
    exchange = [a for a in accounts if re.search(r"ews|exchange|microsoft|office ?365|outlook",
                                                 f"{a.get('type', '')} {a.get('name', '')}", re.I)]
    exchange = exchange or [a for a in accounts if any(domain(e) not in PERSONAL_DOMAINS for e in a.get("emails") or [])]
    io.say(f"{_mark(bool(exchange))} College Microsoft 365 account"
           + (f" ({exchange[0].get('name') or 'Exchange'})" if exchange else
              ": none found. Fix: System Settings → Internet Accounts → Add Account → Microsoft Exchange → sign in "
              "with your college email → turn on Mail. (If your college account is in Mail some other way, that's "
              "fine too.)"))
    syncing = bool(status.get("recent"))
    io.say(f"{_mark(syncing)} Syncing: {status.get('recent', 0)} email(s) in your inbox in the last 7 days"
           + ("" if syncing else ". If that's wrong, open Mail and check the account is online (Mailbox → Take "
                                 "All Accounts Online)."))
    io.say(f"{'✅' if status.get('spotlight') else '⚠️ '} Spotlight mail search"
           + (" available (fast search inside emails)" if status.get("spotlight") else
              " not available: searching inside emails will be slower (subjects and senders are still fast)"))

    found = [e.lower() for a in accounts for e in (a.get("emails") or [])]
    found = sorted(dict.fromkeys(found), key=lambda e: domain(e) in PERSONAL_DOMAINS)  # college first
    current = profile.mail_addresses or found
    raw = io.ask("Your own email address(es), comma-separated. The first is where test emails go. "
                 f"(Enter = {', '.join(current) or 'none'}): ").strip()
    mine = addresses(raw) or current
    full_name = io.ask(f"Your full name for signing emails (Enter = {profile.full_name or 'skip'}): ").strip() \
        or profile.full_name
    sig_now = profile.mail_signature or full_name
    sig_raw = io.ask("Signature under formal emails. Type \\n for a new line, e.g. 'Your Name\\nB.Tech CSE, 2nd year'. "
                     f"(Enter = \"{sig_now}\"): ").strip()
    signature = sig_raw.replace("\\n", "\n") if sig_raw else sig_now
    exchange_domains = {domain(e) for a in exchange for e in a.get("emails") or []}
    college = sorted({domain(a) for a in mine if domain(a) and domain(a) not in PERSONAL_DOMAINS
                      and (not exchange_domains or domain(a) in exchange_domains)})
    io.say(f"✅ Your addresses: {', '.join(mine) or 'none'} · signature: \"{signature.replace(chr(10), ' / ')}\"")
    io.say("Try it: say \"any new emails?\" or \"who's waiting for a reply?\". Restart me after this so the Mail "
           "module picks up your address. Next: uv run robin setup style")
    new = profile.model_copy(update={"mail_addresses": mine, "full_name": full_name, "mail_signature": signature,
                                     "mail_college_domains": college})
    return SectionResult(new, "done" if accounts and exchange and syncing and fda == "granted" else "partial")


# ---------------------------------------------------------------- style
_PROF_GREETING = re.compile(r"(?i)^\s*(?:respected|dear)\s+(?:sir|ma'?am|madam|prof|professor|dr)\b")


def recipient_type(email: str, body: str, people: PeopleBook) -> str:
    row = people.by_email(email)
    if row is not None and row["role"]:
        return row["role"]
    first = (body or "").strip().split("\n", 1)[0]
    cat, _ = categorise("", email, "", college_domains=people.college_domains)
    if cat != "other":
        return cat
    if _PROF_GREETING.match(first):
        return "professor"
    if domain(email) in PERSONAL_DOMAINS or (body.strip() and body.strip() == body.strip().lower()):
        return "friend"
    return "other"


def _paste(io: SetupIO) -> list[dict]:
    out = []
    while True:
        first = io.ask(f"Paste an email you wrote ({len(out)} so far). End it with a line containing only END. "
                       "(Enter on an empty line = done): ")
        if not first.strip():
            break
        lines = [first]
        while lines[-1].strip() != "END":
            nxt = io.ask("")
            if nxt is None:
                break
            lines.append(nxt)
            if len(lines) > 200:
                break
        body = "\n".join(ln for ln in lines if ln.strip() != "END")
        kind = io.ask("Who was it to? professor / TA / admin / club / friend / family / other: ").strip()
        from core.mail.people import norm_category

        out.append({"body": body, "type": norm_category(kind) or "other", "to": ""})
    return out


SLOW_SECONDS = 90  # if the rest would take longer than this, offer to stop with what's been read
QUICK_PASS = 50


def _read_sent(io: SetupIO, reader, app: str) -> tuple[list[dict], str]:
    """Read sent mail in batches with a progress line. Returns (samples, problem). Samples read before a failure are
    kept; `problem` is the real cause in plain words ('' if all went well)."""
    me = mail_errors()
    try:
        boxes = reader.boxes()
    except me.MailError as e:
        return [], explain(e, app)
    except Exception as e:  # never a traceback in setup
        return [], explain(me.MailError(str(e)), app)
    if not boxes:
        return [], ("I couldn't find a Sent folder in your own mail accounts on this Mac. If you only just added the "
                    "account, Mail may still be syncing: wait for it to finish, then run  uv run robin setup style  "
                    "again.")
    io.say("Reading only your Sent folders, newest first (" + ", ".join(reader.label(b) for b in boxes) + "). "
           "Only counted here, never shown.")
    samples: list[dict] = []
    asked, start, problem = False, reader.clock(), ""
    try:
        for got, done, total in reader.read():
            samples += got
            io.say(f"Reading sent mail… {done}/{total}")
            elapsed = reader.clock() - start
            left = elapsed / done * (total - done) if done else 0
            if not asked and done >= QUICK_PASS and done < total and left > SLOW_SECONDS:
                asked = True
                answer = io.ask(f"Mail is slow (about {left / 60:.0f} more minute(s) for the rest). Build your profile "
                                f"from the {done} read so far, and read more another time? yes / no (keep reading): ")
                if answer.strip().lower() in YES:
                    break
    except me.MailError as e:
        where = reader.stopped_early.rsplit("reading ", 1)[-1] if reader.stopped_early else ", ".join(reader.skipped)
        problem = explain(e, app, where=where)
    except Exception as e:  # anything unexpected: keep what was read, say it plainly, never a traceback
        problem = explain(me.MailError(f"{type(e).__name__}: {e}"), app)
    if reader.skipped and not problem:
        problem = (f"I skipped {', '.join(reader.skipped)}: " + explain(me.MailTimeout(""), app,
                                                                        where=reader.skipped[0]))
    if reader.not_downloaded:
        io.say(f"({reader.not_downloaded} sent email(s) aren't downloaded on this Mac yet, so I skipped them.)")
    return samples, problem


def run_style(profile: Profile, io: SetupIO, checks: MailChecks | None = None, db=None) -> SectionResult:
    from core.db import open_db
    from memory.style import examples, profile as style

    checks = checks or MailChecks()
    app = host_app()
    io.say("Your writing style. So that drafts sound like you and never like an AI, I can learn from your last ~200 "
           "SENT emails (only your own Sent folders, college account first): the greetings and sign-offs you use, "
           "how long and how formal you are with professors, TAs, offices, clubs and friends, your punctuation and "
           "capitals, emojis, phrases you often use and ones you never use. Everything stays in Robin's private "
           "folder on this Mac and is never sent anywhere; `uv run robin wipe` deletes it.")
    answer = io.ask("May I read your sent mail for this? yes / paste (paste a few samples instead) / no: ")
    answer = answer.strip().lower()
    own_db = db is None
    db = db or open_db()
    try:
        people = PeopleBook(db, tuple(profile.mail_college_domains))
        samples: list[dict] = []
        source = ""
        if answer in YES:
            reader = checks.sent_reader(profile.mail_addresses, profile.mail_college_domains)
            raw, problem = _read_sent(io, reader, app)
            samples = [{**s, "type": recipient_type(s.get("to", ""), s.get("body", ""), people)} for s in raw]
            source = "sent emails"
            if problem and samples:
                io.say(f"⚠️  I stopped early: {problem}\nI'll build your profile from the {len(samples)} I read; run  "
                       "uv run robin setup style  again later to learn from more.")
            elif problem:
                io.say(f"❌ I couldn't read your sent mail. {problem}")
                if io.ask("Paste a few emails you wrote instead, right now? paste / later: ").strip().lower() \
                        .startswith("paste"):
                    samples, source = _paste(io), "pasted samples"
            elif samples:
                io.say(f"Read {len(samples)} sent email(s).")
        elif answer.startswith("paste"):
            samples, source = _paste(io), "pasted samples"
        else:
            io.say("Fine. Drafts will stay short, plain and polite, with no AI phrases, until you build it: "
                   "uv run robin setup style")
            return SectionResult(profile, "skipped")
        if not samples:
            io.say("No samples, so there's nothing to learn from yet. Drafts stay short and plain for now.")
            return SectionResult(profile, "failed" if answer in YES else "skipped")
        names = tuple(x for x in (profile.full_name, profile.first_name, profile.nickname) if x)
        prof = style.build(samples, source=source, names=names, old=style.load())
        removed = style.drop_non_rules(prof)
        examples.store_samples(db, samples)
        style.save(prof)
        io.say(f"Built from {prof.sample_count} {source}. Here's your style in plain words:\n" + style.describe(prof))
        if removed:
            io.say(f"(I removed {len(removed)} saved note(s) that weren't instructions for your drafts.)")
        while True:
            reply = io.ask("Does that sound like you? yes / or tell me what to change (e.g. \"I never write 'Dear', I "
                           "write 'Hi'\"): ").strip()
            if not reply or reply.lower() in YES or style.approves(reply):
                break
            if not style.is_instruction(reply):  # a comment, not an instruction: never saved as a rule
                io.say(style.NOT_A_RULE)
                continue
            prof = style.confirm_rule(prof, reply, io.ask, io.say)
        io.say("See or edit it any time:  uv run robin style  (or /style in the chat).")
        return SectionResult(profile, "done")
    finally:
        if own_db:
            db.close()


register(SetupSection(name="mail", title="Email through the Mail app (college account, your address, signature)",
                      step=5, run=run_mail))
register(SetupSection(name="style", title="Your writing style (from your sent mail, with permission)", step=5,
                      run=run_style))
