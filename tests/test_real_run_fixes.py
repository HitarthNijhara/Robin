"""Fixes from the user's real run (Part 1). FAKE multi-day WhatsApp database (with a 1:1 chat keyed by an …@lid id, as
newer WhatsApp does), fake macOS Contacts, scripted model. Nothing real is read or sent."""

import pytest

from core.whatsapp import contacts as mac_contacts
from tests.test_convo import at_239, multi_chat, said  # noqa: F401
from tests.test_whatsapp import wa_profile  # noqa: F401

CONTACTS = [{"name": "Sunny (Senior) Example", "phones": ["+91 00000 00007"]}]


@pytest.fixture
def contacts(monkeypatch):
    monkeypatch.setattr(mac_contacts, "load_contacts", lambda refresh=False: CONTACTS)


def test_dm_summary_by_contact_name_never_crashes(settings, db, wa_profile, console, tmp_path, at_239, contacts):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path)
    chat.handle("summarise sunny (senior) example yesterday")
    out = said(buf)
    assert "'id'" not in out and "KeyError" not in out and "couldn't do that" not in out
    assert "Tue 15 Dec:" in out and "Kabir se le liye" in out or "Sunny" in out
    assert client.calls == []


# ---------------------------------------------------------------- raw exception text never reaches the user
def test_unexpected_exceptions_become_plain_sentences(db):
    from core.tools.base import Tool, params
    from core.tools.executor import ToolExecutor, user_safe
    from core.tools.registry import ToolRegistry

    def boom(a):
        return {}["id"]

    reg = ToolRegistry([Tool("messages_read", "x", params(), "read", boom)])
    o = ToolExecutor(reg, db, dry_run=True, confirm=lambda *a, **k: False).run("messages_read", {})
    assert o.status == "error" and "'id'" not in o.note and "KeyError" not in o.note and "bug on my side" in o.note
    assert "'id'" not in user_safe("I couldn't do that, sir: 'id'.")
    assert user_safe("I couldn't do that, sir: KeyError: 'id'").endswith("(it's in Robin's log)")
    assert user_safe("Riya said: 'ok'. See you at 5.") == "Riya said: 'ok'. See you at 5."  # real text untouched


class StallBrain:
    name = "ollama"
    label = "ollama:test"

    def __init__(self, replies):
        self.replies = list(replies)

    def chat_step(self, messages, tools, profile, max_tokens=None):
        step = self.replies.pop(0)
        if isinstance(step, list):
            yield ("tool_calls", step)
        else:
            yield ("text", step)


def _agent(db, brain):
    from core.agent import Agent
    from core.tools.base import Tool, ToolError, params
    from core.tools.executor import ToolExecutor
    from core.tools.registry import ToolRegistry

    def fail(a):
        raise ToolError("the WhatsApp database is locked")

    reg = ToolRegistry([Tool("messages_read", "read a chat", params(), "read", fail)])
    return Agent(brain, reg, ToolExecutor(reg, db, dry_run=True, confirm=lambda *a, **k: False))


def test_after_a_tool_fails_no_please_bear_with_me(db):
    from core.profile import Profile

    shown = []
    brain = StallBrain([[("messages_read", {})], "Please bear with me while I try again."])
    r = _agent(db, brain).run("S", [{"role": "user", "content": "read riya"}], Profile(), on_text=shown.append)
    assert "bear with me" not in "".join(shown) and "database is locked" in r.text


def test_the_same_tool_failing_twice_stops_plainly(db):
    from core.profile import Profile

    brain = StallBrain([[("messages_read", {})], [("messages_read", {})], "still trying"])
    r = _agent(db, brain).run("S", [{"role": "user", "content": "read riya"}], Profile())
    assert r.text.startswith("That didn't work") and "database is locked" in r.text and brain.replies == ["still trying"]


# ---------------------------------------------------------------- counts
def test_counts_include_my_messages_and_say_person_or_people():
    from core.whatsapp.summary import counts_line

    msgs = [{"from": "Sunny", "text": "a"}] * 10 + [{"from": "you", "text": "b"}] * 9
    assert counts_line(msgs) == "19 messages from 2 people (mostly Sunny, you)."
    assert counts_line([{"from": "Riya", "text": "x"}]) == "1 message from 1 person (Riya)."


# ---------------------------------------------------------------- old timeline items re-judged once
def test_old_items_are_rejudged_once_and_counted(db):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from core.awareness.indexer import REJUDGE, Indexer, Owner
    from core.awareness.store import Item, TimelineStore

    now = datetime(2026, 12, 16, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    at = (now - timedelta(days=3)).isoformat()
    store = TimelineStore(db)
    store.add([Item("whatsapp", "1:1", at, "promise", "You: I'll do better next sem fs", thread_id="1", confidence=0.65),
               Item("email", "inbox:9", at, "deadline", "Sam Test: [Robin test] Hello", thread_name="[Robin test] Hello",
                    due="2026-12-18", confidence=0.75),
               Item("whatsapp", "2:1", at, "promise", "You: " + "pasted text " * 40, thread_id="2", confidence=0.65),
               Item("whatsapp", "3:1", at, "promise", "You: i'll send the notes tonight", thread_id="3",
                    due=at[:10], confidence=0.65),
               Item("whatsapp", "4:1", at, "question", "Riya asked you: lunch tomorrow?", thread_id="4",
                    confidence=0.8)])

    def call(name, **a):
        if name == "wa_messages" and a["chat"] == "3":
            return {"messages": [{"id": 5, "from_me": True, "kind": "document", "text": "[document: notes.pdf]",
                                  "date": (now - timedelta(days=2)).isoformat()}]}
        return {"messages": []}

    idx = Indexer(store, call, lambda n: n == "wa_messages", ("Sam",), lambda: now, owner=Owner(("Sam",)))

    class Judge:
        def chat_step(self, messages, tools, profile, budget=None):
            yield ("text", "1. task 0.9")

    r = idx.rejudge(Judge(), None)
    assert r["checked"] == 5 and r["removed"] == 3 and r["done"] == 1 and r["judged"] == 1
    left = [i.summary for i in store.items()]
    assert left == ["Riya asked you: lunch tomorrow?"] and store.meta(REJUDGE)
    assert idx.sync().rejudged == {}  # one time only


# ---------------------------------------------------------------- "overall" reads the last 7 days
def test_overall_and_what_is_this_group_about_read_7_days(settings, db, wa_profile, console, tmp_path, at_239):
    from core import fastlane

    route, args = fastlane.match_email("summarise zibble zibble overall", False)
    assert args["when"] == "last 7 days" and args["overall"]
    route, args = fastlane.match_email("what is this group about, go through all the chats", False)
    assert route.name == "chat_about" and args["chat"] == "it" and args["when"] == "last 7 days"


# ---------------------------------------------------------------- Ollama disconnects: wait, check, retry once
class DroppingClient:
    def __init__(self, fail_times, up=True):
        self.fail_times, self.up, self.calls = fail_times, up, 0

    def chat(self, **kw):
        import httpx

        from tests.conftest import _part

        self.calls += 1
        if self.calls <= self.fail_times:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        yield _part("hello")

    def list(self):
        if not self.up:
            raise ConnectionError("down")


def test_a_disconnect_is_retried_once_after_checking_the_server(settings, monkeypatch):
    from core import llm
    from core.llm import Brain, BrainError
    from core.profile import Profile

    monkeypatch.setattr(llm, "RETRY_WAIT", 0)
    c = DroppingClient(1)
    assert "".join(v for k, v in Brain(settings, client=c).chat_step([], None, Profile()) if k == "text") == "hello"
    assert c.calls == 2
    down = DroppingClient(1, up=False)
    with pytest.raises(BrainError) as e:
        list(Brain(settings, client=down).chat_step([], None, Profile()))
    assert e.value.kind == "offline" and "still down" in str(e.value) and down.calls == 1
