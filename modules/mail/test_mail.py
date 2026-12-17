"""modules/mail tests: the fake mailbox only (fixtures/mail). No Mail app, no osascript, no real email.

MCP-level tests start the real server process with ROBIN_MAIL_FAKE (set for every test session in the root
conftest.py); ops-level tests use MailOps + FakeMailBackend directly.
"""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

from mail_backend import PERMISSION_FIX, AppleMailBackend, _osascript  # noqa: E402
from mail_errors import MailError, MailPermission, MailTimeout  # noqa: E402
from mail_fakes import FakeMailBackend  # noqa: E402
from mail_ops import MailOps  # noqa: E402

from core.security.manifest import load_manifest  # noqa: E402

ME = ["sam.test@example.edu"]


@pytest.fixture
def ops(tmp_path):
    return MailOps(FakeMailBackend(tmp_path / "state.json"), dry_run=True, self_addresses=ME)


def test_manifest_every_tool_hidden_and_send_is_external_write():
    m = load_manifest(HERE / "manifest.toml")
    assert m.enabled and m.hosts == [] and m.secrets == []
    assert all(t.hidden for t in m.tools)  # the model only sees Robin's core email tools
    assert m.tool("mail_send").kind == "external_write" and m.tool("mail_save_draft").kind == "private_write"
    assert all(m.tool(n).outside_content for n in ("mail_headers", "mail_search", "mail_message", "mail_sent"))


def test_server_process_offers_exactly_the_manifest(tmp_path_factory):
    from core.tools.mcp_modules import load_module

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("ROBIN_HOME", str(tmp_path_factory.mktemp("RobinHomeMail")))
        tools = {t.name: t for t in load_module(HERE, force=True)}
    assert set(tools) == {t.name for t in load_manifest(HERE / "manifest.toml").tools}
    r = tools["mail_headers"].func({"days": 30, "unread_only": True})
    assert r["messages"] and all(not m["read"] for m in r["messages"])
    assert all(m["from_email"].endswith(("example.edu", "example.com")) for m in r["messages"])
    with pytest.raises(Exception, match="dry run"):  # the server refuses real sends while dry run is on
        tools["mail_send"].func({"to": ["prof.placeholder@example.edu"], "subject": "s", "body": "b"})


def test_headers_newest_first_with_previews_and_30_day_default(ops, tmp_path):
    fresh = MailOps(FakeMailBackend(tmp_path / "fresh.json"))
    assert fresh.headers(previews=False)["messages"][0].get("preview") is None  # headers only: fast
    r = ops.headers()
    msgs = r["messages"]
    assert [m["date"] for m in msgs] == sorted((m["date"] for m in msgs), reverse=True)
    assert all(m["subject"] != "Old notice" for m in msgs)  # 45 days old: outside the default 30 days
    prof = next(m for m in msgs if m["id"] == 101)
    assert prof["from_name"] == "Prof. Placeholder" and prof["preview"].startswith("Assignment 3 for C Programming")
    assert "Assistant Professor" in prof["sig"]


def test_search_spotlight_then_mail(tmp_path):
    b = FakeMailBackend(tmp_path / "s.json")
    ops = MailOps(b)
    r = ops.search("end-sem")
    assert r["method"] == "spotlight" and [m["subject"] for m in r["messages"]] == ["End-sem exam schedule announced"]
    b.spotlight_ok = lambda: False
    r = ops.search("lab", sender="placeholder")
    assert r["method"].startswith("mail") and {m["id"] for m in r["messages"]} >= {110}


def test_message_strips_quotes_and_finds_the_thread(ops):
    m = ops.message(107)
    assert m["body"].startswith("Yes, you can submit") and "> Respected Sir" not in m["body"]
    assert any(t["box"] == "sent" and t["id"] == 201 for t in m["thread"])  # "Extension request" ↔ "Re: …"
    with pytest.raises(MailError):
        ops.message(99999)


def test_drafts_and_sends(tmp_path):
    b = FakeMailBackend(tmp_path / "s.json")
    ops = MailOps(b, dry_run=False, self_addresses=ME)
    r = ops.save_draft({"to": ["prof.placeholder@example.edu"], "subject": "Hi", "body": "Hello"})
    again = ops.save_draft({"to": ["prof.placeholder@example.edu"], "subject": "Hi", "body": "Hello again",
                            "outgoing_id": r["outgoing_id"]})
    assert again["outgoing_id"] == r["outgoing_id"] and len(b.state["drafts"]) == 1  # updated in place
    with pytest.raises(MailError, match="recipient"):
        ops.send({"to": ["not an address"], "subject": "x", "body": "y"})
    assert ops.send({"to": ["prof.placeholder@example.edu"], "subject": "Hi", "body": "x",
                     "outgoing_id": r["outgoing_id"]})["status"] == "sent"
    assert b.state["drafts"] == [] and b.state["outbox"][0]["to"] == ["prof.placeholder@example.edu"]


def test_test_send_goes_only_to_self_even_in_dry_run(tmp_path):
    b = FakeMailBackend(tmp_path / "s.json")
    ops = MailOps(b, dry_run=True, self_addresses=ME)
    r = ops.send({"to": ["prof.placeholder@example.edu"], "cc": ["x@example.com"], "subject": "Hi", "body": "b",
                  "reply_to": 101}, test_to_self=True)
    sent = b.state["outbox"][0]
    assert r["to"] == ME and sent["to"] == ME and sent["cc"] == [] and not sent["reply_to"]
    with pytest.raises(MailError, match="dry run"):
        ops.send({"to": ["prof.placeholder@example.edu"], "subject": "Hi", "body": "b"})


def test_permission_errors_are_plain(tmp_path):
    ops = MailOps(FakeMailBackend(tmp_path / "s.json", permission=False))
    with pytest.raises(MailError, match="Automation"):
        ops.headers()


def test_osascript_errors_map_to_fixes(monkeypatch):
    def fake_run(args, **kw):
        assert args[:3] == ["osascript", "-l", "JavaScript"]
        return SimpleNamespace(returncode=1, stdout="",
                               stderr="execution error: Not authorized to send Apple events to Mail. (-1743)")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(MailPermission) as e:
        _osascript("function run(){}", {})
    assert str(e.value) == PERMISSION_FIX


def test_slow_mail_becomes_a_timeout_error_with_the_real_cause(monkeypatch):
    def too_slow(args, **kw):
        raise subprocess.TimeoutExpired(args, kw.get("timeout"))

    monkeypatch.setattr(subprocess, "run", too_slow)
    with pytest.raises(MailTimeout, match="still syncing"):
        _osascript("function run(){}", {}, timeout=5)
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: SimpleNamespace(
        returncode=1, stdout="", stderr="execution error: Mail got an error: AppleEvent timed out. (-1712)"))
    with pytest.raises(MailTimeout):
        _osascript("function run(){}", {})


def test_sent_batches_carry_their_own_timeout():
    calls = []
    b = AppleMailBackend(run=lambda script, args, timeout=50: calls.append((args, timeout)) or [])
    b.sent_index("College", "Sent Items", 730, timeout=60)
    b.sent_batch("College", "Sent Items", [1, 2, 3], timeout=90)
    assert calls[0] == ({"account": "College", "path": "Sent Items", "days": 730}, 60)
    assert calls[1][0]["ids"] == [1, 2, 3] and calls[1][1] == 90


def test_real_backend_shapes_its_calls_without_running_anything():
    calls = []
    b = AppleMailBackend(run=lambda script, args: calls.append(args) or [])
    b.headers("inbox", 7, unread=True)
    b.outgoing("save", {"to": ["a@example.com"], "subject": "s", "body": "b"})
    assert calls[0]["days"] == 7 and calls[0]["unread"] is True
    assert calls[1]["action"] == "save" and calls[1]["to"] == ["a@example.com"] and calls[1]["reply_to"] == 0
