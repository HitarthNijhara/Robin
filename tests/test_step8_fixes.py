"""Step 8 real-run fixes: clean times, the full briefing on request, tracker field proposals, honest tracker writes +
typos, readable Moodle search answers, notifications as "Robin". Fakes only: nothing real is opened, shown or sent."""

import json
import os
import stat
from datetime import timedelta
from pathlib import Path

import pytest

from core import notify
from core.awareness.store import Item, TimelineStore
from core.moodle import answers as manswers
from core.moodle.extract import clean_text, needs_spacing, spaced_from_bounds
from core.skills.chat import skill_tools
from core.tools.executor import user_safe
from tests.test_skills import MON, Clock, engine, lane


# ---------------------------------------------------------------- 1. times survive the output filter
def test_skill_times_print_clean(db):
    clock = Clock(MON.replace(hour=12))
    eng, shown, prof = engine(db, clock)
    ln = lane(db, eng, prof)
    out = user_safe(ln.handle("what skills do I have?"))
    assert "something went wrong" not in out
    assert "every day at 08:30" in out and "next Tue 08:30" in out and "Quiet hours: 01:00-08:00" in out
    assert user_safe(ln.handle("move my briefing to 8")) == "Morning briefing now runs every day at 08:00."
    # the filter still hides real internals
    assert "'id'" not in user_safe("I couldn't do that, sir: 'id'.")


# ---------------------------------------------------------------- 2. an asked-for briefing is the full picture
def test_run_my_morning_briefing_is_the_full_briefing_even_in_quiet_hours(db):
    store = TimelineStore(db)
    clock = Clock(MON.replace(hour=2))  # inside quiet hours: you asked, so it's shown
    store.add([Item("moodle", "moodle:assign:9", MON.isoformat(), "deadline", "Lab-2: Trees, not submitted yet",
                    thread_name="CS101", due="2026-12-16T23:59:00+05:30", confidence=1.0),
               Item("moodle", "moodle:news:9", MON.isoformat(), "announcement", "Prof: Quiz moved to Friday",
                    thread_name="CS101", confidence=0.8)])
    eng, shown, prof = engine(db, clock, call=lambda n, **a: {"events": [
        {"title": "CS101 lecture", "when": "10:00", "start": "2026-12-14T10:00:00+05:30"}]},
        has=lambda n: n == "calendar_list")
    eng.tick()  # the scheduled run catches nothing (02:00), and a manual one ignores what was seen before
    out = lane(db, eng, prof).handle("run my morning briefing now")
    assert "Nothing new" not in out
    assert "CS101 lecture" in out and "Lab-2" in out and "Quiz moved to Friday" in out
    out2 = eng.run_now("morning-briefing")  # asking twice: still the whole picture, never a delta
    assert "Lab-2" in out2


# ---------------------------------------------------------------- 3. tracker fields are proposed, never invented
def test_instructions_never_become_tracker_columns(db):
    clock = Clock(MON.replace(hour=12))
    eng, shown, prof = engine(db, clock)
    db.conn.execute("INSERT INTO memory_fact (text, kind) VALUES ('I am interested in robotics and ML', 'fact')")
    db.conn.commit()
    ln = lane(db, eng, prof)
    out = ln.handle("make me an internship tracker, tweak it acc to my interest and everything yk about me")
    assert "company, role, domain, location, stipend, deadline, link, referral, status" in out
    assert "robotics" in out and "Say \"yes\" to create it" in out
    assert ln.trackers.names() == []  # nothing created before the yes
    assert "stipend" not in ln.handle("drop stipend")
    out = ln.handle("yes")
    assert out.startswith("Made your internship tracker") and "tweak" not in out and "yk" not in out
    assert "stipend" not in ln.trackers.fields("internship") and "referral" in ln.trackers.fields("internship")
    # real field names are used as given
    assert "title, author, rating" in ln.handle("make me a book tracker (title, author, rating)")


# ---------------------------------------------------------------- 4. one storage path, verified writes, typos
def test_tracker_tool_and_fast_lane_share_storage_and_writes_are_verified(db):
    clock = Clock(MON.replace(hour=12))
    eng, shown, prof = engine(db, clock)
    ln = lane(db, eng, prof)
    tools = {t.name: t for t in skill_tools(ln)}
    r = tools["tracker"].func({"action": "add", "name": "internship", "item": "Google SWE intern"})
    assert r["ok"] is False and "no internship tracker" in r["answer"]  # never claims a write that didn't happen
    ln.handle("make me an internship tracker (company, role, deadline)")
    assert ln.handle("dd Google SWE intern, deadline 20 Jan to my intership tracker") == \
        "Added Google SWE intern to your internship tracker (deadline 20 Jan)."  # typos: still the fast lane
    r = tools["tracker"].func({"action": "add", "name": "internship tracker", "item": "Meta ML intern"})
    assert r["ok"] is True and "Meta ML intern" in r["items"]
    shown_text = ln.handle("show my internship tracker")
    assert "Google SWE intern" in shown_text and "Meta ML intern" in shown_text  # the tool wrote where the lane reads


def test_the_agent_guard_covers_tracker_claims():
    from core import agent

    assert any(rx.search("what's in my tracker") and name == "tracker" for rx, name in agent.LIVE_DATA)


# ---------------------------------------------------------------- 5. readable Moodle search answers
def test_extracted_text_is_cleaned():
    assert clean_text("Payo!s and e\ufb03cient \ufb01xed points") == "Payoffs and efficient fixed points"
    out = clean_text("Strategies\n\u21ad Dominant\n\u2022 Mixed")
    assert "\u21ad" not in out and "- Dominant" in out and "- Mixed" in out
    assert needs_spacing("AsetofstrategiesisaNashequilibriumifnoplayercangainbydeviating")
    assert not needs_spacing("A set of strategies is a Nash equilibrium if no player can gain.")
    chars, x = [], 0.0
    for word in ("A", "set", "of", "strategies"):
        for ch in word:
            chars.append((ch, x, 100.0, 6.0, 10.0))
            x += 6.0
        x += 4.0  # the gap between words
    assert spaced_from_bounds(chars) == "A set of strategies"


def test_search_answers_group_by_course_name_with_page_ranges_and_no_duplicates(db):
    db.conn.execute("INSERT INTO course (code, name, data, source) VALUES ('EC100', 'Principles of Economics', '{}', "
                    "'moodle')")
    db.conn.commit()
    same = "A set of strategies is a Nash equilibrium if no player can gain by deviating alone."

    def hit(file, unit, text=same):
        return {"citation": f"{file} {unit} (EC100)", "text": text, "score": 0.9, "doc": 1, "file": file,
                "unit": unit, "course": "EC100", "also": []}
    hits = [hit("Market Design Part 1.pdf", "p.10"), hit("Market Design Part 1.pdf", "p.11", "Best responses " * 10),
            hit("Market Design Part 1.pdf", "p.12", "Mixed strategies " * 10),
            hit("Midterm review sheet.pdf", "p.12", "Review Nash " * 10)]
    hits[0]["also"].append(hit("Market Design Part 3.pdf", "p.10"))
    out = manswers.grouped_answer(db, "Nash equilibrium", hits)
    assert "Principles of Economics (EC100): Market Design Part 1.pdf pp.10–12; Market Design Part 3.pdf p.10; " \
           "Midterm review sheet.pdf p.12." in out
    assert out.count("A set of strategies") == 1 and "open Market Design Part 1.pdf" in out


def test_near_duplicate_passages_are_one_result(db):
    from core.moodle import mirror

    for title, unit in (("Part 1.pdf", "p.10"), ("Part 3.pdf", "p.10")):
        db.conn.execute("INSERT INTO document (kind, title, text, data, source) VALUES ('chunk', ?, ?, ?, 'moodle')",
                        (title, "Nash equilibrium: no player gains by deviating alone.",
                         json.dumps({"unit": unit, "course": "EC100", "doc": 1})))
    db.conn.commit()
    hits = mirror.search(db, None, "Nash equilibrium", k=5)  # keyword scoring (no embedder)
    assert len(hits) == 1 and [x["file"] for x in hits[0]["also"]] == ["Part 3.pdf"]


def test_better_extraction_reindexes_old_files(db):
    from core.moodle import extract, mirror

    db.conn.execute("INSERT INTO document (kind, title, text, data, source) VALUES ('text', 'Week 1 page', "
                    "'Payo!s matter', ?, 'moodle')", (json.dumps({"indexed": True, "course": "EC100"}),))
    db.conn.commit()

    class Emb:
        def embed(self, texts):
            return [[0.1, 0.2] for _ in texts]
    done = mirror.index_step(db, Emb(), budget_s=30)
    assert done["documents"] >= 1  # indexed before the new extraction: read again
    d = json.loads(db.conn.execute("SELECT data FROM document WHERE kind = 'text'").fetchone()["data"])
    assert d["v"] == extract.EXTRACT_V
    assert mirror.index_step(db, Emb(), budget_s=30)["documents"] == 0  # and only once


# ---------------------------------------------------------------- 6. notifications as Robin
@pytest.fixture
def fake_app(tmp_path):
    app = tmp_path / "Robin.app"
    (app / "Contents").mkdir(parents=True)
    (app / "Contents" / "Info.plist").write_bytes((notify.NOTIFIER_DIR / "Info.plist").read_bytes())
    return app


def test_notifications_go_through_robin_app_with_a_private_file(fake_app):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        f = Path(cmd[cmd.index("--file") + 1])
        assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
        assert json.loads(f.read_text()) == {"title": "Robin: Deadline alerts", "body": "Lab-1 due tomorrow"}

    assert notify.notify("Robin: Deadline alerts", "Lab-1 due tomorrow\nmore", run=run, app=fake_app)
    assert calls and calls[0][:5] == ["/usr/bin/open", "-g", "-n", "-a", str(fake_app)]
    assert not any("osascript" in c for c in calls[0]) and "Lab-1" not in " ".join(calls[0])  # text never on argv
    assert not notify.notify("x", "y", run=run, app=fake_app.parent / "missing.app")  # not installed: chat line only


def test_the_notifier_bundle_is_named_robin():
    import plistlib

    with open(notify.NOTIFIER_DIR / "Info.plist", "rb") as f:
        p = plistlib.load(f)
    assert p["CFBundleName"] == p["CFBundleDisplayName"] == "Robin" and p["CFBundleIdentifier"] == notify.BUNDLE_ID
    assert "UNUserNotificationCenter" in (notify.NOTIFIER_DIR / "main.swift").read_text()


@pytest.mark.parametrize("answer, level, words", [
    ("allowed on", "✅", "allowed"), ("denied off", "⚠️", "System Settings → Notifications → Robin"),
    ("not-asked off", "⚠️", "robin setup notifications"), ("allowed off", "⚠️", "alerts are off")])
def test_doctor_says_whether_notifications_are_allowed(fake_app, answer, level, words):
    from core.doctor import OK, WARN

    def run(cmd, **kw):
        Path(cmd[cmd.index("--status") + 1]).write_text(answer)
    row = notify.doctor_row(run=run, app=fake_app)
    assert row[1] == "notifications" and words in row[2] and row[0] == (OK if level == "✅" else WARN)
    assert "isn't installed" in notify.doctor_row(run=run, app=fake_app.parent / "nope.app")[2]


def test_mac_notify_never_uses_osascript():
    import inspect

    from core import skills

    assert "osascript" not in inspect.getsource(skills.mac_notify)


def test_quiet_hours_still_hold_scheduled_notifications(db):
    clock = Clock(MON.replace(hour=3))
    store = TimelineStore(db)
    store.add([Item("email", "inbox:5", MON.isoformat(), "deadline", "Office: form", due="2026-12-14T20:00:00+05:30",
                    confidence=0.9)])
    eng, shown, prof = engine(db, clock)
    eng.tick()
    assert shown == []
    clock.t += timedelta(hours=6)
    eng.tick()
    assert any("Office: form" in x for t, x in shown)
