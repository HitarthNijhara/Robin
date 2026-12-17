"""Fixes from the first real background send. FAKE database, FAKE contacts, FAKE sender: nothing real is read or sent.

2. honest results ("Sent ✓" / "Not sent: …" / "I'm not sure…", never "try again" when it might have gone out)
3. "ToolError" / "Error executing tool" can never reach the user
4. names resolve: your fixes → macOS Contacts → WhatsApp chats → people store; 2-3 matches → which?
5. "message <multi-word name> that <text>": the whole name and the connector are removed from the text
7. stray keys after a send are thrown away (no "you › you ›")
"""

import pytest

from core import fastlane
from core.actions.send_guard import GuardResult
from core.tools.executor import plain_error, user_safe
from core.whatsapp import contacts as mac_contacts
from core.whatsapp.match import score
from core.whatsapp.tools import send_note
from tests.test_whatsapp import chat_with_wa, sent_state, wa_profile  # noqa: F401

CONTACTS = [{"name": "Agra Ka Petha", "phones": ["+91 00000 00002"]},  # Riya's number, saved under a nickname
            {"name": "That Guy", "phones": ["+91 00000 00007"]},
            {"name": "Mumma", "phones": ["+91 00000 00004"]},
            {"name": "Rohan Sharma", "phones": ["+91 00000 00008"]},
            {"name": "Rohan Verma", "phones": ["+91 00000 00009"]}]


@pytest.fixture
def contacts(monkeypatch):
    monkeypatch.setattr(mac_contacts, "load_contacts", lambda refresh=False: CONTACTS)
    return CONTACTS


# ---------------------------------------------------------------- 4 + 5: resolution and the message text
@pytest.mark.parametrize("line,to,body", [
    ("message agra ka petha that i am testing jarvis ignore this message", "Agra Ka Petha",
     "i am testing jarvis ignore this message"),
    ("message Agra Ka Petha on whatsapp saying i am testing", "Agra Ka Petha", "i am testing"),
    ("text that guy that the match is at 6", "That Guy", "the match is at 6"),
    ("message mumma ki khana kha liya", "Mumma", "khana kha liya"),
    ("tell riya: reached the library", "Riya Friend", "reached the library"),
])
def test_names_and_text_split_cleanly(settings, db, wa_profile, console, tmp_path, contacts, line, to, body):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle(line)
    d = chat.messaging.drafter.current
    assert d is not None and d.to_name == to and d.body == body, (d and d.to_name, d and d.body)
    assert "(no number yet)" not in buf.getvalue() and client.calls == []


def test_a_contact_finds_their_existing_chat_by_number(settings, db, wa_profile, console, tmp_path, contacts):
    chat, *_ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    c = chat.messaging.chats._chat("agra ka petha")
    assert c["phone"] == "+910000000002" and c.get("sent_by_me")  # Riya's chat: a known recipient


def test_two_contacts_match_ask_which(settings, db, wa_profile, console, tmp_path, contacts):
    chat, buf, *_ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    r = chat.messaging.chats.draft({"to": "rohan", "about": "hi"})
    assert r["ask"].startswith("Which chat do you mean? 1. Rohan Sharma") and "2. Rohan Verma" in r["ask"]


def test_your_own_fix_wins_over_contacts(settings, db, wa_profile, console, tmp_path, contacts):
    chat, *_ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    with db.conn:
        db.conn.execute("INSERT INTO person (name, role, phone, data, source) VALUES (?, ?, ?, ?, ?)",
                        ("Agra Ka Petha", "friend", "+91 00000 00005", '{"role_source": "user"}', "user"))
    assert chat.messaging.chats._chat("agra ka petha")["phone"] == "+910000000005"


def test_unknown_name_goes_to_the_model(settings, db, wa_profile, console, tmp_path, contacts):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path, ["Who is that?"])
    chat.handle("message zxqv plorp that hi")
    assert len(client.calls) >= 1


def test_score_is_fuzzy_and_case_insensitive():
    assert score("AGRA ka petha", "Agra Ka Petha") == 1.0 and score("agraa ka petha", "Agra Ka Petha") > .8


# ---------------------------------------------------------------- 2: honest results
def test_honest_send_sentences():
    assert send_note({"status": "sent", "verified": True}, "Riya") == "Sent ✓ to Riya."
    assert send_note({"status": "not_sent", "reason": "no_button"}, "Riya").startswith(
        "Not sent: I've left it typed in WhatsApp, press Send there.")
    wrong = send_note({"status": "not_sent", "reason": "wrong_chat", "note": "The chat that opened in WhatsApp wasn't "
                       "Riya, so I didn't press Send and cleared the text I typed there."}, "Riya")
    assert wrong.startswith("Not sent: the chat that opened") and "cleared" in wrong
    unsure = send_note({"status": "unsure"}, "Riya")
    assert unsure == "I'm not sure it was sent: check the chat before retrying."
    assert GuardResult("sent", result={"user_note": unsure}).note == unsure  # never a plain "Done."


def test_a_crash_mid_send_is_reported_from_the_database(tmp_path):
    import wa_fake
    from wa_db import ChatDB
    from wa_ops import WaOps

    class Crashes:
        def send_to_chat(self, *a, **k):
            raise RuntimeError("AX went away")

    ops = WaOps(ChatDB(wa_fake.build(tmp_path / "x.sqlite")), Crashes(), dry_run=False)
    assert ops.send("hi", phone="+91 00000 00002") == {"status": "unsure", "to": "+91 00000 00002"}
    assert not ops.sent_recently("+91 00000 00002", "a text never sent")
    assert ops.sent_recently("+91 00000 00002", "kal library chalein? 4 baje?", seconds=10 ** 6)  # one of YOURS


# ---------------------------------------------------------------- 3: no raw tool errors, ever
def test_raw_tool_errors_never_reach_the_user(settings, db, wa_profile, console, tmp_path):
    for raw in ("ToolError: Error executing tool wa_send", "Error executing tool wa_send",
                "ToolError: WaError: dry run is on", "McpError: boom"):
        assert "ToolError" not in plain_error(raw) and "Error executing tool" not in plain_error(raw)
        assert "ToolError" not in user_safe(raw) and "Error executing tool" not in user_safe(raw)
    assert GuardResult("error", error=plain_error("ToolError: Error executing tool wa_send")).note == \
        "That failed: the app didn't finish it. Nothing was sent."
    chat, buf, *_ = chat_with_wa(settings, db, wa_profile, console, tmp_path)

    def broken(a):
        from core.tools.base import ToolError

        raise ToolError("Error executing tool wa_find")

    chat.registry.get("wa_find").func = broken
    chat.handle("summarise zibble zibble group")
    chat.say("ToolError: Error executing tool wa_send")
    out = buf.getvalue()
    assert "ToolError" not in out and "Error executing tool" not in out


# ---------------------------------------------------------------- 7: no "you › you ›"
def test_stray_keys_after_a_whatsapp_send_are_discarded(settings, db, wa_profile, console, tmp_path, monkeypatch):
    import core.cli

    chat, *_ = chat_with_wa(settings, db, wa_profile, console, tmp_path, answers=["yes"], dry_run=False)
    chat.messaging.chats.draft({"to": "Riya", "about": "hi"})
    chat.handle("send it")
    assert chat.flush_typeahead is True
    flushed = []
    monkeypatch.setattr(core.cli, "discard_typeahead", lambda: flushed.append(1))
    inputs = iter(["/exit"])
    con, _ = console
    monkeypatch.setattr(con, "input", lambda prompt="": next(inputs))
    # one turn of the main loop's prompt logic
    if chat.flush_typeahead:
        chat.flush_typeahead = False
        core.cli.discard_typeahead()
    assert flushed == [1]


def test_setup_asks_for_contacts_once(tmp_path, db):
    from core.profile import Profile
    from core.setup.whatsapp import run_whatsapp
    from tests.conftest import FakeIO
    from tests.test_whatsapp import FakeChecks

    class Ask(FakeChecks):
        asked = 0

        def contacts(self):
            return "not_determined"

        def ask_contacts(self):
            Ask.asked += 1
            return True

    io = FakeIO(["yes", "+91 00000 00001", "yes", "yes"])
    run_whatsapp(Profile(full_name="Sam Test"), io, Ask(tmp_path), db=db)
    assert Ask.asked == 1 and any("Mac's Contacts" in q for q in io.asked)
    assert "✅ Contacts" in "\n".join(io.said)
