"""Bugs from the user's real drafting retest + the email tone setting. FAKE mailbox + fixtures only.

1. one strict confirmation for every send / test-send / delete (a plain "y" never sends)
2. "why" quotes exactly what the user typed
3. no send or test-send with [placeholders] (a TEST may go "anyway")
4. "make it longer" never repeats a point the draft already makes
5. "did my prof reply?" = the user's professors (ask which when several), never Robin's "my"
6. email tone: polished (default) / my-typing
"""

import json
import re
from pathlib import Path

import pytest

from core import fastlane
from core.actions.confirm import NEAR_YES, strict_yes
from core.admin import cmd_wipe
from core.cli import Chat, cmd_style
from core.llm import Brain
from core.mail.drafting import Draft
from core.tools.builtin import builtin_tools
from core.tools.registry import ToolRegistry
from memory.style import aiisms, examples
from memory.style import profile as style
from tests.conftest import ScriptedClient, make_memory
from tests.test_mail import ME, build, mail_module_tools, me_profile  # noqa: F401 (fixture)
from tests.test_step5_fixes import _replies_tools

ROOT = Path(__file__).resolve().parent.parent
MIXED = json.loads((ROOT / "fixtures" / "style" / "sent_mixed.json").read_text())
DRAFT = "Subject: Lab 3\n\nRespected Sir,\n\nCould I get an extension on Lab 3?\n\nThank you,"
WITH_HOLES = "Subject: Lab 3\n\nRespected Sir,\n\nCould I submit Lab 3 by [new date]? The reason is [reason].\n\nThank you,"


def mail_chat(settings, db, me_profile, console, tmp_path, steps, answers, dry_run=True):
    con, buf = console
    tools, backend = mail_module_tools(tmp_path, dry_run=dry_run)
    reg = ToolRegistry(builtin_tools(db, make_memory(db)) + tools)
    asked: list[str] = []
    it = iter(answers)
    s = settings.model_copy(update={"dry_run": dry_run})
    chat = Chat(s, me_profile, Brain(s, client=ScriptedClient(steps)), con, db=db, registry=reg,
                ask=lambda q: asked.append(q) or next(it, ""))
    return chat, buf, backend, asked


# ---------------------------------------------------------------- 1. one strict confirmation everywhere
@pytest.mark.parametrize("answers", [["y"], ["y", "y"], ["Y", "ok"], ["ye", "yeah"], ["ok", "sure"], ["yes please", "y"],
                                     ["yep", ""], ["k", "no"]])
def test_strict_yes_never_accepts_anything_but_yes(answers):
    it = iter(answers)
    assert strict_yes(lambda q: next(it, "")).ok is False


def test_strict_yes_wording_and_one_reask():
    asked = []
    it = iter(["yeah", "yes"])
    a = strict_yes(lambda q: asked.append(q) or next(it), "send")
    assert a.ok and a.typed == ["yeah", "yes"]
    assert "type the full word yes" in asked[0].lower() and asked[1] == "Type the full word yes to send, or no to cancel: "
    it = iter(["maybe"])
    assert strict_yes(lambda q: next(it)).typed == ["maybe"]  # not near-yes: no re-ask


@pytest.mark.parametrize("strong", [False, True])
def test_the_gate_is_strict_with_or_without_warnings(settings, db, profile, console, strong):
    con, _ = console
    it = iter(["y", "y"])
    chat = Chat(settings, profile, Brain(settings, client=ScriptedClient([])), con, db=db,
                registry=ToolRegistry(builtin_tools(db)), ask=lambda q: next(it))
    assert chat.confirm("SEND via email TEST (only to your own address)\nto: me", strong=strong) is False


def test_no_send_path_accepts_y(settings, db, me_profile, console, tmp_path):
    """Every real send path, answered with "y" (and "y" again at the re-ask): nothing leaves."""
    # test-send (sandboxed: allowed in dry run, so a "y" used to REALLY send it)
    chat, _, backend, asked = mail_chat(settings, db, me_profile, console, tmp_path, [DRAFT], ["y"] * 8)
    chat.mail.email_draft({"to": "Prof Placeholder", "about": "extension on lab 3"})
    chat.handle("test-send it to me")
    assert backend.state["outbox"] == [] and any("full word yes" in q.lower() for q in asked)
    # a real send with dry run OFF
    chat, _, backend, _ = mail_chat(settings, db, me_profile, console, tmp_path, [DRAFT], ["y"] * 8, dry_run=False)
    chat.mail.email_draft({"to": "Prof Placeholder", "about": "extension on lab 3"})
    chat.handle("send it")
    assert backend.state["outbox"] == []
    # revise + send in one line
    chat, _, backend, _ = mail_chat(settings, db, me_profile, console, tmp_path, [DRAFT], ["y"] * 8)
    chat.mail.email_draft({"to": "Prof Placeholder", "about": "extension on lab 3"})
    chat.handle("change the subject to Lab 3 and send it to me")
    assert backend.state["outbox"] == []
    # a message through the model
    steps = [[("fake_send_message", {"to": "Rahul", "text": "hi"})], "Not sent."]
    chat, buf, _, _ = mail_chat(settings, db, me_profile, console, tmp_path, steps, ["y"] * 8)
    chat.handle("could you message Rahul that I said hi")
    assert "Cancelled. Nothing was sent." in buf.getvalue()


def test_deletes_use_the_same_strict_confirmation(settings, db, me_profile, console, tmp_path, isolated_home):
    chat, buf, _, _ = mail_chat(settings, db, me_profile, console, tmp_path, [], ["y", "y"])
    chat.memory.add("my bio exam is on Jan 10")
    chat.handle("forget everything")
    assert chat.memory.count() == 1 and "Cancelled" in buf.getvalue()
    con, _ = console
    it = iter(["y", "y"])
    assert cmd_wipe(con, ask=lambda q: next(it)) in (0, 1)
    assert isolated_home.exists()  # nothing deleted


def test_no_confirmation_outside_the_one_function():
    """Fails if any code path compares an answer to "y"/"yes" itself instead of using strict_yes."""
    not_answers = {"core/persona.py": 'state == "yes"'}  # the reply cleaner's filler state, not a user's answer
    bad = []
    for folder in ("core", "memory", "modules"):
        for f in (ROOT / folder).rglob("*.py"):
            if f.name.startswith("test_") or f.as_posix().endswith("core/actions/confirm.py"):
                continue
            for n, line in enumerate(f.read_text().splitlines(), 1):
                if re.search(r"""==\s*["'](?:y|yes)["']|["'](?:y|yes)["']\s*==""", line) and \
                        not_answers.get(f.relative_to(ROOT).as_posix(), "@") not in line:
                    bad.append(f"{f.relative_to(ROOT)}:{n}: {line.strip()}")
                if "ToolExecutor(" in line and "confirm=" in line and "self.confirm" not in line:
                    bad.append(f"{f.relative_to(ROOT)}:{n}: {line.strip()}")
    assert bad == []
    assert "y" in NEAR_YES and "yes" not in NEAR_YES


# ---------------------------------------------------------------- 2. "why" quotes exactly what was typed
def test_why_quotes_what_was_typed(settings, db, me_profile, console, tmp_path):
    chat, buf, backend, _ = mail_chat(settings, db, me_profile, console, tmp_path, [DRAFT], ["y", "yes"])
    chat.mail.email_draft({"to": "Prof Placeholder", "about": "extension on lab 3"})
    chat.handle("test-send it to me")
    assert len(backend.state["outbox"]) == 1  # the full word yes at the re-ask: the test went
    chat.handle("why")
    out = buf.getvalue()
    assert "You typed 'y' and then 'yes', so it went ahead" in out and "You typed yes" not in out
    chat2, buf2, _, _ = mail_chat(settings, db, me_profile, console, tmp_path, [], ["Yeah", "nope"])
    chat2.confirm("SEND via email", strong=False)
    chat2.handle("why not")
    assert "You typed 'Yeah' and then 'nope', so I cancelled it." in buf2.getvalue()


# ---------------------------------------------------------------- 3. placeholders block sends
def test_placeholders_block_send_and_test_send(settings, db, me_profile, console, tmp_path):
    chat, buf, backend, asked = mail_chat(settings, db, me_profile, console, tmp_path, [WITH_HOLES], ["yes"])
    chat.mail.email_draft({"to": "Prof Placeholder", "about": "extension on lab 3"})
    chat.handle("test-send it to me")
    assert "Fill in [new date], [reason] first." in buf.getvalue() and 'say "test-send anyway"' in buf.getvalue()
    chat.handle("send it")
    chat.handle("send it anyway")
    assert "Real sends never go out with placeholders" in buf.getvalue()
    previews = lambda: [q for q in asked if "full word yes" in q.lower()]  # noqa: E731
    assert previews() == [] and backend.state["outbox"] == []  # blocked before any preview
    chat.handle("test-send anyway")  # a TEST may go as it is, after the preview and the full yes
    assert len(previews()) == 1 and len(backend.state["outbox"]) == 1


# ---------------------------------------------------------------- 4. "longer" adds new points only
HAS_REASON = ("Subject: Lab 3\n\nRespected Sir,\n\nI was unwell this week, so could I get an extension on Lab 3?\n\n"
              "Thank you,")
REPEATS = ("Subject: Lab 3\n\nRespected Sir,\n\nI was unwell this week, so could I get an extension on Lab 3? The reason "
           "is [reason]. Could I submit it by [new date]? I have already finished most of it.\n\nThank you,")
ONLY_REPEATS = ("Subject: Lab 3\n\nRespected Sir,\n\nI was unwell this week, so could I get an extension on Lab 3? The "
                "reason is [reason]. I was sick, so I couldn't finish it.\n\nThank you,")


def test_longer_drops_a_repeated_point(tmp_path, db, me_profile):
    mt, _, _, brain = build(tmp_path, db, me_profile, [HAS_REASON, REPEATS])
    mt.email_draft({"to": "Prof Placeholder", "about": "extension on lab 3, I was unwell"})
    body = mt.email_revise({"change": "make it longer"})["draft"]["body"]
    assert "The reason is [reason]" not in body  # the draft already gives a reason
    assert "[new date]" in body and "already finished most of it" in body  # new points are kept
    assert "It ALREADY has a reason: don't say those again." in brain.calls[1][1]["content"]
    assert "a brief reason" not in brain.calls[1][1]["content"]


def test_longer_retries_when_it_only_repeats(tmp_path, db, me_profile):
    mt, _, _, brain = build(tmp_path, db, me_profile, [HAS_REASON, ONLY_REPEATS, REPEATS])
    mt.email_draft({"to": "Prof Placeholder", "about": "extension on lab 3, I was unwell"})
    body = mt.email_revise({"change": "add more detail"})["draft"]["body"]
    assert "repeated what the email already says" in brain.calls[2][1]["content"]
    assert "I was sick" not in body and "The reason is" not in body and "[new date]" in body


# ---------------------------------------------------------------- 5. "did my prof reply?"
SENT = [{"to": ["prof.placeholder@example.edu"], "subject": "Lab 3", "date": "2026-12-10T09:00:00"},
        {"to": ["bio.prof@example.edu"], "subject": "Bio lab", "date": "2026-12-11T09:00:00"}]
INBOX = [{"from_email": "prof.placeholder@example.edu", "subject": "Re: Lab 3", "date": "2026-12-12T09:00:00", "id": 1}]


def _with_professor_samples(db):
    examples.store_samples(db, [{"to": "prof.placeholder@example.edu", "type": "professor", "body": "Respected Sir,\nok"},
                                {"to": "bio.prof@example.edu", "type": "professor", "body": "Respected Ma'am,\nok"},
                                {"to": "riya.friend@example.com", "type": "friend", "body": "ok"}])


@pytest.mark.parametrize("who", ["my prof", "my professor", "sir", "ma'am", "the prof"])
def test_my_prof_asks_which_when_several(db, me_profile, who):
    _with_professor_samples(db)
    mt = _replies_tools(db, me_profile, SENT, INBOX)
    r = mt.email_replies({"direction": "did_they_reply", "person": who})
    assert r["ask"].startswith("Which professor? 1. ") and "2. " in r["ask"]
    assert fastlane.did_they_reply_text(r) == r["ask"]


def test_my_prof_uses_the_professor_of_the_latest_draft(db, me_profile):
    _with_professor_samples(db)
    mt = _replies_tools(db, me_profile, SENT, INBOX)
    mt._last_draft = Draft("new", ["prof.placeholder@example.edu"], "Prof Placeholder", "Lab 3", "x", rtype="professor")
    r = mt.email_replies({"direction": "did_they_reply", "person": "my prof"})
    assert [x["address"] for x in r["replied"]] == ["prof.placeholder@example.edu"]
    assert fastlane.did_they_reply_text(r).startswith("Yes.")


def test_my_prof_never_echoes_my(db, me_profile):
    mt = _replies_tools(db, me_profile, [], [])
    r = mt.email_replies({"direction": "did_they_reply", "person": "my prof"})
    text = fastlane.did_they_reply_text(r)
    assert "You haven't emailed a professor" in text and not re.search(r"\bmy\b", text, re.I)
    _with_professor_samples(db)
    r = _replies_tools(db, me_profile, [], []).email_replies({"direction": "did_they_reply",
                                                              "person": "prof.placeholder@example.edu"})
    assert not re.search(r"\bmy\b", fastlane.did_they_reply_text(r), re.I)
    from core.mail.tools import yours

    assert yours("my prof") == "your prof"


# ---------------------------------------------------------------- 6. email tone
def _build(tone, extra=()):
    return style.build(MIXED["typed"] + MIXED["ai"] + list(extra), source="sent emails", names=("Sam Test",),
                       tone=tone)


def test_polished_is_the_default_and_counts_ai_emails_fully():
    assert style.StyleProfile().email_tone == "polished"
    pol, typ = _build("polished", MIXED["ai"][:2]), _build("my-typing", MIXED["ai"][:2])
    assert pol.length_words["professor"] > typ.length_words["professor"]  # the long polished emails count fully
    text = style.describe(pol)
    assert "in polished tone they count fully" in text and "Email tone: polished" in text
    assert "WhatsApp always uses your casual voice" in text
    assert "count a quarter as much" in style.describe(typ)


def test_polished_drafts_keep_polish_but_drop_the_worst_cliches(tmp_path, db, me_profile):
    prof = style.set_preference(_build("polished"), "greeting", "professor", "Respected Sir,")
    prof = style.set_preference(prof, "signoff", "professor", "Regards,")
    style.save(prof)
    draft = ("Subject: Extension\n\nDear Professor,\n\nI hope this email finds you well. I am writing to request an "
             "extension for Lab 3. Additionally, I have attached my medical certificate.\nThank you for your time and "
             "consideration.\n\nBest regards,")
    mt, _, _, brain = build(tmp_path, db, me_profile, [draft])
    body = mt.email_draft({"to": "Prof Placeholder", "about": "extension for lab 3"})["draft"]["body"]
    assert "Additionally, I have attached my medical certificate." in body  # polished words are fine
    assert aiisms.found(body) == ["Additionally"]  # the worst clichés are gone
    assert body.startswith("Respected Sir,") and "\nRegards,\nSam Test" in body  # their choices are kept
    system = brain.calls[0][0]["content"]
    never = system.split("NEVER USE:")[1].split("\n")[0]
    assert '"I am writing to"' in never and '"Additionally"' not in never
    assert "polished and professional" in system


def test_my_typing_keeps_the_old_behaviour(tmp_path, db, me_profile):
    style.save(_build("my-typing"))
    draft = "Subject: Lab\n\nRespected Sir,\n\nAdditionally, the lab is done.\n\nThank you,"
    mt, _, _, brain = build(tmp_path, db, me_profile, [draft])
    body = mt.email_draft({"to": "Prof Placeholder", "about": "lab done"})["draft"]["body"]
    assert "Additionally" not in body and "polished and professional" not in brain.calls[0][0]["content"]


def test_examples_in_polished_tone_dont_penalise_ai_emails(db):
    examples.store_samples(db, MIXED["typed"] + MIXED["ai"])
    pol = examples.retrieve(db, rtype="professor", purpose="extension, unwell, medical certificate", k=1,
                            tone="polished")
    typ = examples.retrieve(db, rtype="professor", purpose="extension, unwell, medical certificate", k=1)
    assert pol[0]["kind"] == "ai" and typ[0]["kind"] == "typed"


def test_robin_style_tone_setting_reweights(db, console):
    con, buf = console
    examples.store_samples(db, MIXED["typed"] + MIXED["ai"])
    style.save(_build("polished"))
    answers = iter(["tone", "my-typing", "tone bogus", ""])
    assert cmd_style(con, ask=lambda q: next(answers)) == 0
    prof = style.load()
    assert prof.email_tone == "my-typing" and prof.length_words["professor"] == _build("my-typing").length_words[
        "professor"]
    out = buf.getvalue()
    assert "Saved: email tone my-typing. Your profile was re-weighted" in out and "Nothing changed." in out
