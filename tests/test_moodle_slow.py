"""Bug after 4b21d79: on a real (slower) Moodle, the whole Step 7.5 snapshot ran past the 60 s module-call limit, so
sync said "Not read: moodle (TimeoutError)" and the mirror never planned. Now the quick part runs within a budget and
saves what it got; the heavy part is planned course by course by the mirror (no sync needed, resumable); slow calls
are reported. A FAKE slow Moodle on a fake clock (no real waiting). Never a real Moodle."""

import sys
from pathlib import Path

from core import paths
from core.moodle import mirror, store as mstore
from core.net import guarded_client
from tests.test_moodle import BASE, CAL_URL, HOST, NOW

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "modules" / "moodle"))

from moodle_fake import FakeClock, FakeMoodle  # noqa: E402
from moodle_ops import MoodleOps  # noqa: E402


def slow_setup(delays):
    clk = FakeClock()
    fake = FakeMoodle(now=NOW, clock=clk, delays=delays)
    ops = MoodleOps(BASE, fake.token, CAL_URL, guarded_client([HOST], transport=fake.transport()), pause=0.5,
                    sleep=clk.sleep, clock=clk, files_dir=paths.subdir("moodle") / "files")

    def call(name, **a):
        return {"moodle_snapshot": ops.snapshot, "moodle_courses": ops.courses, "moodle_contents": ops.contents,
                "moodle_download": ops.download}[name](**a)
    return clk, fake, ops, call


def test_the_quick_sync_stays_within_its_budget_and_saves_what_it_got(db):
    clk, fake, ops, call = slow_setup({"*": 3.0})
    t0 = clk()
    snap = ops.snapshot(budget_s=12)
    assert clk() - t0 <= 12 + 3.5 + 0.5  # the budget, plus at most the one request already under way
    assert snap["incomplete"] and snap["mode"] == "token" and len(snap["courses"]) == 4
    counts = mstore.save(db, snap, NOW)
    assert counts["continuing"] and counts["courses"] == 4  # partial: saved, the rest continues in background
    assert "core_course_get_contents" not in fake.calls  # the heavy part never runs in a sync


def test_a_partial_status_check_keeps_the_statuses_known_before(db):
    clk, fake, ops, call = slow_setup({"*": 0.2})
    mstore.save(db, ops.snapshot(budget_s=60), NOW)
    assert db.conn.execute("SELECT status FROM deadline WHERE title = 'Lab-0: Hello World'").fetchone()[0] == \
        "submitted"
    fake.delays = {"*": 4.0}
    snap = ops.snapshot(budget_s=6)  # too slow to re-check every status this time
    assert "submission status" in snap["incomplete"] or "grades" in snap["incomplete"]
    mstore.save(db, snap, NOW)
    assert db.conn.execute("SELECT status FROM deadline WHERE title = 'Lab-0: Hello World'").fetchone()[0] == \
        "submitted"  # never downgraded to "unknown"


def test_the_mirror_plans_without_a_sync_resumes_and_completes(db):
    clk, fake, ops, call = slow_setup({"*": 1.0, "core_course_get_contents": 8.0})
    seen = []
    r = mirror.plan_step(db, call, budget_s=25, clock=clk, on_course=lambda *x: seen.append(x[0]))
    assert r["planned"] >= 1 and r["left"] >= 1 and not r["stopped"]  # stopped by the budget, part done
    first = list(seen)
    r = mirror.plan_step(db, call, budget_s=600, clock=clk, on_course=lambda *x: seen.append(x[0]))
    assert r["left"] == 0 and set(seen) == {"CS101", "BIO110", "ECO101", "OCE100"}
    assert len(seen) == 4 and seen[:len(first)] == first  # resumed: no course planned twice
    assert mirror.progress(db)["files"] > 0
    while mirror.download_step(db, call, budget_s=600).get("left"):
        pass
    p = mirror.progress(db)
    assert p["pending"] == 0 and p["downloaded"] > 0 and p["planned_courses"] == 4
    lines = "\n".join(mirror.check(db))
    assert "courses planned for the mirror: 4/4" in lines
    assert "slow web-service calls (slowest): core_course_get_contents" in lines


def test_a_crash_mid_mirror_resumes_where_it_stopped(db):
    clk, fake, ops, call = slow_setup({"*": 0.5})
    boom = {"n": 0}

    def flaky(name, **a):
        if name == "moodle_contents":
            boom["n"] += 1
            if boom["n"] == 3:
                raise RuntimeError("crash")  # e.g. Robin closed / the Mac slept
        return call(name, **a)
    try:
        mirror.plan_step(db, flaky, budget_s=600, clock=clk)
    except RuntimeError:
        pass
    planned_before = mirror.progress(db)["planned_courses"]
    assert planned_before == 2
    r = mirror.plan_step(db, call, budget_s=600, clock=clk)
    assert r["planned"] == 2 and r["left"] == 0
