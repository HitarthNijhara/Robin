"""The context layer: talk to Robin like a person. Multi-turn, on the FAKE Moodle mirror / fake timeline / fake
trackers; a scripted model where the model is involved. Nothing real is opened (the opener is a fake)."""

import json
import sys
from datetime import datetime, timedelta

import pytest

from core import context, persona
from core.awareness import answers as tanswers
from core.awareness.store import Item, TimelineStore
from core.context import situation
from core.context.typos import fix_terms, normalise
from core.convo import ConversationState, Entity
from core.moodle import answers as manswers
from tests.test_moodle import NOW, ask, frozen  # noqa: F401
from tests.test_moodle_mirror import fake_ocr, full_mirror, mirror_chat  # noqa: F401
from tests.test_skills import MON, Clock, engine, lane

needs_pdfkit = pytest.mark.skipif(sys.platform != "darwin", reason="PDFKit")


def say(chat, buf, line):
    return ask(chat, buf, line).removeprefix("robin › ")


# ---------------------------------------------------------------- typos
@pytest.mark.parametrize("said, want", [
    ("lsit the,", "list them"), ("opopen 1st", "open 1st"), ("dd Google SWE intern to my intership tracker",
                                                            "add Google SWE intern to my internship tracker"),
    ("Summrise it", "Summarise it"), ("dear Riya, hi", "dear Riya, hi"), ("stop the music", "stop the music"),
    ("game thoery pdf", "game theory pdf")])
def test_typos_and_slips_are_fixed_before_routing(said, want):
    assert normalise(said)[0] == want


def test_search_terms_are_fixed_against_the_real_material():
    assert fix_terms("game thoery", {"game", "theory", "nash"}) == ("game theory", True)
    assert fix_terms("recursion", {"recursion"}) == ("recursion", False)


# ---------------------------------------------------------------- the working set on a real (fake) Moodle mirror
@pytest.fixture
def opened(monkeypatch):
    seen = []
    monkeypatch.setattr(manswers, "_default_open", lambda path: seen.append(path))
    return seen


@needs_pdfkit
def test_list_them_open_1st_typos_bare_verbs_and_next_one(settings, db, console, tmp_path, frozen, fake_ocr, opened):
    chat, buf, client, fake, _ = mirror_chat(settings, db, console, tmp_path)
    full_mirror(chat)
    ask(chat, buf, "where is recursion in the CS101 notes?")
    items = list(chat.convo.latest().items)  # 1. Recursion reading (a page) 2. notes.docx 3. demo.ipynb …
    assert len(items) >= 4 and all(e.kind == "file" for e in items)
    listed = ask(chat, buf, "list them")
    for e in items:  # exactly the stored list, never a regenerated one
        assert e.label in listed
    assert ask(chat, buf, "lsit the,") == listed  # the typo gives the same answer
    out = say(chat, buf, "open 1st")  # a Moodle page has no file: Robin says what it says instead of failing
    assert items[0].label in out and "email" not in out.lower() and opened == []
    out = say(chat, buf, "opopen 2nd")
    assert out.startswith(f"Opened {items[1].label}") and len(opened) == 1
    out = say(chat, buf, "open")  # bare verb: the file we're on
    assert out.startswith(f"Opened {items[1].label}") and len(opened) == 2
    out = say(chat, buf, "next one")
    assert out.startswith(f"Opened {items[2].label}")
    pdf = next(e for e in items if e.label.endswith(".pdf"))
    out = say(chat, buf, "of the things you listed open the first pdf")
    assert out.startswith(f"Opened {pdf.label}")
    out = say(chat, buf, "summarise it")
    assert pdf.label in out
    assert all(not c.get("tools") for c in client.calls)  # no routing went to the model (only the summary may)


@needs_pdfkit
def test_open_1st_pdf_and_equally_likely_items_get_numbered_options(settings, db, console, tmp_path, frozen, fake_ocr,
                                                                     opened):
    chat, buf, client, fake, _ = mirror_chat(settings, db, console, tmp_path)
    full_mirror(chat)
    ask(chat, buf, "where is recursion in the CS101 notes?")
    items = chat.convo.latest().items
    pdfs = [e for e in items if e.label.lower().endswith(".pdf")]
    out = say(chat, buf, "open 1st pdf")
    assert out.startswith(f"Opened {pdfs[0].label}")
    chat.convo.active = None
    out = say(chat, buf, "open it")
    if len(items) > 1:
        assert out.startswith("Which one?") and "1. " in out and "2. " in out
        out = say(chat, buf, "2")
        assert out.startswith(f"Opened {items[1].label}")


def test_a_name_from_the_list_opens_it_or_asks_with_numbers():
    st = ConversationState()
    st.show("files", [Entity("file", "1", "Market Design Part 1.pdf"), Entity("file", "2", "Market Design Part 3.pdf"),
                      Entity("file", "3", "Midterm review sheet.pdf")], "Files", "nash")
    r = context.resolve("market design pdf", st)
    assert r.action == "ask" and [e.id for e in r.entities] == ["1", "2"]
    text = context.ask_which(r, st)
    assert "1. Market Design Part 1.pdf" in text and "2. Market Design Part 3.pdf" in text
    r = context.resolve("the second one", st)
    assert r.action == "open" and r.entities[0].id == "2"
    r = context.resolve("open the midterm review sheet", st)
    assert r.action == "open" and r.entities[0].id == "3"


def test_references_resolve_against_the_most_recent_matching_list():
    st = ConversationState()
    st.show("emails", [Entity("email", "a", "Fee circular", {"n": 1}), Entity("email", "b", "Lab moved", {"n": 2})])
    st.show("files", [Entity("file", "7", "Week 8.pdf"), Entity("file", "8", "Week 9.pptx")])
    assert context.resolve("open the 2nd", st).entities[0].id == "8"
    assert context.resolve("read the 2nd email", st).entities[0].id == "b"  # the email list, not the latest
    assert context.resolve("open the pdf", st).entities[0].id == "7"  # only one pdf
    assert context.resolve("open #3", st).note.startswith("There are only 2")
    st.focus(Entity("chat", "Meera", "Meera", {"person": "Meera"}), "read")
    r = context.resolve("message her: are you coming tomorrow?", st)
    assert r.action == "message" and r.entities[0].label == "Meera" and r.text == "are you coming tomorrow?"
    assert context.resolve("what's the weather like in Delhi today", st) is None  # a new request


def test_and_grades_inherits_the_active_course(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake, _ = mirror_chat(settings, db, console, tmp_path)
    from tests.test_moodle import sync_all

    sync_all(chat)
    ask(chat, buf, "who teaches CS101?")
    assert chat.convo.active is not None and chat.convo.active.kind == "course"
    out = ask(chat, buf, "and grades?")
    assert "CS101" in out and client.calls == []


# ---------------------------------------------------------------- the card + the list guard
def test_the_card_has_the_active_topic_the_last_list_with_ids_and_the_time():
    st = ConversationState()
    st.show("files", [Entity("file", "12", "Market Design Part 1.pdf"), Entity("file", "13", "Midterm review sheet.pdf")],
            query="nash")
    st.focus(st.shown[-1].items[0], "open")
    st.note("Opened Market Design Part 1.pdf (EC100).")
    c = context.card(st, datetime(2026, 12, 18, 3, 10), "The user is on break at home.")
    assert "Active: file \"Market Design Part 1.pdf\" [id 12]" in c and "2. Midterm review sheet.pdf [id 13]" in c
    assert "Friday 18 December, 03:10" in c and "on break at home" in c and "Recent answers: Opened" in c
    block = persona.context_block(datetime(2026, 12, 18, 3, 10), "", c)
    assert block.index(c) < block.index("[End of context]")


def test_listed_items_that_were_never_shown_are_caught():
    known = ["Market Design Part 1.pdf", "Market Design Part 3.pdf", "Midterm review sheet.pdf"]
    good = "1. Market Design Part 1.pdf (pp.10–13)\n2. Market Design Part 3.pdf\n3. Midterm review sheet.pdf p.12"
    bad = good + "\n4. Market Design Part 4.pdf\n5. Market Design Part 7.pdf"
    assert context.unbacked_items(good, known) == []
    assert context.unbacked_items(bad, known) == ["Market Design Part 4", "Market Design Part 7"]


def test_the_model_cant_list_hallucinated_files(settings, db, console):
    from core.llm import Brain
    from core.cli import Chat
    from tests.conftest import ScriptedClient

    fake_list = "Here they are:\n1. Market Design Part 1.pdf\n2. Market Design Part 4.pdf\n3. Market Design Part 7.pdf"
    client = ScriptedClient([fake_list, fake_list])
    con, buf = console
    from tests.test_moodle import PROFILE

    chat = Chat(settings, PROFILE, Brain(settings, client=client), con, db=db)
    chat.convo.show("files", [Entity("file", "1", "Market Design Part 1.pdf"), Entity("file", "3", "Midterm review sheet.pdf")])
    out = ask(chat, buf, "which of them have the nash proofs in the files")
    assert "Part 4" not in out and "Part 7" not in out
    assert any("aren't in anything shown" in str(m.get("content")) for m in client.calls[-1]["messages"])


# ---------------------------------------------------------------- life context + the smarter briefing
def _course(db, code, name, start, end):
    db.conn.execute("INSERT INTO course (code, name, data, source) VALUES (?, ?, ?, 'moodle')",
                    (code, name, json.dumps({"start": start, "end": end})))
    db.conn.commit()


def test_situation_term_ended_and_home_means_on_break(db):
    now = datetime(2026, 12, 18, 3, 5).astimezone()
    _course(db, "EC100", "Principles of Economics", "2026-08-01T00:00:00", "2026-12-12T00:00:00")
    _course(db, "CS201", "Data Structures", "2027-01-12T00:00:00", "2027-05-01T00:00:00")
    TimelineStore(db).add([Item("email", "inbox:9", (now - timedelta(days=2)).isoformat(), "announcement",
                                "Office: Fee circular. We hope you have reached home safely.", confidence=0.9)])
    s = situation.build(db, now)
    assert s.on_break and s.at_home and s.night and s.term_ended.isoformat() == "2026-12-12"
    text = situation.note(db, now)
    assert "on break at home" in text and "next term starts Tue 12 Jan" in text and "don't say good morning" in text


def test_the_briefing_uses_names_overdue_since_and_batches_files(db):
    now = MON.replace(hour=9)
    _course(db, "EC100", "Principles of Economics", "2026-08-01T00:00:00", "2027-01-30T00:00:00")
    store = TimelineStore(db)
    store.add([
        Item("moodle", "moodle:assign:1", now.isoformat(), "deadline", "Problem set 4, not submitted yet",
             thread_name="EC100", due="2026-12-13T22:00:00+05:30", confidence=1.0),
        Item("moodle", "moodle:assign:2", now.isoformat(), "deadline", "Essay draft, not submitted yet",
             thread_name="EC100", due="2026-12-16T23:59:00+05:30", confidence=1.0),
        Item("email", "inbox:3", now.isoformat(), "deadline", "Office: most issues are sorted now, submit by Fri",
             due="2026-12-18T17:00:00+05:30", confidence=0.9),
        Item("moodle", "moodle:file:8", now.isoformat(), "announcement", "New in EC100: W8.pdf", thread_name="EC100",
             confidence=0.8),
        Item("moodle", "moodle:file:9", now.isoformat(), "announcement", "New in EC100: W9.pdf", thread_name="EC100",
             confidence=0.8),
        Item("moodle", "moodle:file:11", now.isoformat(), "announcement", "New in EC100: W11.pptx",
             thread_name="EC100", confidence=0.8),
        Item("whatsapp", "g:1", (now - timedelta(days=5)).isoformat(), "question",
             "Kabir asked you: can you send the notes?", thread_name="Batch 2027", confidence=0.9,
             ref={"group": True}),
        Item("whatsapp", "g:2", now.isoformat(), "question", "Riya asked you: anyone has the charger?",
             thread_name="Batch 2027", confidence=0.9, ref={"group": True}),
        Item("whatsapp", "d:1", now.isoformat(), "question", "Riya asked you: lunch at 1?", thread_name="Riya",
             confidence=0.9, ref={"group": False}),
    ])
    out = tanswers.full_briefing(store, now, "sir", me=("Sam",))
    assert "Principles of Economics: Problem set 4" in out and "overdue since Sun 10 PM" in out
    assert "EC100" not in out.replace("(EC100)", "")
    assert "most issues are sorted now" not in out
    assert "3 new files in Principles of Economics: W8, W9, W11" in out
    assert "lunch at 1?" in out and "charger" not in out and "send the notes" not in out
    overdue = out.index("Overdue:")
    assert out.index("Problem set 4") > overdue and out.index("Essay draft") > out.index("Coming up:")


def test_a_3am_briefing_never_says_good_morning(db):
    out = tanswers.full_briefing(TimelineStore(db), MON.replace(hour=3), "sir")
    assert "Good morning" not in out and out.startswith("It's 3:00 AM, sir")


# ---------------------------------------------------------------- trackers: no silent duplicates
def test_a_near_duplicate_tracker_row_asks_first(db):
    eng, shown, prof = engine(db, Clock(MON.replace(hour=12)))
    ln = lane(db, eng, prof)
    ln.handle("make me an internship tracker (company, role, deadline)")
    ln.handle("add Google SWE intern, deadline 20 Jan to my internship tracker")
    out = ln.handle("dd Google SWE intern to my intership tracker")
    assert out.startswith("Google SWE intern is already in your internship tracker (deadline 20 Jan)")
    assert len(ln.trackers.items("internship")) == 1
    out = ln.handle("add Google SWE intern, deadline 25 Jan to my internship tracker")
    assert "Update it with deadline 25 Jan" in out
    assert ln.handle("update it") == "Updated Google SWE intern: deadline 25 Jan."
    assert [i["fields"]["deadline"] for i in ln.trackers.items("internship")] == ["25 Jan"]
    ln.handle("add Google SWE intern to my internship tracker")
    assert ln.handle("add a second").startswith("Added Google SWE intern")
    assert len(ln.trackers.items("internship")) == 2
    shown_rows = []
    ln.on_list = lambda kind, items, title="": shown_rows.extend(items)
    ln.handle("show my internship tracker")
    assert [e.kind for e in shown_rows] == ["tracker_row", "tracker_row"]


def test_the_context_bench_cases_are_well_formed():
    from bench import context_eval as b

    assert len(b.CASES) >= 12 and all(c.turns and c.setup in ("mirror", "trackers") for c in b.CASES)
    assert all(len(c.turns) >= 2 for c in b.CASES if "typo is fixed" not in c.name)  # multi-turn
