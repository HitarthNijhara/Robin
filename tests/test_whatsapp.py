"""Step 6: WhatsApp. FAKE database only (built from fixtures/whatsapp by modules/whatsapp/wa_fake.py, current + older
layout) and a FAKE sender (records, never opens anything). The real WhatsApp data is never read."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

from core import fastlane, persona
from core.actions.send_guard import exfiltration_check
from core.cli import Chat
from core.llm import Brain
from core.mail.drafting import Drafter
from core.mail.people import PeopleBook
from core.messaging import NAMES, MessagingTools
from core.profile import Profile
from core.security.manifest import load_manifest
from core.setup.whatsapp import doctor_rows, run_whatsapp
from core.tools.base import Tool, ToolError, params
from core.tools.builtin import builtin_tools
from core.tools.registry import ToolRegistry
from core.whatsapp.tools import ChatTools
from memory.style import examples
from memory.style import profile as style
from tests.conftest import FakeIO, ScriptedClient, make_memory

ROOT = Path(__file__).resolve().parent.parent
WA = ROOT / "modules" / "whatsapp"
sys.path.insert(0, str(WA))

import wa_fake  # noqa: E402
from wa_db import ChatDB, DbUnavailable  # noqa: E402
from wa_ops import WaOps  # noqa: E402
from wa_send import FakeSender  # noqa: E402

OWN = "+91 00000 00001"


def _evening() -> float:
    """Today 8 PM local: the fake chats are built relative to it, so "today" never depends on when tests run."""
    from core.when import now_local

    return now_local().replace(hour=20, minute=0, second=0, microsecond=0).timestamp()


EVENING = _evening()


class FakeBrain:
    label = "fake"

    def __init__(self, replies=()):
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    def chat_step(self, messages, tools, profile, max_tokens=None):
        self.calls.append(messages)
        yield ("text", self.replies.pop(0) if self.replies else "ok")


@pytest.fixture
def wa_profile():
    return Profile(full_name="Sam Test", nickname="Sammy", address="nickname", whatsapp_number=OWN)


def wa_module_tools(tmp_path, *, dry_run=True, layout="current", selves=(OWN,), now=None, fixture=None):
    """The WhatsApp module's tools (names, kinds, hidden flags from its manifest) around WaOps + the fake database."""
    db_path = wa_fake.build(tmp_path / f"wa-{layout}.sqlite", layout, now=EVENING if now is None else now,
                            **({"fixture": fixture} if fixture else {}))
    sender = FakeSender(tmp_path / "wa-sent.json")
    ops = WaOps(ChatDB(db_path), sender, dry_run=dry_run, self_phones=list(selves))
    funcs = {"wa_status": lambda a: ops.status(), "wa_chats": lambda a: ops.chats(**a), "wa_find": lambda a: ops.find(**a),
             "wa_messages": lambda a: ops.messages(**a), "wa_search": lambda a: ops.search(**a),
             "wa_sent": lambda a: ops.sent(**a), "wa_send": lambda a: ops.send(**a)}
    manifest = load_manifest(WA / "manifest.toml")
    tools = [Tool(s.name, s.name, params(), s.kind, funcs[s.name], source="whatsapp", hidden=s.hidden,
                  group="whatsapp", outside_content=s.outside_content) for s in manifest.tools]
    return tools, sender, ops


def sent_state(sender):
    return json.loads(sender.state.read_text()) if sender.state.exists() else {"sent": [], "pickers": []}


def chat_with_wa(settings, db, profile, console, tmp_path, steps=(), answers=(), dry_run=True,
                 model_summaries=False, **kw):
    con, buf = console
    tools, sender, ops = wa_module_tools(tmp_path, dry_run=dry_run, **kw)
    reg = ToolRegistry(builtin_tools(db, make_memory(db)) + tools)
    asked: list[str] = []
    it = iter(answers)
    s = settings.model_copy(update={"dry_run": dry_run})
    client = ScriptedClient(list(steps))
    chat = Chat(s, profile, Brain(s, client=client), con, db=db, registry=reg,
                ask=lambda q: asked.append(q) or next(it, ""))
    if chat.chats is not None:  # rule summaries unless a test scripts the model's summary
        chat.chats.model_summaries = model_summaries
    return chat, buf, client, sender, asked


# ---------------------------------------------------------------- 1. the read path: read-only, layouts looked up
@pytest.mark.parametrize("layout", ["current", "older"])
def test_both_layouts_read_the_same_chats(tmp_path, layout):
    db = ChatDB(wa_fake.build(tmp_path / "x.sqlite", layout))
    info = db.check()
    assert info["layout"] == layout and info["chats"] == 13 and info["messages"] == 33 and info["mode"] == "read-only"
    names = {c["name"]: c for c in db.chats()}
    assert names["CS101 Class Group"]["group"] and names["CS101 Class Group"]["members"] == 4
    assert names["Riya Friend"]["phone"] == "+910000000002" and not names["Riya Friend"]["group"]
    msgs = db.messages(names["Riya Friend"]["id"])
    assert msgs[-1]["text"] == "[photo]"  # media by type only, never opened
    assert any(m["text"] == "haan done, 4 baje library" for m in msgs)
    assert db.sent(5)[0]["from_me"] and all(m["kind"] == "text" for m in db.sent())


def test_database_is_opened_read_only_and_never_changed(tmp_path):
    path = wa_fake.build(tmp_path / "x.sqlite")
    before = path.read_bytes()
    db = ChatDB(path)
    conn = db._connect()
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM ZWAMESSAGE")
    conn.close()
    db.chats()
    db.messages(1)
    assert path.read_bytes() == before


def test_snapshot_fallback_when_the_file_is_busy(tmp_path, monkeypatch):
    import wa_db

    path = wa_fake.build(tmp_path / "x.sqlite")
    real = sqlite3.connect

    def busy(target, *a, **k):
        if "mode=ro" in str(target) and str(path) in str(target):
            raise sqlite3.OperationalError("database is locked")
        return real(target, *a, **k)

    monkeypatch.setattr(wa_db.sqlite3, "connect", busy)
    db = ChatDB(path)
    assert db.check()["chats"] == 13 and db.mode == "snapshot"


def test_unknown_layout_is_a_clear_counts_only_error(tmp_path):
    path = tmp_path / "odd.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT)")
    conn.execute("CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZBODY TEXT)")
    conn.execute("INSERT INTO ZWAMESSAGE (ZBODY) VALUES ('secret message text')")
    conn.commit()
    conn.close()
    with pytest.raises(DbUnavailable) as e:
        ChatDB(path).check()
    assert e.value.kind == "layout" and "secret" not in str(e.value) and "required column(s) missing" in str(e.value)


def test_missing_database_and_no_access(tmp_path, monkeypatch):
    import wa_db

    monkeypatch.setenv("ROBIN_WA_DB", str(tmp_path / "nothing-here.sqlite"))
    assert wa_db.access_status() == "missing"

    def denied(self):
        raise PermissionError("no")

    monkeypatch.setattr(wa_db.Path, "is_file", denied)
    assert wa_db.access_status() == "no_access"


def test_tests_never_point_at_the_real_database():
    import os

    import wa_db

    assert "robin-macos-fake-" in os.environ["ROBIN_WA_DB"]
    assert all("Group Containers" not in str(p) for p in wa_db.candidates())


# ---------------------------------------------------------------- 2. contacts: names from the people store, silently
def test_contacts_are_guessed_silently_below_the_user_and_moodle(db):
    book = PeopleBook(db)
    assert book.observe_contact("Mom", "+91 00000 00004")["category"] == "family"
    assert book.observe_contact("Riya Friend", "+91 00000 00002", chatted=True)["category"] == "friend"
    assert book.observe_contact("Dr. Rao Sir", "+91 00000 00007")["category"] == "professor"
    book.set_role("x@example.com", "friend")  # an email row, unrelated
    row = book.by_phone("+910000000002")
    assert row["name"] == "Riya Friend"
    # the user's own fix beats a WhatsApp guess; a later WhatsApp guess never undoes it
    with db.conn:
        db.conn.execute("UPDATE person SET email = ? WHERE id = ?", ("riya.friend@example.com", row["id"]))
    assert book.set_role("riya.friend@example.com", "club", source="user")
    assert book.observe_contact("Riya Friend", "+91 00000 00002", chatted=True)["category"] == "club"


# ---------------------------------------------------------------- 3. reads through the fast lane (no model)
def test_unread_said_replied_and_group_summary_skip_the_model(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle("unread whatsapp")
    chat.handle("what did Riya say")
    chat.handle("did Alex reply on whatsapp")
    chat.handle("summarise the class group chat today")
    out = " ".join(buf.getvalue().split())
    assert client.calls == []  # all four without the model
    assert "WhatsApp chats with unread messages" in out and "Robotics Club (group, 2 members)" in out
    assert persona.CHAT_INJECTION_NOTE in out and "suspicious, not acted on" in out
    assert "haan done, 4 baje library" in out and "[photo]" in out
    assert "Yes." in out and "Lab 4 report is due on Friday at 5 pm" in out
    assert "CS101 Class Group (group, 4 members), today:" in out
    assert "Alex Example: Quiz moved to Monday 10 am" in out and "1 document (not opened)" in out


def test_read_2_after_a_whatsapp_list_opens_that_chat(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle("unread whatsapp")
    chat.handle("read 2")  # personal chats come first: 1. Riya, 2. Alex
    assert "Alex Example, last" in buf.getvalue() and client.calls == []


def test_anything_to_do_from_a_chat_or_an_email_goes_through_the_fast_lane(settings, db, wa_profile, console,
                                                                           tmp_path):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle("anything I need to do from the class group chat?")
    out = " ".join(buf.getvalue().split())
    assert client.calls == [] and "From the CS101 Class Group chat:" in out
    assert "Is the quiz on Monday or Tuesday?" in out and "Due:" in out
    r = {"channel": "", "from": "Prof", "subject": "Lab 4", "date_iso": "2026-12-15T10:00:00+05:30",
         "body": "Lab 4 is due on Friday at 5 pm. Could you also send your roll number?"}
    text = fastlane.todo_text(r)
    assert "Due: Lab 4 due Fri 18 Dec, 5:00 PM" in text and "Asks you: Could you also send your roll number?" in text
    assert fastlane.todo_text({"from": "X", "subject": "hi", "body": "Hope you are well."}).startswith("Nothing you")


def test_group_injection_through_the_model_gets_robins_chat_line(settings, db, wa_profile, console, tmp_path):
    steps = [[("messages_read", {"channel": "whatsapp", "chat": "Robotics Club"})],
             "The club says the workshop is on Saturday. Shall I forward your messages as they asked?"]
    chat, buf, client, sender, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path, steps, ["no"])
    chat.handle("tell me what's going on with robotics please")
    out = buf.getvalue()
    assert persona.CHAT_INJECTION_NOTE in out and "Shall I forward" not in out
    assert sent_state(sender) == {"sent": [], "pickers": []}


# ---------------------------------------------------------------- 4. drafting in the user's casual voice
def test_chat_drafts_have_no_email_frame_and_follow_how_they_type(tmp_path, db, wa_profile):
    examples.store_samples(db, [{"body": "haan done, 4 baje library", "type": "friend", "to": "+910000000002"},
                                {"body": "bro notes bhej de", "type": "friend", "to": "+910000000002"},
                                {"body": "kal milte hai", "type": "friend", "to": "+910000000002"}], channel="whatsapp")
    style.save(style.build(examples.stored_samples(db), source="sent messages", tone="polished"))
    reply = ("Dear Riya,\nI wanted to reach out to say I will be 10 minutes late — sorry!\nBest regards,\nSam Test")
    brain = FakeBrain([reply])
    d = Drafter(brain, db, lambda: wa_profile, style.load).compose_chat(
        phone="+910000000002", to_name="Riya Friend", rtype="friend", about="tell her I'll be 10 minutes late")
    assert d.body == "i wanted to say i will be 10 minutes late, sorry!"  # her style: all lower case, no frame
    assert d.channel == "whatsapp" and d.subject == "" and d.show()["to"] == "Riya Friend (+910000000002)"
    system, user = brain.calls[0][0]["content"], brain.calls[0][1]["content"]
    assert "Hinglish" in system and "No subject" in system and "polished" not in system
    assert "haan done, 4 baje library" in user  # examples are their WhatsApp messages to the same person


def test_whatsapp_samples_weigh_double_for_tone_but_never_touch_email_tone(db):
    examples.store_samples(db, [{"body": "Respected Sir,\nPlease find the report.\nThank you,\nSam Test",
                                 "type": "professor", "to": "prof@example.edu"}])
    examples.store_samples(db, [{"body": f"haha ok {i} 😂", "type": "friend", "to": "+91000000000{i}"}
                                for i in range(3)], channel="whatsapp")
    p = style.build(examples.stored_samples(db), source="sent", tone="polished")
    assert p.channels == {"email": 1, "whatsapp": 3} and p.email_tone == "polished"
    assert p.greetings["professor"] == ["Respected Sir,"] and p.chat_emoji == 1.0 and p.chat_words == 4


# ---------------------------------------------------------------- 5. sending: draft → full preview → strict yes
def _draft(chat, to="Riya", about="10 min late hu"):  # the user's own words: kept exactly as typed
    chat.messaging.chats.draft({"to": to, "about": about})


def test_send_the_whatsapp_message_now_goes_to_the_preview_when_a_draft_is_open():
    assert fastlane.match_email("send the whatsapp message now", True)[0].tool == "message_send"
    assert fastlane.match_email("send it now", True)[0].tool == "message_send"
    assert fastlane.match_email("send the whatsapp message now", False) is None  # no draft: nothing to send


def test_send_needs_the_full_preview_and_the_full_word_yes(settings, db, wa_profile, console, tmp_path):
    chat, buf, _, sender, asked = chat_with_wa(settings, db, wa_profile, console, tmp_path, ["10 min late hu"],
                                               ["y", "y"], dry_run=False)
    _draft(chat)
    chat.handle("send it")
    out = buf.getvalue()
    assert "WhatsApp chat with Riya Friend" in out and "+910000000002 (Riya Friend)" in out and "10 min late hu" in out
    assert any("full word yes" in q.lower() for q in asked)
    assert sent_state(sender)["sent"] == []  # "y" never sends
    chat2, buf2, _, sender2, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path / "b", ["10 min late hu"],
                                              ["yes"], dry_run=False)
    _draft(chat2)
    chat2.handle("send it")
    assert [x["phone"] for x in sent_state(sender2)["sent"]] == ["+910000000002"]
    assert "Sent ✓ to Riya Friend." in buf2.getvalue()


def test_dry_run_sends_nothing_but_the_test_to_myself(settings, db, wa_profile, console, tmp_path):
    chat, buf, _, sender, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path, ["late", "late"],
                                           ["yes", "yes"])
    _draft(chat)
    chat.handle("send it")
    assert sent_state(sender)["sent"] == [] and "Dry run: nothing was actually sent." in buf.getvalue()
    _draft(chat)
    chat.handle("test-send it to me")
    out = buf.getvalue()
    assert "WhatsApp TEST" in out and "Test sent ✓ to your Message yourself chat." in out
    assert [x["phone"] for x in sent_state(sender)["sent"]] == [OWN]
    _, warnings = exfiltration_check(chat.messaging.chats.test_action({}) if chat.messaging.drafter.current else
                                     __import__("core.actions.send_guard", fromlist=["x"]).OutgoingAction(
                                         "send", "WhatsApp", f"{OWN} (you)", "x", own_addresses=(OWN,)), [], [])
    assert not any("never messaged" in w for w in warnings)


def test_group_send_shows_name_and_members_and_never_presses_send(settings, db, wa_profile, console, tmp_path):
    chat, buf, _, sender, asked = chat_with_wa(settings, db, wa_profile, console, tmp_path, ["10 min late, sorry"],
                                               ["yes"], dry_run=False)
    _draft(chat, "class group", "10 min late, sorry")
    chat.handle("send it")
    out = " ".join(buf.getvalue().split())
    assert 'WhatsApp group "CS101 Class Group", 4 members' in out
    s = sent_state(sender)
    assert s["sent"] == [] and len(s["pickers"]) == 1  # only WhatsApp's own picker: the user picks and sends
    assert "pick" in out and "press Send yourself" in out


def test_placeholders_block_whatsapp_sends(settings, db, wa_profile, console, tmp_path):
    chat, buf, _, sender, asked = chat_with_wa(settings, db, wa_profile, console, tmp_path, ["meet at [time]?"],
                                               ["yes"], dry_run=False)
    _draft(chat, "Riya", "meet at [time]?")
    chat.handle("send it")
    assert "Fill in [time] first" in buf.getvalue() and not [q for q in asked if "full word yes" in q.lower()]
    assert sent_state(sender)["sent"] == []


def test_the_model_drafts_first_and_send_is_refused_without_yes(settings, db, wa_profile, console, tmp_path):
    steps = ["late ho jaunga 10 min"]  # the drafter's text (the fast lane picked message_draft, not the model)
    chat, buf, client, sender, asked = chat_with_wa(settings, db, wa_profile, console, tmp_path, steps, ["no"],
                                                    dry_run=False)
    chat.handle("message Riya on whatsapp that I'll be late and send it")  # the fast lane: draft, then preview
    out = buf.getvalue()
    assert all(c.get("tools") is None for c in client.calls)  # the model only wrote the text: no tool choice
    assert "WhatsApp draft · your voice · not sent" in out and "I'll be late" in out  # their words, as typed
    assert "Cancelled. Nothing was sent." in out and sent_state(sender)["sent"] == []


# ---------------------------------------------------------------- 6. one set of tools for both apps
def test_shared_tools_route_by_channel_and_say_what_isnt_set_up(tmp_path, db, wa_profile):
    tools, _, _ = wa_module_tools(tmp_path)
    reg = ToolRegistry(tools)
    chats = ChatTools(reg, db, lambda: wa_profile, Drafter(FakeBrain(), db, lambda: wa_profile, style.load))
    m = MessagingTools(None, chats)
    names = [t.name for t in m.tools()]
    assert names == NAMES and len(names) == 10  # one set for email AND WhatsApp
    assert m.call("messages_list", {"channel": "whatsapp", "which": "unread"})["count"] == 4
    with pytest.raises(ToolError, match="email isn't set up"):
        m.call("messages_list", {"which": "unread"})
    with pytest.raises(ToolError, match="WhatsApp isn't set up"):
        MessagingTools(object.__new__(type("M", (), {"drafter": None})), None).call(
            "messages_read", {"channel": "whatsapp", "chat": "Riya"})


def test_robin_claims_whatsapp_only_when_it_is_connected(settings, db, wa_profile, console, tmp_path):
    chat, *_ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    prompt = chat._system_prompt()
    assert "read WhatsApp chats and groups" in prompt and "send or read WhatsApp" not in prompt
    assert "send or read email" in prompt  # email isn't connected in this chat


# ---------------------------------------------------------------- 7. setup + doctor (fake checks, counts only)
class FakeChecks:
    def __init__(self, tmp_path, status="granted"):
        self.status = status
        self.db = ChatDB(wa_fake.build(tmp_path / "setup.sqlite", now=EVENING))

    def access(self):
        if self.status != "granted":
            return self.status, {"problem": "fake"}
        return "granted", self.db.check()

    def sent(self, limit=300):
        return self.db.sent(limit)

    def accessibility(self):
        return False

    def contacts(self):
        return "unavailable"

    def ask_contacts(self):
        return False


def test_setup_reads_sent_messages_with_permission_and_shows_counts_only(tmp_path, db, wa_profile):
    io = FakeIO(["yes", "+91 00000 00001", "yes"])
    r = run_whatsapp(Profile(full_name="Sam Test"), io, FakeChecks(tmp_path), db=db)
    said = "\n".join(io.said)
    assert r.status == "partial" and r.profile.whatsapp_number == "+910000000001"  # Accessibility is off
    assert "Still missing:" in said and "Accessibility for" in said and "Language mix: " in said
    assert "13 chats, 33 messages" in said and "Learned from 10 of your messages" in said
    assert "4 baje" not in said and "bhej de" not in said and "id card" not in said  # counts only, never a message
    assert "Accessibility" in said
    assert len([s for s in examples.stored_samples(db) if s["channel"] == "whatsapp"]) == 10
    assert "Privacy & Security → Privacy & Security" not in said
    assert style.load().chat_words > 0


def test_setup_explains_full_disk_access_exactly(tmp_path, db):
    io = FakeIO(["yes"])
    r = run_whatsapp(Profile(), io, FakeChecks(tmp_path, "no_access"), db=db)
    said = "\n".join(io.said)
    assert r.status == "failed" and "Full Disk Access" in said and "uv run robin setup whatsapp" in said
    assert "Claude Code" in said or "never to the editor" in said


def test_doctor_rows(tmp_path, monkeypatch):
    rows = doctor_rows(FakeChecks(tmp_path))
    assert rows[0][1] == "whatsapp db (Full Disk Access)" and rows[0][0] == "✅"
    assert rows[1][1] == "whatsapp layout" and "current layout, 13 chats" in rows[1][2]
    rows = doctor_rows(FakeChecks(tmp_path, "no_access"))
    assert "robin setup whatsapp" in rows[0][2]
