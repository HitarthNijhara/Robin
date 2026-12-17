"""Step 4: action levels end to end (chat → agent → executor → real MCP server process with fakes inside),
undo, previews, dev sandbox, tool groups, fast lane, filler trimming, "who are you", setup + doctor."""

from pathlib import Path

import pytest

from core import fastlane, persona
from core.actions.send_guard import OutgoingAction, build_preview, exfiltration_check
from core.cli import Chat
from core.llm import Brain
from core.profile import Profile
from core.tools.base import Tool, params
from core.tools.builtin import builtin_tools
from core.tools.executor import UNDO_NOTE, ToolExecutor
from core.tools.registry import ToolRegistry
from tests.conftest import FakeIO, ScriptedClient, make_memory

MAC = Path(__file__).resolve().parent.parent / "modules" / "macos"


@pytest.fixture(scope="module")
def mac_tools(tmp_path_factory):
    from core.tools.mcp_modules import load_module

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("ROBIN_HOME", str(tmp_path_factory.mktemp("RobinHomeLevels")))
        mp.setenv("ROBIN_DRY_RUN", "1")
        yield list(load_module(MAC, force=True))


def _chat(settings, db, profile, console, mac_tools, steps=(), answers=()):
    con, buf = console
    it = iter(answers)
    asked = []

    def ask(q):
        asked.append(q)
        return next(it)

    reg = ToolRegistry(builtin_tools(db, make_memory(db)) + mac_tools)
    client = ScriptedClient(list(steps))
    chat = Chat(settings, profile, Brain(settings, client=client), con, db=db, registry=reg, ask=ask)
    return chat, buf, client, asked


def _titles(chat, tool, key, **args):
    r = chat.registry.get(tool).func(args)
    return [x["title"] for x in r[key]]


# ---------------------------------------------------------------- private writes + undo


def test_private_writes_run_at_once_and_undo_reverses_both(settings, db, profile, console, mac_tools):
    steps = [[("calendar_create_event", {"title": "Levels study A", "when": "tomorrow at 5"}),
              ("reminder_create", {"title": "Levels study A soon", "when": "30 minutes before tomorrow at 5 pm"})]]
    chat, buf, _, asked = _chat(settings, db, profile, console, mac_tools, steps)
    chat.handle("add a study session tomorrow at 5 and remind me 30 minutes before")
    out = buf.getvalue()
    assert asked == []  # private writes never ask
    # confirmed from the REAL results (no second model call), stating the time it took "5" as
    from datetime import timedelta

    from core.when import now_local

    tomorrow = now_local() + timedelta(days=1)  # the test must not depend on the day it runs
    short = f"{tomorrow.strftime('%a')} {tomorrow.day} {tomorrow.strftime('%b')}"
    long = f"{tomorrow.strftime('%A')} {tomorrow.day} {tomorrow.strftime('%B')}"
    assert UNDO_NOTE in out and f"Added: Levels study A, {short} 5:00 PM–6:00 PM" in out
    assert f"Reminder set: Levels study A soon, {long} at 4:30 PM" in out
    assert "Levels study A" in _titles(chat, "calendar_list", "events", range="tomorrow")
    assert "Levels study A soon" in _titles(chat, "reminder_list", "reminders", which="all")
    assert {r["status"] for r in db.recent_actions(2)} == {"ok"}

    chat.handle("undo that")
    assert "Undone: the reminder 'Levels study A soon' and the event 'Levels study A'" in buf.getvalue()
    assert "Levels study A" not in _titles(chat, "calendar_list", "events", range="tomorrow")
    assert "Levels study A soon" not in _titles(chat, "reminder_list", "reminders", which="all")
    assert db.recent_actions(1)[0]["tool"].startswith("undo:")
    chat.handle("undo that")
    assert "nothing for me to undo" in buf.getvalue()


def test_undo_reverses_only_the_last_turn(settings, db, profile, console, mac_tools):
    steps = [[("calendar_create_event", {"title": "Levels keep B", "when": "tomorrow at 7 pm"})],
             [("calendar_create_event", {"title": "Levels drop B", "when": "tomorrow at 9 pm"})]]
    chat, _, _, _ = _chat(settings, db, profile, console, mac_tools, steps)
    chat.handle("put Levels keep B tomorrow at 7 pm on my calendar")
    chat.handle("and add Levels drop B tomorrow at 9 pm")
    chat.handle("undo")
    titles = _titles(chat, "calendar_list", "events", range="tomorrow")
    assert "Levels keep B" in titles and "Levels drop B" not in titles


def test_fast_lane_volume_is_instant_with_undo(settings, db, profile, console, mac_tools):
    chat, buf, client, asked = _chat(settings, db, profile, console, mac_tools)
    chat.handle("volume to 30")
    assert client.calls == [] and asked == []
    assert "Volume at 30 percent." in buf.getvalue() and UNDO_NOTE in buf.getvalue()
    assert db.recent_actions(1)[0]["brain"] == "fastlane"
    chat.handle("undo that")
    assert "Undone: the volume change" in buf.getvalue()


# ---------------------------------------------------------------- dangerous: preview + yes


def test_delete_event_shows_preview_and_no_keeps_it(settings, db, profile, console, mac_tools):
    steps = [[("calendar_create_event", {"title": "Levels del C", "when": "tomorrow at 3 pm"})],
             [("calendar_delete_event", {"event": "Levels del C"})], "Kept it."]
    chat, buf, _, asked = _chat(settings, db, profile, console, mac_tools, steps, answers=["no"])
    chat.handle("add Levels del C tomorrow at 3 pm")
    chat.handle("delete Levels del C")
    out = buf.getvalue()
    assert "Robin wants to act" in out and "Delete the event 'Levels del C'" in out and "Robin Test" in out
    assert len(asked) == 1 and "Levels del C" in _titles(chat, "calendar_list", "events", range="tomorrow")
    assert db.recent_actions(1)[0]["status"] == "denied"


def test_delete_after_yes_works_in_the_sandbox_even_in_dry_run(settings, db, profile, console, mac_tools):
    steps = [[("calendar_create_event", {"title": "Levels del D", "when": "tomorrow at 2 pm"})],
             [("calendar_delete_event", {"event": "Levels del D"})]]
    chat, buf, _, _ = _chat(settings, db, profile, console, mac_tools, steps, answers=["yes"])
    chat.handle("add Levels del D tomorrow at 2 pm")
    chat.handle("delete Levels del D")
    assert "only the Robin Test calendar/list is touched" in buf.getvalue()
    assert "Deleted: Levels del D" in buf.getvalue()
    assert "Levels del D" not in _titles(chat, "calendar_list", "events", range="tomorrow")
    assert db.recent_actions(1)[0]["status"] == "ok"


def test_unsandboxed_dangerous_action_does_nothing_in_dry_run(settings, db, profile, console, mac_tools):
    steps = [[("app_quit", {"name": "safari"})], "Done."]
    chat, buf, _, asked = _chat(settings, db, profile, console, mac_tools, steps, answers=["yes"])
    chat.handle("quit safari")
    out = buf.getvalue()
    assert len(asked) == 1 and "unsaved" in out and "Dry run: nothing was actually changed." in out
    assert db.recent_actions(1)[0]["status"] == "dry_run"


def test_private_write_suggested_by_outside_content_needs_a_yes(db, mac_tools):
    reg = ToolRegistry(mac_tools)
    asked = []
    ex = ToolExecutor(reg, db, dry_run=True, confirm=lambda p, s: asked.append((p, s)) or False)
    out = ex.run("calendar_create_event", {"title": "Levels injected", "when": "tomorrow at 1 pm"},
                 outside_source="tool:email_search")
    assert asked and asked[0][1] is True and "OUTSIDE content" in asked[0][0]
    assert out.status == "denied"


def test_dangerous_actions_have_no_recipient_warnings():
    a = OutgoingAction("delete", "your calendar", "-", "Delete the event 'x'", sandboxed=True)
    assert exfiltration_check(a, [], ["some private memory text"]) == ([], [])
    assert "only the Robin Test calendar/list is touched" in build_preview(a, [], dry_run=True)
    assert "can't be undone" in build_preview(OutgoingAction("delete", "files", "-", "Move x"), [], dry_run=False)


# ---------------------------------------------------------------- tool groups


def test_groups_core_and_memory_always_first_then_what_fits(db, mac_tools):
    reg = ToolRegistry(builtin_tools(db, make_memory(db)) + mac_tools)
    assert len(reg.all()) > reg.STABLE_MAX
    reg.STRATEGY = "groups"  # the measured alternative (the default is "all", tested below)
    general = [t.group for t in reg.select("explain recursion briefly")]
    assert set(general) == {"core", "memory"}
    cal = reg.select("add a study session tomorrow at 5")
    groups = [t.group for t in cal]
    assert groups[: len(general)] == general  # the always-on part is an identical prefix (cache-friendly)
    assert "calendar" in groups and "files" not in groups
    assert "system" in {t.group for t in reg.select("volume to 30")}
    assert "files" in {t.group for t in reg.select("find my resume pdf")}
    assert {"calendar", "reminders"} <= {t.group for t in reg.select("add gym tomorrow at 7 and remind me")}
    assert all(not t.hidden for t in reg.select("undo that please"))  # hidden helpers never offered
    # a short follow-up keeps the previous turn's groups
    assert "calendar" in {t.group for t in reg.select("yes, book it", follow_up=True, recent=["calendar_create_event"])}


def test_default_strategy_offers_every_tool_in_one_fixed_order(db, mac_tools):
    reg = ToolRegistry(builtin_tools(db, make_memory(db)) + mac_tools)
    assert reg.STRATEGY == "all"
    a, b = reg.select("explain recursion briefly"), reg.select("add a study session tomorrow at 5")
    assert a == b and len(a) == len(reg.all()) and not any(t.hidden for t in a)
    assert [t.group for t in a][:3] == ["core"] * 3  # core first, then memory, calendar…


def test_assumed_time_is_stated_when_the_model_words_the_reply(settings, db, profile, console, mac_tools):
    steps = [[("calendar_create_event", {"title": "Levels dinner E", "when": "tomorrow at 8", "allow_clash": True}),
              ("get_time", {})], "Booked for tomorrow."]
    chat, buf, _, _ = _chat(settings, db, profile, console, mac_tools, steps)
    chat.handle("add Levels dinner E tomorrow at 8 and tell me the time")
    assert "(I took the time as 8 PM.)" in buf.getvalue()


def test_auto_capture_still_runs_when_a_memory_tool_found_nothing(settings, db, profile, console, mac_tools):
    steps = [[("update_memory", {"match": "gym days", "new_text": "Gym on Monday, Wednesday and Friday"})], "Noted."]
    chat, buf, _, _ = _chat(settings, db, profile, console, mac_tools, steps)
    chat.handle("my gym days are monday wednesday and friday")
    assert [m.text for m in chat.memory.all()] == ["my gym days are monday wednesday and friday"]


# ---------------------------------------------------------------- fast lane, filler, who are you


@pytest.mark.parametrize("text,route,args", [
    ("volume to 30", "volume", {"action": "set", "level": 30}),
    ("turn it up", "volume", {"action": "up"}),
    ("mute", "volume", {"action": "mute"}),
    ("turn on focus", "focus", {"on": True}),
    ("what's on today", "calendar", {"range": "today"}),
    ("what's on my calendar this week?", "calendar", {"range": "this week"}),
    ("what's next", "calendar_next", {"range": "next"}),
])
def test_mac_fast_lane(text, route, args):
    r, a = fastlane.match(text)
    assert r.name == route and a == args


def test_open_app_fast_lane_only_for_installed_apps(monkeypatch):
    monkeypatch.setattr(fastlane, "installed_apps", lambda: frozenset({"spotify", "safari"}))
    assert fastlane.match("open spotify")[1] == {"name": "spotify"}
    assert fastlane.match("open my resume") is None and fastlane.match("open zzzapp") is None


@pytest.mark.parametrize("raw,clean", [
    ("Bio first. It is more foundational. Let me know if you would like a plan.", "Bio first. It is more foundational."),
    ("Done. Feel free to ask more!", "Done."),
    ("Here you are. I hope this helps.\n\nLet me know if you need anything else.", "Here you are."),
    ("Rest a little. Let me know how it goes, and we will plan the week. Good luck.",
     "Rest a little. Let me know how it goes, and we will plan the week. Good luck."),  # not at the end: kept
    ("Volume at 30 percent.", "Volume at 30 percent."),
])
def test_trailing_filler_is_trimmed(raw, clean):
    c = persona.ReplyCleaner()
    out = "".join(c.feed(raw[i:i + 4]) for i in range(0, len(raw), 4)) + c.finish()
    assert out == clean


def test_who_are_you_is_short_and_honest(settings, db, profile, console, mac_tools):
    chat, buf, client, _ = _chat(settings, db, profile, console, mac_tools)
    chat.handle("who are you?")
    reply = chat.history[-1]["content"]
    assert client.calls == [] and 2 <= reply.count(".") <= 3 and "calendar" in reply
    assert "email" not in persona.about_me(Profile(), ["remember"])  # never claims what it can't do


# ---------------------------------------------------------------- setup "mac" + doctor


class FakeChecks:
    def __init__(self, granted=True):
        self.st = {"event": "not_determined", "reminder": "not_determined"}
        self.granted = granted
        self.requested = []

    def status(self, kind):
        return self.st[kind]

    def request(self, kind):
        self.requested.append(kind)
        self.st[kind] = "granted" if self.granted else "denied"
        return self.granted

    def automation(self):
        return True

    def screen_recording(self, ask=False):
        return False

    def focus_shortcuts(self):
        return ["Robin Focus Off"]

    def calendars(self, kind):
        return ["Home", "Robin Test", "University"] if kind == "event" else ["Reminders", "Robin Test"]


def test_setup_mac_tests_each_permission_and_stores_defaults():
    from core.setup.mac import run_mac

    io = FakeIO(["yes", "2", "1"])
    checks = FakeChecks()
    r = run_mac(Profile(), io, checks)
    assert r.status == "partial"  # Screen Recording + a Focus shortcut are ❌ here
    p = r.profile
    said = "\n".join(io.said)
    assert checks.requested == ["event", "reminder"]
    assert "✅ Calendars" in said and "✅ Reminders" in said and "❌ Screen" in said and "❌ Focus shortcuts" in said
    assert "Privacy & Security" in said and "not to me" in said  # permissions belong to the host app
    assert (p.mac_calendar, p.mac_reminder_list) == ("University", "Reminders")  # "Robin Test" isn't offered


def test_setup_mac_denied_shows_the_exact_fix():
    from core.setup.mac import run_mac

    io = FakeIO(["yes"])
    r = run_mac(Profile(), io, FakeChecks(granted=False))
    assert r.status == "partial"  # the ❌ permissions still need fixing: never a plain "Done"
    p = r.profile
    said = "\n".join(io.said)
    assert "❌ Calendars" in said and "System Settings → Privacy & Security → Calendars" in said
    assert p.mac_calendar == ""


def test_setup_mac_later_changes_nothing():
    from core.setup.mac import run_mac

    checks = FakeChecks()
    assert run_mac(Profile(), FakeIO(["later"]), checks).status == "skipped"
    assert checks.requested == []


def test_doctor_permission_rows_never_ask(monkeypatch):
    import sys

    from core.doctor import mac_permission_rows

    monkeypatch.setattr(sys, "platform", "darwin")
    checks = FakeChecks()
    rows = {name: (mark, detail) for mark, name, detail in mac_permission_rows(checks)}
    assert checks.requested == []  # status only: never shows a macOS dialog
    assert "setup mac" in rows["Calendars"][1] and "Robin Test" in rows["dev sandbox"][1]


def test_undo_tool_for_the_model(db):
    from core.tools.builtin import undo_tool

    reg = ToolRegistry([Tool("noop", "x", params(), "read", lambda a: {})])
    ex = ToolExecutor(reg, db, dry_run=True, confirm=lambda p, s: False)
    assert undo_tool(ex).func({}) == {"status": "nothing_to_undo"}


def test_model_cannot_fake_a_volume_change(settings, db, profile, mac_tools):
    from core.agent import Agent

    reg = ToolRegistry(builtin_tools(db, make_memory(db)) + mac_tools)
    client = ScriptedClient(["Volume set to 30, sir.", [("volume_set", {"action": "set", "level": 30})], "Done."])
    agent = Agent(Brain(settings, client=client), reg, ToolExecutor(reg, db, dry_run=True, confirm=lambda p, s: False))
    shown = []
    res = agent.run("sys", [{"role": "user", "content": "make the volume 30 please"}], profile, on_text=shown.append)
    assert res.retried and "Volume set to 30, sir." not in "".join(shown) and res.outcomes[0].tool == "volume_set"


def test_an_action_never_gets_a_fake_confirmation_even_after_the_retry(settings, db, profile, mac_tools):
    from core.agent import Agent

    reg = ToolRegistry(builtin_tools(db, make_memory(db)) + mac_tools)
    client = ScriptedClient(["Volume set to 30.", "Volume set to 30, sir."])
    agent = Agent(Brain(settings, client=client), reg, ToolExecutor(reg, db, dry_run=True, confirm=lambda p, s: False))
    shown = []
    res = agent.run("sys", [{"role": "user", "content": "set volume to 30 now"}], profile, on_text=shown.append)
    assert "Volume set" not in "".join(shown) and "haven't done that" in res.text and res.outcomes == []
