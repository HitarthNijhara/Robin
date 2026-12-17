"""Step 8: skills + automation. Fake clock, fake notifier, fake Mac tools, the fake Moodle data shapes: nothing real
is read, written, notified or sent. Done when: the morning briefing fires at its time; a fake email "submit by Friday
5 pm" becomes a deadline + a reminder (after "add it")."""

import io
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import yaml
from rich.console import Console

from core.awareness import rules
from core.awareness.store import Item, TimelineStore
from core.profile import Profile
from core.skills import SkillEngine, SkillError, load_all, user_dir, validate
from core.skills.chat import SkillsLane, find_skill
from core.tools.base import Tool, params

IST = ZoneInfo("Asia/Kolkata")
MON = datetime(2026, 12, 14, 6, 0, tzinfo=IST)  # Monday


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def engine(db, clock, profile=None, call=None, has=None):
    shown = []
    prof = {"p": profile or Profile(full_name="Sam Test", nickname="Sammy", address="nickname")}
    eng = SkillEngine(db, lambda: prof["p"], clock, call=call, has=has, notifier=lambda t, x: shown.append((t, x)))
    return eng, shown, prof


def lane(db, eng, prof, executor=None, answers=()):
    it = iter(answers)
    return SkillsLane(eng, db, lambda: prof["p"], lambda p: prof.__setitem__("p", p), executor,
                      lambda q: next(it, ""))


# ---------------------------------------------------------------- files + validation
def test_built_in_skills_are_valid_and_attendance_guard_is_off():
    skills = {s.name: s for s in load_all()}
    assert set(skills) == {"morning-briefing", "deadline-alerts", "attendance-guard", "unanswered-email-followup",
                           "inbox-to-tracker", "new-moodle-material", "grade-posted"}
    assert not skills["attendance-guard"].enabled and skills["morning-briefing"].trigger == {"daily": "08:30"}


@pytest.mark.parametrize("bad, why", [
    ({"name": "x-y", "trigger": {"daily": "25:00"}, "uses": ["briefing"]}, "time"),
    ({"name": "x-y", "trigger": {"daily": "08:00", "every": "2h"}, "uses": ["briefing"]}, "exactly one"),
    ({"name": "x-y", "trigger": {"daily": "08:00"}, "uses": ["send_email"]}, "uses must be"),
    ({"name": "x-y", "trigger": {"daily": "08:00"}, "uses": ["briefing"], "then": ["send"]}, "then must be"),
    ({"name": "x-y", "trigger": {"daily": "08:00"}, "uses": ["briefing"], "run": "rm -rf"}, "unknown keys"),
    ({"name": "X Y", "trigger": {"daily": "08:00"}, "uses": ["briefing"]}, "lowercase"),
])
def test_the_validator_refuses_bad_skills(bad, why):
    with pytest.raises(SkillError, match=why):
        validate(bad)


# ---------------------------------------------------------------- the scheduler: time, catch-up, quiet hours
def test_the_briefing_fires_at_its_time_once_a_day(db):
    clock = Clock(MON.replace(hour=8, minute=29))
    eng, shown, _ = engine(db, clock)
    assert eng.tick() == [] or all(n != "morning-briefing" for n, _ in eng.tick())
    clock.t = MON.replace(hour=8, minute=30)
    fired = [n for n, _ in eng.tick()]
    assert "morning-briefing" in fired and shown[-1][0] == "Morning briefing"
    clock.t = MON.replace(hour=9)
    assert "morning-briefing" not in [n for n, _ in eng.tick()]  # once a day
    clock.t = MON.replace(hour=8, minute=31) + timedelta(days=1)
    assert "morning-briefing" in [n for n, _ in eng.tick()]


def test_a_missed_briefing_catches_up_only_within_3_hours(db):
    clock = Clock(MON.replace(hour=10))  # Robin opened at 10:00 (1.5 h late): still useful
    eng, shown, _ = engine(db, clock)
    assert "morning-briefing" in [n for n, _ in eng.tick()]
    clock.t = MON.replace(hour=15) + timedelta(days=1)  # opened at 15:00 the next day: no stale "good morning"
    assert "morning-briefing" not in [n for n, _ in eng.tick()]
    clock.t = MON.replace(hour=16) + timedelta(days=1)
    assert "morning-briefing" not in [n for n, _ in eng.tick()]  # and it doesn't come back later that day


def test_quiet_hours_hold_everything_for_the_next_briefing(db):
    store = TimelineStore(db)
    clock = Clock(MON.replace(hour=2))  # inside the default quiet hours 01:00-08:00
    store.add([Item("email", "inbox:1", MON.isoformat(), "deadline", "Office: fee form", due="2026-12-14T23:00:00+05:30",
                    confidence=0.9)])
    eng, shown, _ = engine(db, clock)
    eng.tick()
    assert shown == [] and eng.held() and "fee form" in eng.held()[0]
    clock.t = MON.replace(hour=8, minute=30)
    eng.tick()
    briefing = next(x for t, x in shown if t == "Morning briefing")
    assert "While it was quiet:" in briefing and "fee form" in briefing and eng.held() == []


def test_deadline_alerts_recheck_current_data_and_never_replay(db):
    store = TimelineStore(db)
    clock = Clock(MON.replace(hour=10))
    store.add([Item("moodle", "moodle:assign:1", MON.isoformat(), "deadline", "Lab-1: Pointers, not submitted yet",
                    thread_name="CS101", due="2026-12-15T09:00:00+05:30", confidence=1.0)])
    eng, shown, _ = engine(db, clock)
    eng.tick()
    alerts = [x for t, x in shown if t == "Deadline alerts"]
    assert len(alerts) == 1 and "Lab-1" in alerts[0]
    clock.t += timedelta(hours=2)
    eng.tick()
    assert len([x for t, x in shown if t == "Deadline alerts"]) == 1  # the same deadline isn't repeated
    store.mark_done([store.items(source="moodle")[0].id])  # submitted since: never alerted again
    clock.t += timedelta(hours=2)
    eng.tick()
    assert len([x for t, x in shown if t == "Deadline alerts"]) == 1


# ---------------------------------------------------------------- inbox-to-tracker (done when)
def test_a_fake_email_submit_by_friday_5pm_becomes_a_deadline_and_a_reminder(db):
    from core.tools.executor import ToolExecutor
    from core.tools.registry import ToolRegistry

    made = []
    reg = ToolRegistry([
        Tool("reminder_create", "x", params({"title": {"type": "string"}, "when": {"type": "string"}}),
             "private_write", lambda a: made.append(("reminder", a)) or {"status": "created", "list": "Robin Test"},
             sandboxed=True),  # like the real Mac module: dry run writes go to "Robin Test"
        Tool("calendar_create_event", "x", params({"title": {"type": "string"}, "when": {"type": "string"}}),
             "private_write", lambda a: made.append(("event", a)) or {"status": "created", "calendar": "Robin Test"},
             sandboxed=True)])
    asked = []
    ex = ToolExecutor(reg, db, dry_run=True, confirm=lambda action, *rest: asked.append(action) or True)
    clock = Clock(MON.replace(hour=12))
    eng, shown, prof = engine(db, clock)
    eng.tick()  # baseline: what already exists never becomes a proposal
    store = TimelineStore(db)
    found = rules.classify("Please submit by Friday 5 pm on Moodle.", sender="Prof. Placeholder", from_me=False,
                           sent=clock.t, subject="Lab report", trusted=True, source="email")
    store.add([Item("email", "inbox:77", clock.t.isoformat(), f.type, f.summary, due=f.due, confidence=f.confidence)
               for f in found])
    clock.t += timedelta(minutes=1)
    eng.tick()
    prop = next(x for t, x in shown if t == "Inbox to tracker")
    assert "New deadline from email" in prop and "Fri 18 Dec" in prop and "add it" in prop
    out = lane(db, eng, prof, ex).handle("add it")
    assert out.startswith("Saved:") and "reminder saved" in out
    row = db.conn.execute("SELECT * FROM deadline WHERE source = 'robin'").fetchone()
    assert row and row["due_at"].startswith("2026-12-18T17:00")
    assert made and made[0][0] == "reminder" and made[0][1]["when"].startswith("2026-12-18T17:00")
    assert asked  # outside content triggered it: the yes/no gate ran (never written silently)
    assert eng.proposals() == []


# ---------------------------------------------------------------- Moodle skills
def test_new_moodle_material_is_one_batched_notification_and_grades_are_announced(db):
    store = TimelineStore(db)
    clock = Clock(MON.replace(hour=12))
    eng, shown, _ = engine(db, clock)
    db.conn.execute("INSERT INTO grade (course_id, item, score, max_score, data, source) VALUES (NULL, 'Lab-0', 18, "
                    "20, ?, 'moodle')", (json.dumps({"course": "CS101"}),))
    eng.tick()  # baseline: nothing old is announced
    assert not [x for t, x in shown if t in ("New Moodle material", "Grade posted")]
    store.add([Item("moodle", "moodle:file:1", clock.t.isoformat(), "announcement", "New in CS101: Lecture 4.pdf",
                    thread_name="CS101", confidence=0.8),
               Item("moodle", "moodle:file:2", clock.t.isoformat(), "announcement", "New in CS101: Lecture 5.pdf",
                    thread_name="CS101", confidence=0.8),
               Item("moodle", "moodle:news:1", clock.t.isoformat(), "announcement", "Prof: Quiz moved to Friday",
                    thread_name="CS101", confidence=0.8)])
    db.conn.execute("INSERT INTO grade (course_id, item, score, max_score, data, source) VALUES (NULL, 'Mid-sem', 24, "
                    "30, ?, 'moodle')", (json.dumps({"course": "CS101", "feedback": "Revise recursion."}),))
    db.conn.commit()
    clock.t += timedelta(minutes=1)
    eng.tick()
    material = [x for t, x in shown if t == "New Moodle material"]
    assert len(material) == 1 and "2 new files" in material[0] and "Quiz moved to Friday" in material[0]
    grade = [x for t, x in shown if t == "Grade posted"]
    assert grade == ['New grade in CS101: Mid-sem 24/30 (80%). Feedback: "Revise recursion.".']


def test_unanswered_email_followup_uses_the_mail_tool(db):
    clock = Clock(MON.replace(hour=18))
    old = (clock.t - timedelta(days=3)).isoformat()
    eng, shown, _ = engine(db, clock, call=lambda n, **a: {"emails": [{"from_name": "Prof. Placeholder", "date": old},
                                                                      {"from_name": "Alex TA", "date": clock.t.isoformat()}]},
                           has=lambda n: n == "messages_replies")
    eng.tick()
    assert any("1 email waiting on your reply for over 2 days (Prof. Placeholder)" in x for t, x in shown)


# ---------------------------------------------------------------- by chat (no YAML editing)
def test_everything_is_done_by_chat(db):
    clock = Clock(MON.replace(hour=12))
    eng, shown, prof = engine(db, clock)
    ln = lane(db, eng, prof)
    out = ln.handle("what skills do I have?")
    assert "Morning briefing: on" in out and "Attendance guard: off" in out and "Quiet hours: 01:00-08:00" in out
    assert ln.handle("turn on attendance guard").startswith("Attendance guard is on")
    assert ln.handle("turn off grade posted alerts") == "Grade posted is off."
    assert ln.handle("move my briefing to 8") == "Morning briefing now runs every day at 08:00."
    saved = yaml.safe_load((user_dir() / "morning-briefing.yaml").read_text())
    assert saved["trigger"] == {"daily": "08:00"}
    from core.skills import BUILTIN_DIR

    assert "08:30" in (BUILTIN_DIR / "morning-briefing.yaml").read_text()  # the built-in file is never edited
    assert ln.handle("quiet hours 1 to 9").startswith("Quiet hours are now 01:00-09:00")
    assert prof["p"].quiet_start == "01:00" and prof["p"].quiet_end == "09:00"
    assert "inside your quiet hours" in ln.handle("move my briefing to 7")
    assert ln.handle("turn off focus") is None  # not a skill: the Mac lane handles it


def test_manual_attendance_feeds_the_guard_and_no_data_means_no_nagging(db):
    clock = Clock(MON.replace(hour=20))
    eng, shown, prof = engine(db, clock)
    lane(db, eng, prof).handle("turn on attendance guard")
    eng.tick()
    assert not [x for t, x in shown if t == "Attendance guard"]  # no numbers yet: silent
    eng.save_attendance("CS101", 20, 26)  # 76.9 %: can't miss any more
    clock.t += timedelta(days=1)
    eng.tick()
    assert [x for t, x in shown if t == "Attendance guard"] == ["CS101 is at 77%: you can miss only 0 more."]


def test_trackers_by_chat_with_a_strict_yes_to_remove(db):
    clock = Clock(MON.replace(hour=12))
    eng, shown, prof = engine(db, clock)
    ln = lane(db, eng, prof, answers=["y", "yes"])
    assert "company, role, deadline, status" in ln.handle("make me an internship tracker (company, role, deadline)")
    assert ln.handle("add Google SWE intern, deadline 20 Jan to my internship tracker") == \
        "Added Google SWE intern to your internship tracker (deadline 20 Jan)."
    assert ln.handle("mark Google applied in my internship tracker") == "Google SWE intern is now applied."
    out = ln.handle("show my internship tracker")
    assert "Google SWE intern · applied · deadline 20 Jan" in out
    assert ln.handle("show my trackers") == "Your trackers: internship."
    assert ln.handle("remove Google from my internship tracker") == "Removed Google SWE intern."  # "y" re-asked
    assert "empty" in ln.handle("show my internship tracker")
    rows = db.conn.execute("SELECT COUNT(*) FROM task WHERE source = 'tracker'").fetchone()[0]
    assert rows == 0


def test_robin_skills_says_it_needs_robin_running(settings, db):
    from core.cli import cmd_skills

    buf = io.StringIO()
    cmd_skills(Console(file=buf, width=200, color_system=None), settings, Profile(), [])
    out = buf.getvalue()
    assert "need Robin running" in out and "Step 14" in out and "Morning briefing: on" in out


def test_an_idle_tick_writes_nothing(db):
    clock = Clock(MON.replace(hour=12))
    eng, shown, _ = engine(db, clock)
    eng.tick()
    before = db.conn.total_changes
    clock.t += timedelta(seconds=30)
    eng.tick()
    assert db.conn.total_changes == before
