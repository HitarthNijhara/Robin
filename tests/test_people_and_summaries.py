"""Fixes 7-9 from the user's real Robin tests. FAKE mailbox + fixtures only.

7. people roles are guessed silently (confidence + source in /people), asked only in the moment when it changes a
   draft's tone; Moodle (Step 7) overwrites guesses as the highest-trust source
8. "last N mails" = exactly N, each with sender, point and deadline/date/action
9. "summarise/open/read my X email" goes through the email fast lane (search, then read): never the model
"""

import re

import pytest

from core import fastlane, persona
from core.cli import Chat
from core.llm import Brain
from core.mail import summary
from core.mail.people import UNCERTAIN, PeopleBook, categorise, moodle_role
from core.tools.builtin import builtin_tools
from core.tools.registry import ToolRegistry
from tests.conftest import ScriptedClient, make_memory
from tests.test_mail import build, mail_module_tools, me_profile  # noqa: F401 (fixture)

COLLEGE = ("example.edu",)


def chat_with_mail(settings, db, me_profile, console, tmp_path, steps=(), ask=None):
    con, buf = console
    tools, backend = mail_module_tools(tmp_path)
    reg = ToolRegistry(builtin_tools(db, make_memory(db)) + tools)
    client = ScriptedClient(list(steps))
    chat = Chat(settings, me_profile, Brain(settings, client=client), con, db=db, registry=reg,
                ask=ask or (lambda q: pytest.fail(f"Robin asked: {q}")))
    return chat, buf, client, backend


# ---------------------------------------------------------------- 7. roles: silent, scored, trusted sources
def test_no_people_prompt_and_people_shows_how_sure(settings, db, me_profile, console, tmp_path):
    chat, buf, client, _ = chat_with_mail(settings, db, me_profile, console, tmp_path)
    chat.handle("any new emails?")  # would fail if Robin asked "New people in your mail… Right?"
    chat.handle("/people")
    out = buf.getvalue()
    assert "New people" not in out and "how sure" in out and re.search(r"guess \d+%", out)
    assert "contact" in out  # unknown senders are shown as contacts
    n = next(i for i, p in enumerate(chat.mail.people.everyone(), 1) if p["email"] == "alex.ta@example.edu")
    chat.handle(f"/people {n} professor")  # the user's fix
    assert chat.mail.people.by_email("alex.ta@example.edu")["role"] == "professor"
    chat.handle("any new emails?")  # a later mail guess never undoes it
    assert chat.mail.people.by_email("alex.ta@example.edu")["role"] == "professor"


def test_roles_are_inferred_from_domain_content_and_office_names():
    course = "Lab 2 for CS102 is due Friday. Submit it on Moodle."
    assert categorise("Neha Rao", "neha.rao@example.edu", college_domains=COLLEGE, text=course) == \
        ("professor", "college address + course mail")
    assert categorise("Ravi", "ravi.ta@example.edu", college_domains=COLLEGE, text=course)[0] == "TA"
    assert categorise("Exam Cell", "exams@example.edu", college_domains=COLLEGE, text=course)[0] == "admin"
    assert categorise("Neha Rao", "neha.rao@example.edu", college_domains=COLLEGE, text="Party on Friday!")[0] == \
        "other"  # college address but nothing academic: a contact
    assert categorise("Someone", "someone@example.com", college_domains=COLLEGE, text=course)[0] == "other"


def test_confidence_and_trust_order(db):
    book = PeopleBook(db, COLLEGE)
    strong = book.observe("Prof. Rao", "rao@example.edu", sig="Assistant Professor, CSE", subject="CS101")
    assert strong["category"] == "professor" and strong["confidence"] == 0.9
    weak = book.observe("Prof. Rao", "rao@example.edu", subject="hello", body="see you")  # weaker evidence later
    assert weak["category"] == "professor" and weak["confidence"] == 0.9  # the stronger guess is kept
    unknown = book.observe("Kim", "kim@example.com", subject="hi", body="hello")
    assert unknown["confidence"] < UNCERTAIN and book.uncertain("kim@example.com")
    assert book.set_role("kim@example.com", "friend", source="user") and not book.uncertain("kim@example.com")
    assert book.set_role("kim@example.com", "TA", source="moodle")  # Moodle beats the user
    assert not book.set_role("kim@example.com", "friend", source="user")  # …and the user can't undo Moodle
    book.observe("Kim", "kim@example.com", subject="party", body="yo")  # nor can a mail guess
    row = next(p for p in book.everyone() if p["email"] == "kim@example.com")
    assert (row["category"], row["source"], row["confidence"]) == ("TA", "moodle", 1.0)


def test_moodle_sync_ready_for_step_7(db):
    book = PeopleBook(db, COLLEGE)
    book.observe("Dr. Bio Placeholder", "bio.prof@example.edu", subject="Bio lab", body="CS101 lab moved")
    n = book.moodle_sync([{"name": "Dr. Bio Placeholder", "email": "bio.prof@example.edu", "role": "Non-editing teacher"},
                          {"name": "Prof Rao", "email": "rao@example.edu", "role": "Teacher"},
                          {"name": "Sam Test", "email": "sam.test@example.edu", "role": "Student"}])
    assert n == 2
    assert book.by_email("bio.prof@example.edu")["role"] == "TA"
    assert book.by_email("rao@example.edu")["role"] == "professor"
    assert book.by_email("sam.test@example.edu") is None  # students are skipped
    assert moodle_role("editingteacher") == "professor" and moodle_role("Non-editing teacher") == "TA"


def test_role_asked_only_in_the_moment_when_it_changes_the_tone(tmp_path, db, me_profile):
    asked = []
    lunch = "Subject: Lunch\n\nHi,\n\nWant to get lunch on Friday?\n\nThanks,"
    mt, *_ = build(tmp_path, db, me_profile, [lunch, lunch, lunch])
    mt.ask = lambda q: asked.append(q) or "friend"
    d = mt.email_draft({"to": "kim.new@example.com", "about": "ask if they want lunch on Friday"})
    assert len(asked) == 1 and "Who is" in asked[0] and "It sets the tone" in asked[0]
    assert mt.drafter.current.rtype == "friend" and mt.people.by_email("kim.new@example.com")["role"] == "friend"
    mt.email_draft({"to": "kim.new@example.com", "about": "lunch again?"})  # now known: no second question
    mt.email_draft({"to": "other.new@example.com", "about": "can I get an extension on the lab report?"})
    assert len(asked) == 1  # academic content already decides the tone (professor style): no question
    assert d["draft"]["to"] == "kim.new@example.com"


# ---------------------------------------------------------------- 8. last N mails, one useful line each
def test_last_n_emails_is_exactly_n_with_point_and_deadline(settings, db, me_profile, console, tmp_path):
    chat, buf, client, _ = chat_with_mail(settings, db, me_profile, console, tmp_path)
    chat.handle("my last 5 emails")
    out = buf.getvalue()
    assert client.calls == []  # the fast lane: no model, nothing to add
    lines = [ln for ln in out.splitlines() if re.match(r"robin › |\d+\. ", ln)]
    assert lines[0].endswith("Your last 5 emails:") and [ln[:2] for ln in lines[1:]] == ["1.", "2.", "3.", "4.", "5."]
    assert "Also" not in out and "more)" not in out
    flat = " ".join(out.split())  # the test console wraps long lines
    cs101 = flat[flat.index("Prof. Placeholder (professor)"):][:220]
    assert "Assignment 3 for C Programming (CS101) is due on Friday at 5 pm." in cs101
    assert re.search(r"Assignment 3 due \w{3} \d{1,2} \w{3}, 5:00 PM", cs101)  # the deadline, as a date
    mt = chat.mail
    r = mt.email_list({"which": "recent", "limit": 2})
    assert r["count"] == 2 and len(r["emails"]) == 2 and "more" not in r and "exactly these 2" in r["note"]
    assert fastlane.match_email("summarise my last five mails", False)[1] == {"which": "recent", "limit": 5}


def test_summary_helpers():
    assert summary.point("Dear students,\n\nI hope you are well. Lab-1 (Biomolecules) is due on Friday, 18 Dec at "
                         "11:59 pm. Please submit on Moodle.\n\nRegards,\nDr. X") == \
        "Lab-1 (Biomolecules) is due on Friday, 18 Dec at 11:59 pm."
    assert summary.due("Lab-1 (Biomolecules) is due on Friday, 18 Dec at 11:59 pm.", "Lab 1",
                       "2026-12-15T10:00:00+05:30") == "Lab-1 (Biomolecules) due Fri 18 Dec, 11:59 PM"
    assert summary.due("", "x") == "" and summary.due("Please submit before the deadline.", "Lab 3") == ""
    assert summary.action("Hi Sam,\nThe marks are up. Could you confirm your roll number?\nThanks") == \
        "Could you confirm your roll number?"
    long = " ".join(["word"] * 60) + "."
    assert summary.point(long).endswith("…") and len(summary.point(long).split()) == summary.MAX_WORDS


# ---------------------------------------------------------------- 9. summarise/open/read my X email: fast lane
@pytest.mark.parametrize("text,ref", [("summarise my weekly digest email", "weekly digest"),
                                      ("open the placement cell email", "placement cell"),
                                      ("read the latest email from the IT helpdesk", "the IT helpdesk"),
                                      ("what does the fee refund email say?", "fee refund"),
                                      ("what's in the exam cell email", "exam cell"),
                                      ("summarise the email from Prof Placeholder", "Prof Placeholder"),
                                      ("read my email", "latest"), ("read it", "it")])
def test_summarise_open_read_routes(text, ref):
    route, args = fastlane.match_email(text, False)
    assert route.tool == "messages_read" and args == {"email": ref}


def test_summarise_my_digest_email_never_needs_the_model(settings, db, me_profile, console, tmp_path):
    chat, buf, client, backend = chat_with_mail(settings, db, me_profile, console, tmp_path)
    chat.handle("summarise my weekly digest email")
    out = buf.getvalue()
    assert client.calls == []  # search, then read: no tool choice left to the model
    assert "Weekly Digest" in out and persona.INJECTION_NOTE in out and 'Say "read it"' in out
    assert backend.state["outbox"] == []
    chat.handle("open the bio lab email")
    assert "Bio lab moved" in buf.getvalue() and client.calls == []
    chat.handle("read it")  # the email just shown
    assert buf.getvalue().count("Bio lab moved") >= 2
