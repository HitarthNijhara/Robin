"""Step 7: Moodle (READ-ONLY) + calculators. Everything runs against the FAKE Moodle server (modules/moodle/
moodle_fake.py: the web-service JSON shapes + an .ics export, from fixtures/moodle) through an httpx mock transport.
Nothing ever reaches a real Moodle; secrets go to the fake keychain; the clock is frozen at noon, Thu 17 Dec 2026 IST."""

import base64
import hashlib
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from core import calc
from core.calc import CalcError
from core.cli import Chat
from core.llm import Brain
from core.moodle import answers, store as mstore
from core.net import NetworkBlocked, guarded_client
from core.profile import Profile
from core.tools.base import Tool, params
from core.tools.builtin import builtin_tools
from core.tools.registry import ToolRegistry
from tests.conftest import FakeIO, ScriptedClient, make_memory

MOD = Path(__file__).resolve().parents[1] / "modules" / "moodle"
sys.path.insert(0, str(MOD))

from moodle_fake import BASE, CAL_URL, FakeMoodle  # noqa: E402
from moodle_ops import MoodleOps  # noqa: E402
from moodle_ws import READ_FUNCTIONS, MoodleError, WsClient, parse_ics  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=IST)
HOST = "lms.example.edu"
PROFILE = Profile(full_name="Sam Test", nickname="Sammy", address="nickname", moodle_url=BASE,
                  grade_scale={"A": 10, "A-": 9, "B": 8, "B-": 7, "C": 6}, grade_cutoffs={"A": 85, "A-": 80, "B": 70},
                  course_credits={"CS101": 4, "BIO110": 3, "ECO101": 3}, cgpa_before=8.4, credits_before=40)


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setenv("ROBIN_TIMEZONE", "Asia/Kolkata")
    import core.when

    monkeypatch.setattr(core.when, "now_local", lambda tz=None: NOW)
    return NOW


def fake_ops(tmp_path=None, token=True, cal=True, fake=None, files_dir=None):
    fake = fake or FakeMoodle(now=NOW)
    http = guarded_client([HOST], transport=fake.transport())
    ops = MoodleOps(BASE, fake.token if token else None, CAL_URL if cal else None, http,
                    cache_dir=(tmp_path / "cache") if tmp_path else None, pause=0, files_dir=files_dir)
    return ops, fake


def moodle_chat(settings, db, console, tmp_path, token=True, cal=True, profile=PROFILE, fake=None, steps=(),
                files=False):
    from core import paths

    ops, fake = fake_ops(tmp_path, token, cal, fake, paths.subdir("moodle") / "files" if files else None)
    from core import secrets

    if token:  # what setup saves (the ONE connection check looks for it)
        secrets.set_secret("moodle_token", fake.token)
    if cal:
        secrets.set_secret("moodle_calendar_url", CAL_URL)
    tools = [Tool("moodle_snapshot", "x", params(), "read", lambda a: ops.snapshot(**a), hidden=True,
                  outside_content=True),
             Tool("moodle_status", "x", params(), "read", lambda a: ops.status(), hidden=True),
             Tool("moodle_courses", "x", params(), "read", lambda a: ops.courses(), hidden=True),
             Tool("moodle_contents", "x", params(), "read", lambda a: ops.contents(**a), hidden=True,
                  outside_content=True)]
    if files:
        tools.append(Tool("moodle_download", "x", params(), "read", lambda a: ops.download(**a), hidden=True))
    reg = ToolRegistry(builtin_tools(db, make_memory(db)) + tools)
    con, buf = console
    client = ScriptedClient(list(steps))
    chat = Chat(settings, profile, Brain(settings, client=client), con, db=db, registry=reg,
                ask=lambda q: pytest.fail(f"Robin asked: {q}"))
    return chat, buf, client, fake


def sync_all(chat):
    """A sync + the mirror's per-course pass (what Robin's background loop does after a sync)."""
    from core.moodle import mirror

    chat.awareness.sync()
    while mirror.plan_step(chat.db, chat.awareness.call, budget_s=600).get("left"):
        pass


def ask(chat, buf, line: str) -> str:
    n = len(buf.getvalue())
    chat.handle(line)
    return " ".join(buf.getvalue()[n:].split())


# ---------------------------------------------------------------- READ-ONLY, enforced before any request
@pytest.mark.parametrize("fn", ["mod_assign_save_submission", "mod_assign_submit_for_grading", "core_user_update_users",
                                "mod_forum_add_discussion_post", "mod_assign_view_assignment", "core_files_upload",
                                "mod_attendance_update_user_status"])
def test_write_functions_are_refused_without_a_request(fn):
    fake = FakeMoodle(now=NOW)
    ws = WsClient(BASE, fake.token, guarded_client([HOST], transport=fake.transport()), pause=0)
    with pytest.raises(MoodleError) as e:
        ws.call(fn)
    assert e.value.kind == "refused" and fake.requests == []


def test_a_full_snapshot_only_ever_calls_read_functions_and_never_shows_the_token(tmp_path):
    ops, fake = fake_ops(tmp_path)
    snap = ops.snapshot()
    heavy = [ops.contents(c["id"]) for c in snap["courses"]]
    for h in heavy:
        for k in ("attendance", "people", "outlines"):
            snap.setdefault(k, [])
            snap[k] += h[k]
    assert snap["mode"] == "token" and snap["token_state"] == "valid" and not snap["notes"]
    assert set(fake.calls) <= READ_FUNCTIONS and all("_get_" in f for f in fake.calls)
    assert len(snap["courses"]) == 4 and [c["code"] for c in snap["courses"] if c["past"]] == ["OCE100"]
    assert {a["name"]: a["status"] for a in snap["assignments"]}["Lab-1: Pointers"] == "not submitted"
    assert snap["attendance"][0]["present"] == 16 and snap["attendance"][0]["absent"] == 3
    assert {p["role"] for p in snap["people"]} == {"Teacher", "Non-editing teacher"}
    assert fake.token not in json.dumps(snap)
    if sys.platform == "darwin":  # the outline PDF, read on the Mac with PDFKit, kept in Robin's cache
        assert "End-sem 40%" in snap["outlines"][0]["text"]
        assert list((tmp_path / "cache" / "CS101").glob("*.pdf"))


def test_only_the_users_moodle_host_is_reachable():
    fake = FakeMoodle(now=NOW)
    http = guarded_client([HOST], transport=fake.transport())
    ops = MoodleOps(BASE, None, "https://evil.example.com/cal.ics", http, pause=0)
    snap = ops.snapshot()
    assert snap["events"] == [] and "calendar export not read (NetworkBlocked)" in snap["notes"]
    with pytest.raises(NetworkBlocked):
        http.get("https://evil.example.com/")


def test_an_expired_token_falls_back_to_the_calendar_and_says_so():
    fake = FakeMoodle(now=NOW, token="1" * 32)  # the server no longer knows our token
    ops = MoodleOps(BASE, "0" * 31 + "1", CAL_URL, guarded_client([HOST], transport=fake.transport()), pause=0)
    snap = ops.snapshot()
    assert snap["mode"] == "calendar" and snap["token_state"] == "expired" and len(snap["events"]) == 5
    assert any("robin setup moodle" in n for n in snap["notes"])


def test_the_ics_export_is_parsed():
    ev = parse_ics(FakeMoodle(now=NOW).ics())
    lab = next(e for e in ev if e["title"].startswith("Lab-1"))
    assert lab["course"] == "CS101" and lab["kind"] == "assignment" and lab["start"].startswith("2026-12-18T18:29")
    assert next(e for e in ev if "Guest lecture" in e["title"])["kind"] == "event"
    assert next(e for e in ev if "Guest" in e["title"])["description"] == "In the main auditorium, all welcome."


# ---------------------------------------------------------------- into the shared tables, people, timeline
def test_snapshot_lands_in_the_shared_tables_and_moodle_roles_win(db, tmp_path):
    from core.mail.people import PeopleBook

    book = PeopleBook(db, ("example.edu",))
    book.set_role("alex.ta@example.edu", "friend", source="mail", name="Alex TA")  # a mail guess first
    ops, _ = fake_ops(tmp_path)
    snap = ops.snapshot()
    counts = mstore.save(db, snap, NOW, ("example.edu",))
    assert counts["courses"] == 4 and counts["past_courses"] == 1 and counts["grades"] == 6
    for c in snap["courses"]:
        mstore.save_contents(db, ops.contents(c["id"]), NOW, ("example.edu",))
    assert db.conn.execute("SELECT COUNT(*) FROM attendance WHERE source = 'moodle'").fetchone()[0] == 32
    titles = [r["title"] for r in db.conn.execute("SELECT title FROM deadline WHERE source = 'moodle'")]
    assert titles.count("Lab-1: Pointers") == 1  # the .ics copy of the same deadline is merged
    assert "Semester fee payment deadline" in titles  # a calendar-only deadline stays
    assert PeopleBook(db, ()).by_email("alex.ta@example.edu")["role"] == "TA"  # Moodle overwrites the guess
    assert PeopleBook(db, ()).by_email("prof.placeholder@example.edu")["role"] == "professor"
    cs = next(c for c in answers.courses(db) if c.code == "CS101")
    if sys.platform == "darwin":
        assert cs.data["weights"] == {"Labs": 20, "Quizzes": 10, "Mid-sem": 30, "End-sem": 40}
        assert cs.data["attendance_min"] == 75 and cs.data["lectures"] == 40


def test_moodle_deadlines_lead_the_briefing_and_email_copies_are_hidden(db, tmp_path):
    from core.awareness import answers as aw
    from core.awareness.store import Item, TimelineStore

    store = TimelineStore(db)
    store.add([Item("email", "inbox:1", NOW.isoformat(), "deadline", "College Office: Lab-1 submission",
                    thread_name="Lab-1 submission", due="2026-12-18", confidence=0.95, ref={"trusted": True}),
               Item("whatsapp", "1:1", NOW.isoformat(), "deadline", "Riya: trek photos due friday",
                    due="2026-12-18", confidence=0.7)])
    ops, _ = fake_ops(tmp_path)
    counts = mstore.save(db, ops.snapshot(), NOW)
    assert counts["hidden_duplicates"] == 1
    text, _ = aw.briefing(store, NOW)
    lines = text.splitlines()[1:]
    assert "Lab-1: Pointers, not submitted yet" in lines[0] and "CS101" in lines[0]
    assert "College Office: Lab-1 submission" not in text and "trek photos" in text
    assert "Lab-0" not in text  # submitted: done
    nudge = aw.nudge(store, NOW)
    assert nudge and "Lab-1: Pointers, not submitted yet" in nudge[0]
    flagged = [i for i in store.items(source="moodle", types=("announcement",)) if i.flagged]
    assert flagged and "not followed" in flagged[0].summary  # instructions in an announcement: never acted on


# ---------------------------------------------------------------- the fast lane (no model) + gentle sync
def test_moodle_questions_are_answered_from_real_data_without_the_model(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake = moodle_chat(settings, db, console, tmp_path)
    sync_all(chat)
    assert "Moodle: 4 courses (1 past)" in ask(chat, buf, "/sync")
    out = ask(chat, buf, "what's due this week?")
    assert "Lab-1: Pointers, not submitted yet" in out and "Fri 18 Dec" in out
    assert "isn't submitted yet" in ask(chat, buf, "is lab-1 submitted?")
    assert "draft saved" in ask(chat, buf, "did I submit the cell biology report?")
    out = ask(chat, buf, "my grades in C programming")
    assert "Lab-0: Hello World 18/20 (90%)" in out and "42/50 (84%)" in out
    out = ask(chat, buf, "what's my attendance?")
    assert "CS101: 85% (17 of 20, 1 late)" in out and "BIO110: 75% (9 of 12)" in out
    assert "ECO101" not in out  # not on Moodle: never invented
    assert "TA: Alex TA (alex.ta@example.edu)" in ask(chat, buf, "who's the TA for CS101?")
    assert "Prof. Example Bio" in ask(chat, buf, "who teaches biology?")
    assert "Next: Quiz 2 (CS101), due Sun 20 Dec at 6:00 PM" in ask(chat, buf, "when is my next quiz?")
    if sys.platform == "darwin":
        assert "Labs 20%, Quizzes 10%, Mid-sem 30%, End-sem 40%" in ask(chat, buf, "grading in CS101")
        # outline: 40 lectures, 20 so far, 17 attended → (17 + 20 − n) / 40 ≥ 75 % → n ≤ 7
        assert "you can miss 7 of them" in ask(chat, buf, "how many classes can I miss in C programming?")
        # labs 18/20 → 18 of 20 %, mid-sem 24/30 → 24 of 30 %: 42 banked → (80 − 42) / 40 = 95 %
        out = ask(chat, buf, "what do I need in the end-sem for 80% in CS101?")
        assert "you need 95% in the end-sem" in out and "quizzes" in out
        out = ask(chat, buf, "what do I need in the end-sem for an A- in CS101?")
        assert "For 80% overall in CS101 you need 95%" in out
        out = ask(chat, buf, "what do I need in end-sems for an 8.5 CGPA?")
        # (8.5 × 50 − 8.4 × 40) / 10 = 8.9 → A- (9) or better; A- = 80 % → CS101 needs 95 % in the end-sem
        assert "SGPA of 8.90" in out and "roughly A- or better in every course" in out
        assert "CS101 (A- = 80%): 95% in the end-sem" in out
    out = ask(chat, buf, "my sgpa: CS101 A, BIO110 B, ECO101 A-")
    assert "9.10" in out  # (4×10 + 3×8 + 3×9) / 10
    assert "That's 80%" in ask(chat, buf, "I've attended 20 of 25 in CS101, how many can I miss?")
    assert client.calls == []  # every one answered in code, from real data
    assert set(fake.calls) <= READ_FUNCTIONS


def test_moodle_is_read_every_3_hours_not_every_sync(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake = moodle_chat(settings, db, console, tmp_path)
    chat.awareness.sync()
    n = fake.calls.count("core_webservice_get_site_info")
    chat.awareness.indexer.sync()  # the automatic 20-minute sync: Moodle isn't due yet
    assert fake.calls.count("core_webservice_get_site_info") == n
    chat.awareness.sync()  # /sync: read now
    assert fake.calls.count("core_webservice_get_site_info") == n + 1


def test_calendar_only_mode_says_what_it_cannot_see(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake = moodle_chat(settings, db, console, tmp_path, token=False)
    chat.awareness.sync()
    assert "Lab-1: Pointers" in ask(chat, buf, "what's due this week?")
    assert "can't see whether it's submitted" in ask(chat, buf, "is lab-1 submitted?")
    assert "needs the Moodle app token" in ask(chat, buf, "my grades")
    assert fake.calls == []


def test_an_empty_cache_is_read_on_demand_never_explained_away(settings, db, console, tmp_path, frozen):
    chat, buf, client, fake = moodle_chat(settings, db, console, tmp_path)
    assert "isn't submitted yet" in ask(chat, buf, "is lab-1 submitted?") and client.calls == []
    assert "core_webservice_get_site_info" in fake.calls  # it read Moodle first


# ---------------------------------------------------------------- calculators (plain code)
def test_attendance_calculators():
    assert calc.attendance_pct(17, 20) == 85
    assert calc.can_miss(17, 20, 75) == 2  # 17/22 = 77 %, 17/23 = 73.9 %
    assert calc.can_miss(17, 20, 75, remaining=20) == 7
    assert calc.must_attend(14, 20, 75) == 4  # 18/24 = 75 %
    assert calc.must_attend(18, 20, 75) == 0
    with pytest.raises(CalcError):
        calc.attendance_pct(0, 0)


def test_gpa_calculators_never_guess_the_scale():
    scale = {"A": 10, "B": 8}
    assert calc.sgpa([(4, "A"), (3, "b")], scale) == pytest.approx(9.142857, 1e-4)
    assert calc.cgpa(8.0, 40, 9.0, 10) == pytest.approx(8.2)
    assert calc.required_sgpa(8.5, 8.0, 40, 10) == pytest.approx(10.5)
    assert calc.lowest_grade_for(8.5, {"A": 10, "A-": 9, "B": 8}) == "A-"
    with pytest.raises(CalcError, match="grade scale isn't set"):
        calc.sgpa([(4, "A")], {})
    r = calc.endsem_needed({"Labs": 20, "Mid-sem": 30, "End-sem": 50}, {"Labs": (18, 20), "Mid-sem": (15, 30)}, 70)
    assert r.needed_pct == 74.0 and r.have == 33.0  # (70 − 18 − 15) / 50 = 74 %


# ---------------------------------------------------------------- setup: calendar link + the app login flow
def _launch(base: str, passport: str, token: str) -> str:
    sig = hashlib.md5(f"{base}{passport}".encode()).hexdigest()
    return "moodlemobile://token=" + base64.b64encode(f"{sig}:::{token}:::private".encode()).decode()


def test_the_launch_token_is_checked_against_this_site_and_login():
    from core.setup.moodle import TokenError, decode_launch, launch_url, normalise_url

    assert normalise_url("lms.example.edu/my/") == BASE
    assert "service=moodle_mobile_app&passport=42" in launch_url(BASE, "42")
    assert decode_launch(_launch(BASE, "42", "a" * 32), BASE, "42") == "a" * 32
    with pytest.raises(TokenError, match="different login"):
        decode_launch(_launch(BASE, "41", "a" * 32), BASE, "42")
    with pytest.raises(TokenError):
        decode_launch("hello", BASE, "42")


def test_setup_moodle_saves_secrets_in_the_keychain_only(monkeypatch, settings):
    from core import secrets
    from core.setup import moodle as setup_moodle

    fake = FakeMoodle(now=NOW)
    checks = setup_moodle.MoodleChecks(transport=fake.transport())
    monkeypatch.setattr(setup_moodle.pysecrets, "randbelow", lambda n: 42)
    io = FakeIO(["lms.example.edu", CAL_URL, _launch(BASE, "42", fake.token), "A=10, A-=9, B=8", "A=85",
                 "4", "3", "", "75", "8.1 over 40"])
    res = setup_moodle.run_moodle(Profile(full_name="Sam Test"), io, checks)
    p = res.profile
    assert res.status == "done" and p.moodle_url == BASE and HOST in p.connected_hosts
    assert secrets.get_secret("moodle_token") == fake.token and secrets.get_secret("moodle_calendar_url") == CAL_URL
    assert p.grade_scale == {"A": 10, "A-": 9, "B": 8} and p.course_credits == {"CS101": 4, "BIO110": 3}
    assert p.cgpa_before == 8.1 and p.credits_before == 40
    said = " ".join(io.said)
    assert fake.token not in said and "authtoken" not in said and "3 current courses" in said
    assert "launch.php?service=moodle_mobile_app&passport=42" in said
    assert fake.token not in p.model_dump_json()


def test_setup_qr_fallback_and_calendar_only(monkeypatch):
    from core import secrets
    from core.setup import moodle as setup_moodle

    fake = FakeMoodle(now=NOW)
    checks = setup_moodle.MoodleChecks(transport=fake.transport())
    io = FakeIO([BASE, "", "qr", f"moodlemobile://{BASE}?qrlogin=fake-qr-key&userid=501", "", "", "", "", ""])
    assert setup_moodle.run_moodle(Profile(), io, checks).status == "done"
    assert secrets.get_secret("moodle_token") == fake.token
    secrets.delete_secret("moodle_token")
    io = FakeIO([BASE, CAL_URL, "", "", "", "", "", ""])
    setup_moodle.run_moodle(Profile(), io, checks)
    assert "calendar link only" in " ".join(io.said)


def test_doctor_rows(monkeypatch, settings):
    from core import secrets
    from core.profile import save_profile
    from core.setup import moodle as setup_moodle

    save_profile(Profile(moodle_url=BASE), settings.profile_path)
    fake = FakeMoodle(now=NOW)
    checks = setup_moodle.MoodleChecks(transport=fake.transport())
    secrets.set_secret("moodle_calendar_url", CAL_URL)
    secrets.set_secret("moodle_token", fake.token)
    rows = {r[1]: r for r in setup_moodle.doctor_rows(checks)}
    assert rows["moodle calendar"][2].startswith("works") and rows["moodle token"][2].startswith("exists, valid")
    assert "never" in rows["moodle last sync"][2]
    secrets.set_secret("moodle_token", "2" * 32)
    rows = {r[1]: r for r in setup_moodle.doctor_rows(checks)}
    assert "expired" in rows["moodle token"][2]
