"""Regression for the bug after bbebc58: setup said "Connected", but sync silently skipped Moodle and the mirror said
"not connected". Root cause: modules/moodle/manifest.toml didn't parse, so the module never loaded. Now ONE check,
`moodle_connection()`, answers for setup, sync, mirror, check, doctor and the chat; every module manifest must parse;
and setup → sync → mirror → check are run here with the REAL module (an MCP server process) against the FAKE Moodle
(ROBIN_MOODLE_FAKE=1, set by the root conftest). Never a real Moodle."""

import io
import json
import tomllib

import pytest
from rich.console import Console

from core import paths, secrets
from core.moodle.connection import moodle_connection
from core.profile import Profile, save_profile
from tests.test_moodle_catch import BASE, FAKE_VALUE, io_with_catcher, launch, sock, _checks  # noqa: F401


def test_every_module_manifest_parses():
    for m in sorted((paths.REPO_ROOT / "modules").glob("*/manifest.toml")):
        tomllib.loads(m.read_text(encoding="utf-8"))  # a broken one silently removes that module's tools


class _Reg:
    def __init__(self, names):
        self.names = set(names)

    def get(self, name):
        return object() if name in self.names else None


def test_each_reason_is_named():
    assert "address isn't saved" in moodle_connection(Profile()).reason
    p = Profile(moodle_url=BASE)
    assert "no item \"moodle_token\"" in moodle_connection(p).reason
    from core.tools import mcp_modules

    mcp_modules.LOAD_ERRORS["moodle"] = "TOMLDecodeError: Unclosed array (at line 12, column 10)"
    try:
        r = moodle_connection(p, _Reg([]))
        assert "module didn't load (TOMLDecodeError: Unclosed array" in r.reason
    finally:
        mcp_modules.LOAD_ERRORS.pop("moodle", None)
    secrets.set_secret("moodle_token", "2" * 32)
    assert moodle_connection(p, _Reg(["moodle_snapshot"])).ok
    r = moodle_connection(p, live=True, checks=_checks())
    assert not r.ok and "rejected the saved token (expired)" in r.reason


def test_an_unreadable_keychain_item_is_named(monkeypatch):
    def locked(name):
        raise secrets.SecretError("couldn't read the Keychain: KeyringLocked")

    monkeypatch.setattr(secrets, "get_secret", locked)
    r = moodle_connection(Profile(moodle_url=BASE))
    assert "can't read it (a Keychain permission)" in r.reason and "Keychain Access" in r.reason


def test_setup_sync_mirror_check_all_agree(settings, sock):
    """The real flow, end to end, on the fake Moodle: they must all say the same thing."""
    from core.cli import cmd_moodle, cmd_sync
    from core.setup import moodle_catch as mc
    from core.tools.mcp_modules import close_all_sessions

    replies, holder = [], {}
    setup_io = io_with_catcher(sock, replies, holder, lambda pp: launch(BASE, pp))
    profile = mc.catch_flow(Profile(full_name="Sam Test", moodle_url=BASE), setup_io, _checks(), wait=10, poll=0.1,
                            installed=lambda: True)
    holder["t"].join(5)
    save_profile(profile, settings.profile_path)
    assert "Connected to Example College LMS as Sam Test" in "\n".join(setup_io.said)
    assert moodle_connection(profile).ok

    buf = io.StringIO()
    con = Console(file=buf, width=200, color_system=None)
    try:
        assert cmd_sync(con, settings, profile) == 0
        out = buf.getvalue()
        assert "Moodle: 4 courses (1 past)" in out and "isn't connected" not in out
        assert cmd_moodle(con, settings, profile, ["mirror"]) == 0
        out = buf.getvalue()
        assert "Done. Moodle mirror:" in out and "isn't connected" not in out
        assert cmd_moodle(con, settings, profile, ["check"]) == 0
        out = buf.getvalue()
        assert "connection: Moodle connected." in out and "courses: 4 (3 current, 1 past)" in out
        from core.setup.moodle import doctor_rows

        rows = {r[1]: r for r in doctor_rows()}
        assert rows["moodle module"][2] == "manifest OK" and rows["moodle connection"][2] == "connected"
        assert FAKE_VALUE not in buf.getvalue()
        files = list((paths.subdir("moodle") / "files").rglob("*.pdf"))
        assert files and all(FAKE_VALUE not in str(f) for f in files)
    finally:
        close_all_sessions()


def test_without_a_token_sync_says_why_instead_of_skipping_silently(settings):
    from core.cli import cmd_sync
    from core.tools.mcp_modules import close_all_sessions

    profile = Profile(moodle_url=BASE)
    save_profile(profile, settings.profile_path)
    buf = io.StringIO()
    try:
        cmd_sync(Console(file=buf, width=200, color_system=None), settings, profile)
    finally:
        close_all_sessions()
    assert "Moodle isn't connected: there's no Moodle token in your Keychain" in buf.getvalue()
    assert json.dumps(buf.getvalue())  # plain text only
