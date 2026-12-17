"""Template module tests (copy and adapt for each new module). Uses a real MCP server process."""

from pathlib import Path

import pytest

from core.db import DB
from core.security.manifest import ManifestViolation, load_manifest
from core.tools.executor import ToolExecutor
from core.tools.mcp_modules import load_all_modules, load_module
from core.tools.registry import ToolRegistry

HERE = Path(__file__).parent


@pytest.fixture(scope="module")
def tools(tmp_path_factory):
    # Module-scoped: set up its own temp data folder (the per-test isolation starts later).
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("ROBIN_HOME", str(tmp_path_factory.mktemp("RobinHomeModule")))
        yield {t.name: t for t in load_module(HERE, force=True)}


@pytest.fixture
def db(isolated_home):
    d = DB()
    yield d
    d.close()


def test_loads_only_declared_tools(tools):
    assert set(tools) == {"template_list_notes", "template_send_note"}  # undeclared tool refused
    assert tools["template_list_notes"].kind == "read" and tools["template_list_notes"].outside_content
    assert tools["template_send_note"].kind == "external_write" and tools["template_send_note"].source == "template"


def test_template_is_disabled_by_default():
    assert load_manifest(HERE / "manifest.toml").enabled is False
    assert all(t.source != "template" for t in load_all_modules(HERE.parent))


def test_read_tool_runs_freely(tools, db):
    ex = ToolExecutor(ToolRegistry(list(tools.values())), db, dry_run=True,
                      confirm=lambda p, s: pytest.fail("read tools never ask"))
    out = ex.run("template_list_notes", {})
    assert out.status == "ok" and out.result[0]["from"] == "Alex Example"
    assert out.outside_content is True
    assert db.recent_actions(1)[0]["tool"] == "template_list_notes"


def test_write_tool_goes_through_the_gate(tools, db):
    previews = []
    ex = ToolExecutor(ToolRegistry(list(tools.values())), db, dry_run=True,
                      confirm=lambda p, s: previews.append(p) or True)
    out = ex.run("template_send_note", {"to": "Alex Example", "text": "See you at 3"})
    assert out.status == "dry_run" and out.result is None  # dry run: the module was never called
    assert "to: Alex Example" in previews[0] and "See you at 3" in previews[0]


def test_write_tool_runs_only_after_yes_with_dry_run_off(tools, db):
    ex = ToolExecutor(ToolRegistry(list(tools.values())), db, dry_run=False, confirm=lambda p, s: True)
    out = ex.run("template_send_note", {"to": "Alex Example", "text": "hi"})
    assert out.status == "ok" and out.result["to"] == "Alex Example"
    no = ToolExecutor(ToolRegistry(list(tools.values())), db, dry_run=False, confirm=lambda p, s: False)
    assert no.run("template_send_note", {"to": "Alex Example", "text": "hi"}).status == "denied"


def test_manifest_enforced_on_every_call(tools, monkeypatch):
    import core.tools.mcp_modules as mm

    # Even if a tool object exists, a call that isn't in the manifest is refused.
    m = load_manifest(HERE / "manifest.toml")
    with pytest.raises(ManifestViolation):
        mm.check_tool_call(m, "template_undeclared_tool")


def test_module_session_is_reused(tools, db):
    import time

    from core.tools.mcp_modules import _SESSIONS

    session = next(s for s in _SESSIONS.values() if s.name == "template")
    before = session.connects
    t0 = time.monotonic()
    for _ in range(3):
        tools["template_list_notes"].func({})
    assert session.connects == before  # no restart per call
    assert time.monotonic() - t0 < 1.0  # three calls on one live connection
