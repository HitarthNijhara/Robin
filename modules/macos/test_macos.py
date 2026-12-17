"""modules/macos tests: fakes only (no EventKit, no AppleScript, no real calendar, apps or files).

Ops-level tests use the fake backend/runner directly; the MCP-level tests start the real server process with
ROBIN_MACOS_FAKE (set for every test session in the root conftest.py).
"""

import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

from mac_calendar import TEST_NAME, CalendarOps, Policy  # noqa: E402
from mac_errors import OpsError  # noqa: E402
from mac_fakes import FakeApps, FakeCalendarBackend, FakeRunner  # noqa: E402
from mac_files import FileOps  # noqa: E402
from mac_system import SystemOps  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 15, 14, 10, tzinfo=IST)  # Tuesday 2:10 PM


def ops(dry_run=True, **policy):
    b = FakeCalendarBackend()
    return CalendarOps(b, Policy(dry_run=dry_run, **policy), lambda: NOW), b


# ---------------------------------------------------------------- calendar + dev sandbox


def test_dev_writes_only_go_to_robin_test():
    cal, b = ops()
    r = cal.create_event("Study session", "tomorrow at 5")
    assert r["status"] == "created" and r["calendar"] == TEST_NAME
    ev = b.events(NOW, NOW + timedelta(days=2))[0]
    assert ev["calendar"] == TEST_NAME and ev["start"] == datetime(2026, 12, 16, 17, 0, tzinfo=IST)
    assert "5 PM" in r["assumed"]  # ambiguous "5" → stated
    rem = cal.create_reminder("Leave for study", "30 minutes before tomorrow at 5 pm")
    assert rem["list"] == TEST_NAME and b.reminders()[0]["due"] == datetime(2026, 12, 16, 16, 30, tzinfo=IST)
    # nothing was written anywhere else
    assert {v["calendar"] if v["type"] == "event" else v["list"] for v in b.items.values()} == {TEST_NAME}


def test_dev_mode_never_edits_or_deletes_real_calendars():
    cal, b = ops()
    b.add_event("University", "Physics lecture", NOW + timedelta(days=1), NOW + timedelta(days=1, hours=1))
    with pytest.raises(OpsError, match="Robin Test"):
        cal.delete_event("physics lecture")
    with pytest.raises(OpsError, match="Robin Test"):
        cal.edit_event("physics lecture", new_when="tomorrow at 6")
    assert len(b.events(NOW, NOW + timedelta(days=3))) == 1


def test_with_dry_run_off_writes_go_to_the_chosen_calendar():
    cal, b = ops(dry_run=False, calendar="Home", reminder_list="Reminders")
    assert cal.create_event("Dinner", "tomorrow at 8")["calendar"] == "Home"
    assert cal.create_reminder("Bins", "tomorrow at 8")["list"] == "Reminders"
    cal2, _ = ops(dry_run=False)
    with pytest.raises(OpsError, match="setup mac"):
        cal2.create_event("Dinner", "tomorrow at 8")


def test_clash_is_detected_before_creating():
    cal, b = ops()
    b.add_event("University", "Lab", datetime(2026, 12, 16, 16, 30, tzinfo=IST), datetime(2026, 12, 16, 18, tzinfo=IST))
    r = cal.create_event("Study session", "tomorrow at 5")
    assert r["status"] == "clash" and r["clashes"][0]["title"] == "Lab"
    assert len(b.events(NOW, NOW + timedelta(days=2))) == 1  # nothing added
    r = cal.create_event("Study session", "tomorrow at 5", allow_clash=True)
    assert r["status"] == "created" and r["overlaps"]


def test_free_slots():
    cal, b = ops()
    b.add_event("University", "Lab", datetime(2026, 12, 17, 13, tzinfo=IST), datetime(2026, 12, 17, 14, tzinfo=IST))
    r = cal.free_slots("thursday afternoon")
    assert r["free"] and r["slots"] == ["Thu 17 Dec 12:00 PM–1:00 PM", "Thu 17 Dec 2:00 PM–5:00 PM"]
    b.add_event("University", "Seminar", datetime(2026, 12, 17, 12, tzinfo=IST), datetime(2026, 12, 17, 17, tzinfo=IST))
    assert cal.free_slots("thursday afternoon")["free"] is False


def test_list_and_next():
    cal, b = ops()
    b.add_event("Home", "Dentist", datetime(2026, 12, 15, 16, tzinfo=IST), datetime(2026, 12, 15, 17, tzinfo=IST))
    b.add_event("University", "Lecture", datetime(2026, 12, 17, 10, tzinfo=IST), datetime(2026, 12, 17, 11, tzinfo=IST))
    assert cal.list_events("today")["count"] == 1
    assert cal.list_events("this week")["count"] == 2
    assert cal.list_events("next")["events"][0]["title"] == "Dentist"


def test_reminders_list_complete_and_ambiguity():
    cal, b = ops()
    cal.create_reminder("Call the bank", "at 4pm")
    cal.create_reminder("Call mom", "tomorrow at 6")
    assert cal.list_reminders("today")["count"] == 1
    assert cal.complete_reminder("call")["status"] == "choose"  # two match: ask which
    assert cal.complete_reminder("bank")["status"] == "completed"
    assert cal.list_reminders("all")["count"] == 1


def test_no_permission_gives_a_plain_fix():
    b = FakeCalendarBackend(access="not_determined")
    cal = CalendarOps(b, Policy(), lambda: NOW)
    with pytest.raises(OpsError, match="robin setup mac"):
        cal.list_events("today")


# ---------------------------------------------------------------- system + apps


def sysops(tmp_path, runner_replies=None):
    replies = {("osascript", "-e", "get volume settings"): "output volume:50, output muted:false",
               ("shortcuts", "list"): "Robin Focus On\nRobin Focus Off"}
    replies.update(runner_replies or {})
    runner = FakeRunner(replies)
    (tmp_path / "Projects" / "robin").mkdir(parents=True)
    (tmp_path / "Projects" / "notes-app").mkdir()
    (tmp_path / "Downloads").mkdir()
    return SystemOps(runner, FakeApps(), home=tmp_path, now=lambda: NOW), runner


def test_volume_and_undo_recipe(tmp_path):
    s, run = sysops(tmp_path)
    r = s.volume_set("set", 30)
    assert r["volume"] == 30 and r["undo"]["args"] == {"op": "set_volume", "level": 50, "muted": False}
    assert run.calls[-1] == ["osascript", "-e", "set volume output volume 30 without output muted"]
    assert s.volume_set("up")["volume"] == 60 and s.volume_set("set", 150)["volume"] == 100


def test_focus_needs_the_shortcuts(tmp_path):
    s, run = sysops(tmp_path)
    assert s.focus_set(True)["focus"] == "on" and run.calls[-1] == ["shortcuts", "run", "Robin Focus On"]
    s2, _ = sysops(tmp_path / "x", {("shortcuts", "list"): "Something else"})
    with pytest.raises(OpsError, match="README"):
        s2.focus_set(True)


def test_open_app_fuzzy_and_undo_only_if_robin_launched_it(tmp_path):
    s, run = sysops(tmp_path)
    r = s.app_open("spotfy")
    assert r["app"] == "Spotify" and run.calls[-1][:2] == ["open", "-a"] and r["undo"]["args"]["op"] == "quit_app"
    assert "undo" not in s.app_open("safari")  # already running: undo must not close it
    assert s.app_open("vs code")["app"] == "Visual Studio Code"
    with pytest.raises(OpsError):
        s.app_open("no such app at all")


def test_quit_preview_warns_about_unsaved_work(tmp_path):
    s, _ = sysops(tmp_path)
    assert "unsaved" in s.describe_quit("safari")
    assert s.app_quit("safari")["status"] == "ok" and s.apps.quit_calls == ["Safari"]


def test_vscode_project_fuzzy(tmp_path):
    s, run = sysops(tmp_path)
    assert s.vscode_open("robin")["project"] == "robin"
    assert run.calls[-1] == ["code", str(tmp_path / "Projects" / "robin")]
    assert s.vscode_open("notes")["project"] == "notes-app"
    with pytest.raises(OpsError):
        s.vscode_open("zzzz")


def test_folder_open_never_library_or_hidden(tmp_path):
    s, run = sysops(tmp_path)
    (tmp_path / "Library").mkdir()
    (tmp_path / ".ssh").mkdir()
    assert s.folder_open("downloads")["opened"] == "~/Downloads"
    for bad in (str(tmp_path / "Library"), str(tmp_path / ".ssh")):
        with pytest.raises(OpsError):
            s.folder_open(bad)


def test_screenshot_saved_on_desktop_and_undo_moves_to_trash(tmp_path):
    (tmp_path / "Desktop").mkdir()

    class ShotRunner(FakeRunner):
        def __call__(self, args, timeout=20):
            if args[0] == "screencapture":
                Path(args[-1]).write_bytes(b"png")
            return super().__call__(args, timeout)

    s = SystemOps(ShotRunner(), FakeApps(), home=tmp_path, now=lambda: NOW)
    r = s.screenshot()
    path = Path(r["undo"]["args"]["path"])
    assert path.parent == tmp_path / "Desktop" and path.exists()
    s.apps.trash(str(path))
    assert not path.exists() and (path.parent / ".FakeTrash" / path.name).exists()  # moved, not deleted


# ---------------------------------------------------------------- files


def make_files(tmp_path):
    for rel in ["Documents/Resume 2026.pdf", "Documents/resume-notes.docx", "Library/Caches/resume.pdf",
                ".hidden/resume.pdf", "Downloads/Old Resume.pdf"]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("fake")
    listing = "\n".join(str(tmp_path / rel) for rel in [
        "Documents/Resume 2026.pdf", "Documents/resume-notes.docx", "Library/Caches/resume.pdf", ".hidden/resume.pdf",
        "Downloads/Old Resume.pdf", "/etc/resume.pdf"])
    runner = FakeRunner({("mdfind",): listing})
    return FileOps(runner, home=tmp_path), runner


def test_spotlight_excludes_library_hidden_and_outside_home(tmp_path):
    f, run = make_files(tmp_path)
    r = f.search("my resume pdf")
    paths = [x["path"] for x in r["files"]]
    assert set(paths) == {"~/Documents/Resume 2026.pdf", "~/Downloads/Old Resume.pdf"}
    assert run.calls[-1][:3] == ["mdfind", "-onlyin", str(tmp_path)]
    assert all("Library" not in p and "/." not in p for p in paths)


def test_move_and_rename_never_overwrite_never_delete(tmp_path):
    f, _ = make_files(tmp_path)
    (tmp_path / "Documents" / "College").mkdir()
    before = {p.name for p in tmp_path.rglob("*") if p.is_file()}
    assert f.move("~/Documents/Resume 2026.pdf", "~/Documents/College")["to"] == "~/Documents/College/Resume 2026.pdf"
    assert f.move("~/Documents/College/Resume 2026.pdf", "CV.pdf")["to"] == "~/Documents/College/CV.pdf"
    with pytest.raises(OpsError, match="never overwrite"):
        f.move("~/Downloads/Old Resume.pdf", "~/Documents/College/CV.pdf")
    with pytest.raises(OpsError):
        f.move("~/Library/Caches/resume.pdf", "~/Documents")
    after = {p.name for p in tmp_path.rglob("*") if p.is_file()}
    assert len(after) == len(before)  # every file still exists somewhere


def test_no_file_delete_anywhere_in_the_module():
    src = "\n".join(p.read_text() for p in HERE.glob("mac_*.py") if p.name != "mac_fakes.py")
    src += (HERE / "server.py").read_text()
    for forbidden in ("os.remove", "os.unlink", ".unlink(", "shutil.rmtree", "rmdir(", "removeItemAtPath"):
        assert forbidden not in src
    tools = (HERE / "manifest.toml").read_text()
    assert "file_delete" not in tools and "trash" not in tools.lower()


# ---------------------------------------------------------------- through the real MCP server (fakes inside)


@pytest.fixture(scope="module")
def mac_tools(tmp_path_factory):
    from core.tools.mcp_modules import load_module

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("ROBIN_HOME", str(tmp_path_factory.mktemp("RobinHomeMac")))
        yield {t.name: t for t in load_module(HERE, force=True)}


def test_manifest_levels(mac_tools):
    kinds = {n: t.kind for n, t in mac_tools.items()}
    assert kinds["calendar_list"] == "read" and kinds["calendar_create_event"] == "private_write"
    assert kinds["calendar_delete_event"] == kinds["app_quit"] == kinds["file_move"] == "dangerous"
    assert kinds["volume_set"] == kinds["app_open"] == "private_write"
    assert mac_tools["macos_undo"].hidden and mac_tools["macos_preview"].hidden
    assert mac_tools["calendar_delete_event"].sandboxed and not mac_tools["file_move"].sandboxed


def test_module_errors_reach_the_user_in_plain_words(mac_tools):
    from core.tools.base import ToolError

    with pytest.raises(ToolError) as e:
        mac_tools["app_open"].func({"name": "no such app at all"})
    assert str(e.value) == "I couldn't find an app called 'no such app at all' on this Mac"


# ---------------------------------------------------------------- Step 5 carry-over: alerts on new events
def test_new_events_get_the_default_alert_so_the_phone_notifies():
    cal, b = ops()
    cal.create_event("Study session", "tomorrow at 5")
    ev = next(v for v in b.items.values() if v["type"] == "event")
    assert ev["alert_minutes"] == 30  # default: Google calendars sync it, so the Android phone notifies
    cal.create_event("Gym", "tomorrow at 8", alert_minutes=10)
    cal.create_event("Nap", "tomorrow at 2", alert_minutes=-1)  # "no alert"
    alerts = {v["title"]: v["alert_minutes"] for v in b.items.values() if v["type"] == "event"}
    assert alerts["Gym"] == 10 and alerts["Nap"] is None
    cal2, b2 = ops(alert_minutes=None)  # alerts turned off in setup
    cal2.create_event("Lunch", "tomorrow at 1")
    assert next(v for v in b2.items.values() if v["type"] == "event")["alert_minutes"] is None
