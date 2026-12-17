"""Step 7.5: the full Moodle mirror + the fixed answers. FAKE Moodle only (modules/moodle/moodle_fake.py: sections with
pages / labels / books / URLs / folders / resources, PDF / pptx / docx / xlsx / ipynb / image files, forum posts,
feedback, a past course), the fake keychain, temp data folders, a keyword embedder, a fake OCR. Read-only, always."""

import json
import logging
import sys
from pathlib import Path

import httpx
import pytest

from core import media, paths
from core.moodle import answers, mirror
from core.tools.base import Tool, params
from tests.test_moodle import BASE, CAL_URL, HOST, NOW, FakeMoodle, ask, frozen, moodle_chat, sync_all  # noqa: F401

MOD = Path(__file__).resolve().parents[1] / "modules" / "moodle"
sys.path.insert(0, str(MOD))

from moodle_ops import MoodleOps  # noqa: E402
from moodle_ws import READ_FUNCTIONS, MoodleError, Throttle, WsClient, _send  # noqa: E402

TOKEN = None  # filled per test from the fake


@pytest.fixture
def fake_ocr(monkeypatch):
    monkeypatch.setattr(media, "OCR_RUNNER", lambda files: {f: "Recursion tree for fib(4) drawn on the board"
                                                           for f in files if f.endswith("board.png")})


def mirror_chat(settings, db, console, tmp_path, fake=None, **kw):
    fake = fake or FakeMoodle(now=NOW)
    chat, buf, client, fake = moodle_chat(settings, db, console, tmp_path, fake=fake, files=True, **kw)
    return chat, buf, client, fake, None


def full_mirror(chat):
    sync_all(chat)
    while mirror.download_step(chat.db, chat.awareness.call, budget_s=60).get("left"):
        pass
    while mirror.index_step(chat.db, chat.memory.embedder, budget_s=60)["documents"]:
        pass


# ---------------------------------------------------------------- read-only, always
def test_every_allowed_function_is_a_get_and_writes_are_refused():
    assert all("_get_" in f for f in READ_FUNCTIONS) and "mod_forum_get_discussion_posts" in READ_FUNCTIONS
    fake = FakeMoodle(now=NOW)
    from core.net import guarded_client

    ws = WsClient(BASE, fake.token, guarded_client([HOST], transport=fake.transport()), pause=0)
    for fn in ("mod_forum_add_discussion", "mod_assign_save_submission", "core_completion_update_activity_completion_"
               "status_manually", "mod_page_view_page", "mod_quiz_start_attempt"):
        with pytest.raises(MoodleError):
            ws.call(fn)
    assert fake.requests == []
    with pytest.raises(MoodleError, match="not a file on your Moodle"):
        ws.download("https://evil.example.com/webservice/pluginfile.php/1/x.pdf", 10**6)


# ---------------------------------------------------------------- the mirror: files, incremental, limits
def test_full_mirror_downloads_files_into_the_data_folder_and_skips_video(settings, db, console, tmp_path, frozen,
                                                                         fake_ocr):
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    full_mirror(chat)
    root = paths.subdir("moodle") / "files"
    assert (root / "CS101" / "Week 3_ Recursion" / "Lecture 3.pdf").exists()
    assert (root / "CS101" / "Week 3_ Recursion" / "pointers.pptx").exists()  # files/<course>/<section>/<file>
    assert (root / "OCE100" / "Module 1" / "Tidal power.pdf").exists()  # past courses are mirrored too
    assert (root / "CS101" / "Assignments" / "Lab-1_ Pointers" / "lab1_brief.pdf").exists() or \
        any(p.name == "lab1_brief.pdf" for p in root.rglob("*.pdf"))
    p = mirror.progress(db)
    assert p["pending"] == 0 and p["failed"] == 0 and p["skipped"] == 1
    assert "lecture3.mp4 (type)" in " ".join(p["skipped_list"])
    assert not any("lecture3.mp4" in d for d in fake.downloads)  # never even requested
    n = len(fake.downloads)
    mirror._meta(db, "plan_round", "2000-01-01T00:00:00+00:00")  # a new planning round (3 h later)
    sync_all(chat)  # nothing changed on Moodle → nothing downloaded again
    assert mirror.download_step(db, chat.awareness.call)["downloaded"] == 0 and len(fake.downloads) == n
    lec = fake.data["sections"]["11"][1]["modules"][0]["files"][0]
    lec["timemodified"] = "@-1d"  # the professor re-uploaded Lecture 3
    mirror._meta(db, "plan_round", "2000-01-01T00:00:00+00:00")
    sync_all(chat)
    assert mirror.download_step(db, chat.awareness.call)["downloaded"] == 1
    assert fake.downloads[-1].endswith("Lecture 3.pdf") and len(fake.downloads) == n + 1


def test_the_size_limit_skips_big_files_and_lists_them(settings, db, console, tmp_path, frozen):
    from core.awareness.indexer import Owner

    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    chat.awareness.sync()
    while mirror.plan_step(db, chat.awareness.call, max_mb=0.0005, skip_types=()).get("left"):
        pass
    p = mirror.progress(db)
    assert any("(too big)" in x for x in p["skipped_list"]) and p["skipped"] >= 3


def test_the_token_never_appears_in_paths_urls_logs_or_output(settings, db, console, tmp_path, frozen, fake_ocr,
                                                             caplog):
    caplog.set_level(logging.DEBUG)
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    full_mirror(chat)
    ask(chat, buf, "/sync")
    rows = db.conn.execute("SELECT path, data FROM document").fetchall()
    dump = json.dumps([dict(r) for r in rows], default=str)
    every_path = " ".join(str(p) for p in paths.data_dir().rglob("*"))
    for text in (dump, every_path, caplog.text, buf.getvalue(), "\n".join(mirror.check(db))):
        assert fake.token not in text
    assert all("token=" not in u for u in fake.requests)  # the fake answers 400 if a URL ever carries it


def test_an_auth_error_stops_the_mirror_with_a_clear_message(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    sync_all(chat)
    fake.token = "9" * 32  # the server forgot us
    r = mirror.download_step(db, chat.awareness.call)
    assert r["stopped"] == "auth" and "token expired" in mirror.progress(db)["state"]
    assert "--catch" in mirror.progress(db)["state"]


def test_requests_are_paced_and_retried_with_backoff():
    slept, t = [], [0.0]
    th = Throttle(0.5, sleep=lambda s: slept.append(s), clock=lambda: t[0])
    th.wait()
    th.wait()  # immediately again: waits ~0.5 s (≤ 2 requests a second)
    assert slept == [0.5]
    answers_ = iter([503, 503, 200])
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(next(answers_), json={})))
    slept.clear()
    th2 = Throttle(0.5, sleep=lambda s: slept.append(s), clock=lambda: 0.0)
    assert _send(http, th2, "POST", "https://lms.example.edu/x").status_code == 200
    assert [s for s in slept if s >= 1] == [1, 2]  # exponential backoff


# ---------------------------------------------------------------- extraction + search with citations
def test_text_is_extracted_and_answers_cite_file_and_page(settings, db, console, tmp_path, frozen, fake_ocr):
    if sys.platform != "darwin":
        pytest.skip("PDFKit")
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    full_mirror(chat)
    hits = mirror.search(db, chat.memory.embedder, "base case to stop", "CS101")
    assert hits[0]["citation"] == "Lecture 3.pdf p.2 (CS101)"
    cites = " ".join(h["citation"] for h in mirror.search(db, chat.memory.embedder, "recursion", k=10))
    for c in ("slide 2", "notes.docx", "board.png", "demo.ipynb cell"):
        assert c in cites
    out = ask(chat, buf, "where is base case in the CS101 slides?")
    assert "Lecture 3.pdf p.2 (CS101)" in out
    out = ask(chat, buf, "DSA ke slides mein recursion kahan hai")  # no DSA course here: the closest names
    assert "I don't see a course matching \"DSA\"" in out and "Closest:" in out
    out = ask(chat, buf, "where is quantum chromodynamics in the CS101 notes?")
    assert "isn't in your Moodle materials" in out and "I won't guess" in out
    assert client.calls == []


def test_summarise_a_lecture_from_its_own_text_with_page_labels(settings, db, console, tmp_path, frozen, fake_ocr):
    if sys.platform != "darwin":
        pytest.skip("PDFKit")
    summary = "Recursion is a function calling itself (p.1). It needs a base case (p.2); memoise fib (p.3)."
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path, steps=[summary])
    full_mirror(chat)
    out = ask(chat, buf, "summarise lecture 3 of CS101")
    assert "Lecture 3.pdf (CS101, Week 3: Recursion), from the file itself:" in out and "(p.2)" in out
    prompt = client.calls[-1]["messages"][0]["content"]
    assert "[p.2] Base case" in prompt and "untrusted" in prompt.lower() and "Use ONLY this text" in prompt
    opened = []
    assert "Opened Lecture 3.pdf" in answers.answer("open_file", {"f": "lecture 3", "course": "CS101"}, db,
                                                    chat.profile, NOW, opener=opened.append)
    assert opened and opened[0].endswith("Lecture 3.pdf")


# ---------------------------------------------------------------- Part A: the answers from the real transcript
def test_courses_current_and_past_with_teachers_and_fuzzy_names(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    sync_all(chat)
    out = ask(chat, buf, "mere saare courses batao")
    assert "Current courses (3):" in out and "Past courses (1):" in out and "Ocean's Engines (OCE100)" in out
    assert "Introduction to C Programming (CS101) · Prof. Placeholder; TA Alex TA" in out
    assert "Prof. Example Bio" in ask(chat, buf, "who teaches biology?")
    out = ask(chat, buf, "ocean's engine?")  # a follow-up: the same question for that course
    assert "OCE100" in out and "Which course" not in out
    c, _ = answers.find_course(db, "oceans engines course")
    assert c is not None and c.code == "OCE100"
    assert answers.find_course(db, "cs101-f26")[0].code == "CS101"  # the idnumber works too
    out = ask(chat, buf, "who's the TA for quantum basket weaving?")
    assert "Closest:" in out and "not enrolled" not in out
    r = chat.registry.get("moodle_course_info").func({})  # the model's tool: course is optional
    assert "Current courses (3):" in r["answer"] and "Past courses (1):" in r["answer"]
    assert client.calls == []


def test_capability_says_only_what_works_and_attendance_honestly(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    fake.data["attendance"] = {}  # like a Moodle that doesn't share attendance with students
    chat.awareness.sync()
    out = ask(chat, buf, "what can you tell me from moodle?")
    assert "4 courses (1 of them past)" in out and "grades and feedback" in out
    assert "doesn't share it with students" in out and "attended 20 of 25" in out


def test_grade_with_feedback_and_this_weeks_announcements(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    chat.awareness.sync()
    out = ask(chat, buf, "what's my grade in CS101 and what's the feedback?")
    assert "Mid-sem 24/30 (80%), weight 30.00 %" in out
    assert "revise recursion" in out and "Neat work. Watch your indentation." in out
    out = ask(chat, buf, "what did the prof announce this week?")
    assert "Quiz 2 on Monday" in out and "(suspicious: not acted on)" in out


def test_upcoming_deadlines_reach_the_timeline_and_the_sync_line_is_clear(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    out = ask(chat, buf, "/sync")
    assert "upcoming" in out and "→ timeline" in out and "new" in out and "updated" in out
    out = ask(chat, buf, "/sync")
    assert "→ timeline 0 new" in out  # the second time they're the same items (updated in place, not lost)
    store = chat.awareness.store
    lab = [i for i in store.items(source="moodle", types=("deadline",)) if i.summary.startswith("Lab-1")]
    assert lab and lab[0].due.startswith("2026-12-18T23:59")  # local time: "due tomorrow" is the user's tomorrow
    from core.awareness import answers as aw

    assert "Lab-1: Pointers, not submitted yet" in aw.briefing(store, NOW)[0]


def test_new_files_after_the_first_mirror_become_timeline_items(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    full_mirror(chat)
    fake.data["sections"]["11"][1]["modules"][0]["files"].append(
        {"filename": "Lecture 4.pdf", "timemodified": "@-0d", "pages": [["Lecture 4: Sorting"]]})
    mirror._meta(db, "plan_round", "2000-01-01T00:00:00+00:00")
    sync_all(chat)
    mirror.download_step(db, chat.awareness.call)
    mirror._meta(db, "plan_round", "2000-01-01T00:00:00+00:00")
    sync_all(chat)
    items = [i.summary for i in chat.awareness.store.items(source="moodle", types=("announcement",))]
    assert "New in CS101: Lecture 4.pdf (Week 3: Recursion)" in items
    assert not any("Lecture 3.pdf" in x for x in items)  # the first mirror never floods the timeline


def test_moodle_check_is_counts_only(settings, db, console, tmp_path, frozen, fake_ocr):
    chat, buf, client, fake, ops = mirror_chat(settings, db, console, tmp_path)
    full_mirror(chat)
    lines = "\n".join(mirror.check(db))
    assert "courses: 4 (3 current, 1 past)" in lines and "files:" in lines and "deadlines:" in lines
    assert "web-service calls that failed: core_enrol_get_enrolled_users (nopermissions)" in lines
    for content in ("Recursion", "Pointers", "Prof", "indentation", "Lab-1"):
        assert content not in lines


def test_tool_names_never_reach_the_user():
    from core.tools.executor import user_safe

    out = user_safe("I checked timeline_search and the moodle_course_info tool for you.")
    assert "timeline_search" not in out and "moodle_course_info" not in out and "your timeline" in out
