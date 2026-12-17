"""Step 3 memory: storage, migration, retrieval, corrections, duplicates, secrets, auto-capture, forgetting.

All with fake data, a temp data folder and the no-model keyword embedder (no Ollama needed).
"""

import sqlite3
from datetime import date

import pytest
import sqlite_vec

from core.actions.send_guard import OutgoingAction, guard_and_send
from core.cli import Chat
from core.db import DB, db_path
from core.llm import Brain
from memory import dates
from memory.capture import extract, parse_correction
from memory.embed import KeywordEmbedder
from memory.safety import refuse_reason
from memory.store import MemoryStore, classify
from tests.conftest import ScriptedClient, make_memory

TODAY = date(2026, 12, 15)


def _chat(settings, db, profile, console, steps=(), answers=()):
    con, buf = console
    it = iter(answers)
    client = ScriptedClient(list(steps))
    chat = Chat(settings, profile, Brain(settings, client=client), con, db=db, ask=lambda q: next(it))
    return chat, buf, client


# ---------------------------------------------------------------- storage + migration


def test_migration_keeps_old_notes(isolated_home):
    """A Step 2 database (schema v2, plain notes) upgrades to v3 without losing a single note."""
    path = db_path()
    conn = sqlite3.connect(path)
    from core.db import _v1_initial, _v2_brain_column

    _v1_initial(conn)
    _v2_brain_column(conn)
    conn.execute("PRAGMA user_version = 2")
    notes = ["my bio exam is jan 10", "I like black coffee", "gym on mondays"]
    conn.executemany("INSERT INTO memory_fact (text, source) VALUES (?, 'user')", [(n,) for n in notes])
    conn.commit()
    conn.close()

    db = DB()
    assert db.version >= 3
    store = make_memory(db)
    assert [m.text for m in store.all()] == notes  # nothing lost
    assert all(m.kind == "fact" and m.source == "user" for m in store.all())
    # old notes get embeddings on first use, so they're searchable
    assert store.search("when is my bio exam?")[0][0].text == "my bio exam is jan 10"
    n_vec = db.conn.execute("SELECT COUNT(*) FROM memory_vec").fetchone()[0]
    assert n_vec == 3
    db.close()


def test_memory_lives_only_in_the_temp_data_folder(db, isolated_home):
    assert str(db.path).startswith(str(isolated_home))
    store = make_memory(db)
    store.add("my sister's birthday is on 3 March")
    assert db.path.exists() and (db.path.stat().st_mode & 0o077) == 0  # 600


def test_each_memory_has_kind_date_source_and_times(db):
    store = make_memory(db)
    r = store.add("my bio end-sem is on Jan 10", today=TODAY)
    m = r.memory
    assert r.status == "saved" and m.kind == "date" and m.event_date == date(2027, 1, 10) and m.source == "user"
    assert m.created_at and m.updated_at
    store.add("I prefer studying at night", source="captured")
    assert store.all()[-1].kind == "preference" and store.all()[-1].source == "captured"


@pytest.mark.parametrize("text,kind", [
    ("I prefer studying at night", "preference"),
    ("my bio end-sem is on Jan 10", "date"),
    ("I'm planning a trip to Goa in May", "plan"),
    ("I have decided to drop the photography club", "decision"),
    ("my best friend is called Arjun", "person"),
    ("my laptop has 16 GB of RAM", "fact"),
])
def test_classify(text, kind):
    assert classify(text, dates.find_date(text, TODAY) is not None) == kind


def test_people_are_linked_to_a_person_entity(db):
    store = make_memory(db)
    m = store.add("my sister Riya's birthday is on 3 March", today=TODAY).memory
    assert m.entity_type == "person"
    row = db.conn.execute("SELECT name, role FROM person WHERE id = ?", (m.entity_id,)).fetchone()
    assert (row["name"], row["role"]) == ("Riya", "sister")


# ---------------------------------------------------------------- remember → restart → recall


def test_remember_restart_recall(settings, isolated_home, profile, console):
    db = DB()
    chat, buf, _ = _chat(settings, db, profile, console)
    chat.handle("Remember my bio end-sem is on Jan 10")
    assert "Noted: bio end-sem on Jan 10" in buf.getvalue()
    db.close()

    db2 = DB()  # "restart": a brand-new connection and store on the same file
    store = MemoryStore(db2, KeywordEmbedder())
    ctx, ids = store.context_for("When is my bio exam?", TODAY)
    assert "bio end-sem is on Jan 10" in ctx and "10 January 2027" in ctx and len(ids) == 1
    assert ctx.startswith("<<<UNTRUSTED_DATA") and 'source="memory"' in ctx  # memories are DATA in prompts
    db2.close()


def test_recalled_memory_reaches_the_model_at_the_end_of_the_prompt(settings, db, profile, console):
    chat, _, client = _chat(settings, db, profile, console, ["Your bio end-sem is on 10 January."])
    chat.memory.add("my bio end-sem is on Jan 10")
    chat.handle("When is my bio exam?")
    last = client.calls[0]["messages"][-1]["content"]
    assert "bio end-sem is on Jan 10" in last and last.endswith("User message: When is my bio exam?")
    assert "bio end-sem" not in client.calls[0]["messages"][0]["content"]  # never in the system prompt
    assert chat.memory.all()[0].last_used is not None


def test_only_relevant_memories_are_pulled(db):
    store = make_memory(db)
    for t in ["my bio end-sem is on Jan 10", "I prefer studying at night", "my favourite food is paneer tikka",
              "my gym days are Monday and Thursday", "my hostel room is B-214"]:
        store.add(t, today=TODAY)
    assert store.context_for("briefly, what is inflation?", TODAY) == ("", [])
    ctx, ids = store.context_for("when is my bio exam?", TODAY)
    assert "bio end-sem" in ctx and "paneer" not in ctx and "B-214" not in ctx and len(ids) <= 3


def test_coming_up_uses_real_dates(db):
    store = make_memory(db)
    store.add("my bio end-sem is on Jan 10", today=TODAY)
    store.add("physics assignment is due on 20 December", today=TODAY)
    store.add("I prefer studying at night", today=TODAY)
    ctx, _ = store.context_for("what's coming up this month?", TODAY)
    assert "physics assignment" in ctx and "Sunday 20 December" in ctx
    ctx, _ = store.context_for("anything tomorrow?", TODAY)
    assert "Nothing saved is dated tomorrow" in ctx and "physics assignment" in ctx  # next after the window


# ---------------------------------------------------------------- corrections + duplicates


def test_correction_updates_instead_of_duplicating(settings, db, profile, console):
    chat, buf, client = _chat(settings, db, profile, console)
    chat.handle("remember my bio end-sem is on Jan 10")
    chat.handle("Actually it's Jan 12")
    items = chat.memory.all()
    assert len(items) == 1 and items[0].text == "my bio end-sem is on Jan 12"
    assert items[0].event_date == dates.find_date("Jan 12").date
    assert "Updated: bio end-sem on Jan 12" in buf.getvalue() and client.calls == []
    assert db.recent_actions(1)[0]["tool"] == "update_memory"


def test_correction_needs_something_just_discussed(settings, db, profile, console):
    chat, _, client = _chat(settings, db, profile, console, ["Which date do you mean?"])
    chat.memory.add("my bio end-sem is on Jan 10")
    chat.memory.last_touched = None  # a fresh conversation: nothing discussed yet
    chat.handle("Actually it's Jan 12")
    assert chat.memory.all()[0].text == "my bio end-sem is on Jan 10" and len(client.calls) == 1


def test_near_duplicates_are_caught(db):
    store = make_memory(db)
    assert store.add("my bio end-sem is on Jan 10", today=TODAY).status == "saved"
    assert store.add("My bio end-sem is on Jan 10.", today=TODAY).status == "duplicate"
    assert store.add("remember that my bio end-sem is on jan 10", today=TODAY).status == "duplicate"
    r = store.add("my bio end-sem is on Jan 12", today=TODAY)  # same thing, new date → an update
    assert r.status == "updated" and r.old_text.endswith("Jan 10")
    assert store.count() == 1 and store.all()[0].event_date == date(2027, 1, 12)


def test_update_memory_tool_and_list(db):
    from memory.tools import memory_tools

    store = make_memory(db)
    tools = {t.name: t for t in memory_tools(store)}
    store.add("my gym days are Monday and Thursday", today=TODAY)
    out = tools["update_memory"].func({"match": "gym days", "new_text": "my gym days are Tuesday and Friday"})
    assert out["status"] == "updated" and store.all()[0].text == "my gym days are Tuesday and Friday"
    assert tools["list_memories"].func({})["count"] == 1
    assert tools["recall"].func({"query": "gym"})["memories"][0]["text"].startswith("my gym days")
    with pytest.raises(Exception):
        tools["forget"].func({"match": "everything"})  # never via a tool


# ---------------------------------------------------------------- forgetting


def test_forget_deletes_text_and_embedding(db):
    store = make_memory(db)
    m = store.add("my secret crush is Zorblax the Unforgettable", today=TODAY).memory
    vec = sqlite_vec.serialize_float32(store.embedder.embed([m.text], "doc")[0])
    db.conn.commit()
    raw = db.path.read_bytes()
    assert b"Zorblax" in raw and vec in raw
    store.forget(m.id)
    assert store.count() == 0
    assert db.conn.execute("SELECT COUNT(*) FROM memory_vec WHERE rowid = ?", (m.id,)).fetchone()[0] == 0
    raw = db.path.read_bytes()
    assert b"Zorblax" not in raw and vec not in raw  # really gone from the file, not just hidden


def test_forget_that_removes_the_one_just_discussed(settings, db, profile, console):
    chat, buf, _ = _chat(settings, db, profile, console)
    chat.handle("remember my gym days are Monday and Thursday")
    chat.handle("remember my bio end-sem is on Jan 10")
    chat.handle("forget that")
    assert [m.text for m in chat.memory.all()] == ["my gym days are Monday and Thursday"]
    chat.handle("forget my gym days")
    assert chat.memory.count() == 0


def test_forget_everything_needs_two_confirmations(settings, db, profile, console):
    chat, buf, _ = _chat(settings, db, profile, console, answers=["yes", "no"])
    chat.memory.add("my bio end-sem is on Jan 10")
    chat.memory.add("I prefer studying at night")
    chat.handle("forget everything")
    assert chat.memory.count() == 2 and "Cancelled" in buf.getvalue()

    chat2, buf2, _ = _chat(settings, db, profile, console, answers=["yes", "forget everything"])
    chat2.handle("forget everything")
    assert chat2.memory.count() == 0 and "All 2 memories are gone" in buf2.getvalue()
    assert db.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'memory_vec'").fetchone() is None
    assert b"studying at night" not in db.path.read_bytes()
    assert db.recent_actions(1)[0]["tool"] == "forget_everything"


def test_memories_command_lists_edits_deletes(settings, db, profile, console):
    chat, buf, _ = _chat(settings, db, profile, console)
    m = chat.memory.add("I prefer studying at night", source="captured").memory
    chat.handle("/memories")
    out = buf.getvalue()
    assert "studying at night" in out and "noted from chat" in out
    chat.handle(f"/memories edit {m.id} I prefer studying early in the morning")
    assert chat.memory.get(m.id).text == "I prefer studying early in the morning"
    chat.handle(f"/memories delete {m.id}")
    assert chat.memory.count() == 0


# ---------------------------------------------------------------- privacy


@pytest.mark.parametrize("text", [
    "my password is hunter22", "the otp is 482913", "my card number is " + " ".join(["4111"] * 4),
    "aadhaar " + " ".join(["1234", "5678", "9012"]), "account number " + "1234567" + "8901",
    "IFSC HDFC0001234", "PAN ABCDE1234F",
    "my pin is 4821", "token ghp_" + "A" * 36,
])
def test_secrets_are_never_stored(db, text):
    store = make_memory(db)
    r = store.add(text)
    assert r.status == "refused" and r.reason and store.count() == 0


@pytest.mark.parametrize("text", ["I need to change my password tomorrow", "mom's number is +91 00000 00001",
                                  "my hostel room is B-214", "gym at 7 am"])
def test_ordinary_facts_are_not_mistaken_for_secrets(text):
    assert refuse_reason(text) is None


def test_refusal_is_explained(settings, db, profile, console):
    chat, buf, _ = _chat(settings, db, profile, console)
    chat.handle("remember my password is hunter22")
    assert "I won't keep that" in buf.getvalue() and "password" in buf.getvalue()
    assert chat.memory.count() == 0


def test_exfiltration_guard_catches_memory_text(db):
    store = make_memory(db)
    store.add("my bio end-sem is on Jan 10")
    action = OutgoingAction("send", "message", "stranger", "FYI my bio end-sem is on Jan 10")
    seen = []
    guard_and_send(action, lambda: None, lambda p, s: seen.append((p, s)) or False, dry_run=True, db=db)
    assert seen and seen[0][1] is True and "private data (memories/profile)" in seen[0][0]


# ---------------------------------------------------------------- auto-capture


@pytest.mark.parametrize("msg,facts", [
    ("I prefer studying at night", ["I prefer studying at night"]),
    ("my bio end-sem is on Jan 10", ["my bio end-sem is on Jan 10"]),
    ("I love coffee and my favourite colour is blue", ["I love coffee", "my favourite colour is blue"]),
    ("I'm stressed about my exams", []),  # a passing mood
    ("I'm going to sleep", []),  # no date: not a plan worth keeping
    ("maybe I like tea", []),  # unsure
    ("I think he likes tea", []),
    ("when is my exam?", []),  # a question
    ("explain recursion briefly", []),  # a request
    ("my laptop is slow today", []),  # a passing state
    ("my password is hunter22", []),  # a secret
])
def test_capture_rules(msg, facts):
    assert extract(msg, TODAY) == facts


def test_auto_capture_after_a_reply(settings, db, profile, console):
    chat, buf, _ = _chat(settings, db, profile, console, ["Night owl, then. Duly noted.", "Breathe. One step at a time."])
    chat.handle("I prefer studying at night")
    assert [m.text for m in chat.memory.all()] == ["I prefer studying at night"]
    assert chat.memory.all()[0].source == "captured" and "Noted: you prefer studying at night." in buf.getvalue()
    chat.handle("I'm stressed about my exams")
    assert chat.memory.count() == 1  # moods are never stored


def test_auto_capture_skipped_when_the_model_already_remembered(settings, db, profile, console):
    steps = [[("remember", {"text": "Prefers studying at night"})], "Noted."]
    chat, buf, _ = _chat(settings, db, profile, console, steps)
    chat.handle("Please note that I prefer studying at night")
    assert chat.memory.count() == 1


def test_parse_correction():
    assert parse_correction("Actually it's Jan 12", TODAY).date == date(2027, 1, 12)
    assert parse_correction("no, the 12th of January", TODAY).date == date(2027, 1, 12)
    assert parse_correction("it got moved to Friday", TODAY).date == date(2026, 12, 18)
    assert parse_correction("actually I prefer tea", TODAY) is None
    assert parse_correction("what's on Jan 12?", TODAY) is None


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize("text,expected", [
    ("Jan 10", date(2027, 1, 10)), ("10th of January", date(2027, 1, 10)), ("on 20 December", date(2026, 12, 20)),
    ("10/1", date(2027, 1, 10)), ("2027-02-01", date(2027, 2, 1)), ("tomorrow", date(2026, 12, 16)),
    ("next tuesday", date(2026, 12, 22)), ("in 2 weeks", date(2026, 12, 29)), ("it was on Dec 10", date(2026, 12, 10)),
])
def test_dates(text, expected):
    assert dates.find_date(text, TODAY).date == expected


@pytest.mark.parametrize("text", ["I sat down", "may be later", "the sun is out", "B-214",
                                  "C lab is every Thursday at 2", "gym on Monday, Wednesday and Friday",
                                  "chess club on Fridays"])
def test_not_dates(text):
    assert dates.find_date(text, TODAY) is None


def test_periods():
    assert dates.period_window("what's coming up this month?", TODAY)[1] == date(2026, 12, 31)
    assert dates.period_window("anything next week", TODAY)[:2] == (date(2026, 12, 21), date(2026, 12, 27))
    assert dates.period_window("when is my exam", TODAY) is None


def test_model_cannot_fake_a_memory_action(settings, db, profile):
    """'Forgotten.' without calling forget is hidden; Robin retries with a reminder and the tool really runs."""
    from core.agent import Agent
    from core.tools.builtin import builtin_tools
    from core.tools.executor import ToolExecutor
    from core.tools.registry import ToolRegistry

    store = make_memory(db)
    store.add("my bio end-sem is on Jan 10")
    reg = ToolRegistry(builtin_tools(db, store))
    client = ScriptedClient(["Forgotten. No further action required.", [("forget", {"match": "bio"})], "Done."])
    agent = Agent(Brain(settings, client=client), reg, ToolExecutor(reg, db, dry_run=True, confirm=lambda p, s: False))
    shown = []
    res = agent.run("sys", [{"role": "user", "content": "could you forget about the bio thing"}], profile,
                    on_text=shown.append)
    assert "No further action" not in "".join(shown) and res.retried
    assert store.count() == 0 and res.outcomes[0].tool == "forget"
