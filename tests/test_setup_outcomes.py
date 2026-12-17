"""Setup never claims success it didn't have, and `robin setup style` survives a slow / stuck Mail.

Mail is simulated by the FAKE mailbox (modules/mail/mail_fakes.py: timeouts, slowness on a fake clock, emails not yet
downloaded). No Mail app, no real email.
"""

import sys
from pathlib import Path

import pytest

from core.profile import Profile
from core.setup import run_setup
from memory.style import profile as style
from tests.conftest import FakeIO

MAIL = Path(__file__).resolve().parent.parent / "modules" / "mail"
sys.path.insert(0, str(MAIL))

from mail_errors import MailPermission, MailTimeout  # noqa: E402
from mail_fakes import FakeMailBackend  # noqa: E402
from mail_ops import SentReader  # noqa: E402

ME = ["sam.test@example.edu", "sam.test@example.com"]
FALSE_SUCCESS = ("Done", "Saved", "Everything is in order")


def me_profile(**kw):
    return Profile(full_name="Sam Test", mail_addresses=list(ME), mail_college_domains=["example.edu"], **kw)


class StyleChecks:
    """MailChecks for the style section, backed by the fake mailbox with slow/stuck knobs."""

    def __init__(self, tmp_path, **knobs):
        self.backend = FakeMailBackend(tmp_path / "mail.json", **knobs)
        self.readers = []

    def automation(self, ask=False):
        return "granted"

    def sent_reader(self, own, college, limit=200):
        r = SentReader(self.backend, own, college, limit, clock=self.backend.clock)
        self.readers.append(r)
        return r


def style_run(tmp_path, monkeypatch, answers, **knobs):
    import core.setup.mail

    checks = StyleChecks(tmp_path, **knobs)
    monkeypatch.setattr(core.setup.mail, "MailChecks", lambda: checks)
    io = FakeIO(answers)
    path = tmp_path / "profile.json"
    from core.profile import save_profile

    save_profile(me_profile(), path)
    from core.profile import load_profile

    p = run_setup(load_profile(path), io, path, only="style")
    return io, checks, p


def said(io) -> str:
    return "\n".join(io.said)


# ---------------------------------------------------------------- 1 + 2: batches, progress, own Sent folders only
def test_reads_in_batches_with_progress_only_own_sent_folders_college_first(tmp_path, monkeypatch):
    io, checks, p = style_run(tmp_path, monkeypatch, ["yes", "yes"], extra_sent=60)
    out = said(io)
    assert "Reading only your Sent folders, newest first (College › Sent Items, Google › [Gmail]/Sent Mail)" in out
    progress = [s for s in io.said if s.startswith("Reading sent mail… ")]
    assert progress == ["Reading sent mail… 25/67", "Reading sent mail… 50/67", "Reading sent mail… 65/67",
                        "Reading sent mail… 67/67"]
    assert checks.backend.touched_folders == {("College", "Sent Items"), ("Google", "[Gmail]/Sent Mail")}
    assert style.load().sample_count == 67
    assert io.said[-1] == "Done, sir. Saved."  # it really did save
    assert "style" in p.sections_done


def test_fewer_emails_than_the_limit_is_fine(tmp_path, monkeypatch):
    io, _, _ = style_run(tmp_path, monkeypatch, ["yes", "yes"])
    assert "Reading sent mail… 7/7" in said(io) and style.load().sample_count == 7


def test_only_my_own_accounts_are_read(tmp_path):
    b = FakeMailBackend(tmp_path / "m.json")
    r = SentReader(b, ["sam.test@example.com"], ["example.edu"])
    assert [SentReader.label(x) for x in r.boxes()] == ["Google › [Gmail]/Sent Mail"]  # the college account isn't mine here
    list(r.read())
    assert b.touched_folders == {("Google", "[Gmail]/Sent Mail")}


# ---------------------------------------------------------------- slow / stuck Mail
def test_slow_listing_falls_back_to_a_shorter_window(tmp_path, monkeypatch):
    io, checks, _ = style_run(tmp_path, monkeypatch, ["yes", "yes"], index_timeouts=1)  # 2-year listing times out
    assert style.load().sample_count == 7 and io.said[-1] == "Done, sir. Saved."


def test_a_stuck_batch_is_retried_smaller(tmp_path, monkeypatch):
    io, checks, _ = style_run(tmp_path, monkeypatch, ["yes", "yes"], extra_sent=60, batch_timeouts={2})
    assert style.load().sample_count == 67  # batch 2 timed out once, then worked as 10 + 10 + 5
    assert "stopped early" not in said(io)


def test_mail_stops_answering_midway_keeps_what_was_read(tmp_path, monkeypatch):
    # batch 2 times out, and so does its first smaller retry (call 3): stop early, keep the first 25
    io, checks, _ = style_run(tmp_path, monkeypatch, ["yes", "yes"], extra_sent=60, batch_timeouts={2, 3})
    out = said(io)
    assert "I stopped early" in out and "while reading College › Sent Items" in out
    assert "still syncing or downloading your College account" in out and "Window → Activity" in out
    assert "setup mail" not in out  # setup mail passed: never the wrong fix
    assert style.load().sample_count == 25
    assert io.said[-1] == "Done, sir. Saved."  # the profile from 25 emails WAS saved


def test_slow_mail_offers_a_smaller_first_pass(tmp_path, monkeypatch):
    # 3 s per email: after 50 emails, the other 17 would take ~51 s... make it slower so the rest > 90 s
    io, checks, _ = style_run(tmp_path, monkeypatch, ["yes", "yes", "yes"], extra_sent=150, seconds_per_email=3)
    out = said(io)
    assert "Mail is slow" in "\n".join(io.asked)
    assert "Reading sent mail… 50/" in out and "Reading sent mail… 75/" not in out
    assert style.load().sample_count == 50


def test_keep_reading_when_i_say_no_to_the_quick_pass(tmp_path, monkeypatch):
    io, checks, _ = style_run(tmp_path, monkeypatch, ["yes", "no", "yes"], extra_sent=150, seconds_per_email=3)
    assert style.load().sample_count == 157


def test_not_downloaded_emails_are_skipped_and_said(tmp_path, monkeypatch):
    io, _, _ = style_run(tmp_path, monkeypatch, ["yes", "yes"], extra_sent=30, not_downloaded=10)
    assert "10 sent email(s) aren't downloaded on this Mac yet" in said(io)
    assert style.load().sample_count == 27


# ---------------------------------------------------------------- 3 + 4 + 5: real cause, no false success, paste offer
def test_total_failure_names_the_cause_offers_paste_and_never_says_saved(tmp_path, monkeypatch):
    io, checks, p = style_run(tmp_path, monkeypatch, ["yes", "later"], index_timeouts=99)
    out = said(io)
    assert "❌ I couldn't read your sent mail." in out and "still syncing or downloading your College account" in out
    assert "setup mail" not in out
    assert "Paste a few emails you wrote instead, right now?" in "\n".join(io.asked)  # offered right there
    assert style.load() is None
    assert not any(w in s for s in io.said for w in FALSE_SUCCESS)
    assert io.said[-1] == "Nothing was saved for this section, sir."
    assert "style" not in p.sections_done


def test_paste_right_after_a_failure_builds_the_profile(tmp_path, monkeypatch):
    sample = ["Respected Sir,", "", "Could I submit the report by Monday?", "", "Thank you,", "Sam Test", "END",
              "professor", ""]
    io, _, _ = style_run(tmp_path, monkeypatch, ["yes", "paste", *sample, "yes"], index_timeouts=99)
    prof = style.load()
    assert prof is not None and prof.source == "pasted samples" and prof.greetings["professor"] == ["Respected Sir,"]
    assert io.said[-1] == "Done, sir. Saved."


def test_permission_error_names_automation_not_setup_mail(tmp_path, monkeypatch):
    import core.setup.mail

    class Denied(StyleChecks):
        def sent_reader(self, own, college, limit=200):
            class R:
                skipped, not_downloaded, stopped_early = [], 0, ""

                def boxes(self):
                    raise MailPermission("not allowed")

            return R()

    monkeypatch.setattr(core.setup.mail, "MailChecks", lambda: Denied(tmp_path))
    io = FakeIO(["yes", "later"])
    run_setup(me_profile(), io, tmp_path / "p.json", only="style")
    out = said(io)
    assert "Automation is off" in out and "Automation →" in out and "setup mail" not in out
    assert io.said[-1] == "Nothing was saved for this section, sir."


# ---------------------------------------------------------------- 4: every section, every failure / skip
class MacFake:
    def __init__(self, ok):
        self.ok = ok

    def status(self, kind):
        return "granted" if self.ok else "denied"

    def request(self, kind):
        return self.ok

    def automation(self):
        return self.ok

    def screen_recording(self, ask=False):
        return self.ok

    def focus_shortcuts(self):
        return [] if self.ok else ["Robin Focus On"]

    def calendars(self, kind):
        return ["Home"]


class MailFake:
    def __init__(self, automation="granted", status=None, error=None, fda="granted"):
        self._a, self._s, self._e, self._fda = automation, status, error, fda

    def automation(self, ask=False):
        return self._a

    def full_disk_access(self):
        return self._fda

    def status(self):
        if self._e:
            raise self._e
        return self._s

    def open_mail(self):
        pass


GOOD_STATUS = {"accounts": [{"name": "College", "type": "ews", "emails": ["sam.test@example.edu"]}], "recent": 4,
               "spotlight": True}


@pytest.mark.parametrize("section, patch, answers, expected", [
    ("identity", None, ["Sam Test", "Sammy", "sir"], "done"),
    ("mac", ("mac", MacFake(True)), ["yes", "", "", ""], "done"),
    ("mac", ("mac", MacFake(False)), ["yes", "", "", ""], "partial"),
    ("mac", ("mac", MacFake(True)), ["later"], "skipped"),
    ("mail", ("mail", MailFake(status=GOOD_STATUS)), ["yes", "", "", ""], "done"),
    ("mail", ("mail", MailFake(status={**GOOD_STATUS, "recent": 0})), ["yes", "", "", ""], "partial"),
    ("mail", ("mail", MailFake(status=GOOD_STATUS, fda="no_access")), ["yes", "", "", ""], "partial"),
    ("mail", ("mail", MailFake()), ["later"], "skipped"),
    ("mail", ("mail", MailFake(automation="denied")), ["yes"], "failed"),
    ("mail", ("mail", MailFake(error=MailTimeout("slow"))), ["yes"], "failed"),
    ("style", None, ["no"], "skipped"),
])
def test_every_section_only_confirms_what_really_happened(tmp_path, monkeypatch, section, patch, answers, expected):
    import core.setup.mac
    import core.setup.mail

    if patch:
        mod = core.setup.mac if patch[0] == "mac" else core.setup.mail
        monkeypatch.setattr(mod, "MacChecks" if patch[0] == "mac" else "MailChecks", lambda f=patch[1]: f)
    io = FakeIO(answers)
    p = run_setup(Profile(full_name="Sam Test"), io, tmp_path / "profile.json", only=section)
    last = io.said[-1]
    if expected == "done":
        assert last == "Done, sir. Saved." and section in p.sections_done
    elif expected == "partial":
        assert last.startswith("Saved what worked, sir.") and f"robin setup {section}" in last
        assert not any("Done" in s for s in io.said)
    else:
        assert not any(w in s for s in io.said for w in FALSE_SUCCESS), io.said
        assert section not in p.sections_done
        if expected == "failed":
            assert last == "Nothing was saved for this section, sir."
            assert "setup mail  first" not in said(io)
    if section == "mail" and expected == "failed" and "slow" in str(patch[1]._e or ""):
        assert "still syncing" in said(io)


def test_full_setup_lists_what_is_unfinished_instead_of_all_done(tmp_path, monkeypatch):
    import core.setup.mail

    monkeypatch.setattr(core.setup.mail, "MailChecks", lambda: MailFake(automation="denied"))
    io = FakeIO(["Sam Test", "", "", "later", "yes", "no"])
    p = run_setup(None, io, tmp_path / "profile.json")
    assert io.said[-1].startswith("Setup is finished, sir, except: mac (not yet), mail (failed), style (not yet)")
    assert "Everything is in order" not in said(io)
    assert p.sections_done == ["identity"]


def test_setup_mail_gives_exact_full_disk_access_steps(tmp_path, monkeypatch):
    import core.setup.mail

    monkeypatch.setattr(core.setup.mail, "MailChecks", lambda: MailFake(status=GOOD_STATUS, fda="no_access"))
    io = FakeIO(["yes", "", "", ""])
    run_setup(Profile(full_name="Sam Test"), io, tmp_path / "p.json", only="mail")
    out = said(io)
    assert "❌ Full Disk Access is off" in out
    assert "System Settings → Privacy & Security → Full Disk Access → click +" in out and "Utilities → Terminal" in out
    assert "never to the app Claude Code runs in" in out
    assert io.said[-1].startswith("Saved what worked")


def test_doctor_flags_claude_code_in_an_app_with_full_disk_access(monkeypatch):
    from core import doctor
    from core.security import split

    class Granted(MailFake):
        def __init__(self):
            super().__init__(automation="not_running", fda="granted")

    monkeypatch.setattr(split, "app_of", lambda pid=None: "Terminal")
    monkeypatch.setattr(split, "claude_code_apps", lambda: {"Terminal"})
    for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT"):  # these tests may run inside Claude Code
        monkeypatch.delenv(k, raising=False)
    rows = {name: (mark, detail) for mark, name, detail in doctor.mail_rows(Granted())}
    assert rows["security split"][0] == doctor.BAD and "could read your mail" in rows["security split"][1]
    monkeypatch.setattr(split, "claude_code_apps", lambda: {"Visual Studio Code"})
    rows = {name: (mark, detail) for mark, name, detail in doctor.mail_rows(Granted())}
    assert rows["security split"][0] == doctor.OK
    assert rows["mail index (Full Disk Access)"][0] == doctor.OK
    monkeypatch.setenv("CLAUDECODE", "1")  # robin started from inside a Claude Code session in that app
    rows = {name: (mark, detail) for mark, name, detail in doctor.mail_rows(Granted())}
    assert rows["security split"][0] == doctor.BAD
