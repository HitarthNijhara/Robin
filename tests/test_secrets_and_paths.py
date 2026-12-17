import io
import stat

import pytest
from rich.console import Console

from core import admin, paths, secrets
from core.cli import main
from core.profile import Profile, save_profile
from core.security.redact import redact


def _console():
    buf = io.StringIO()
    return Console(file=buf, force_terminal=False, width=200, color_system=None), buf


# ---------------------------------------------------------------- Keychain secrets


def test_set_get_list_delete(fake_keychain):
    fake = "fake" + "-value-" + "for-tests"
    secrets.set_secret("moodle_token", fake)
    assert secrets.get_secret("moodle_token") == fake
    assert secrets.list_names() == ["moodle_token"]
    assert ("robin", "moodle_token") in fake_keychain.store  # service name is "robin"
    assert secrets.delete_secret("moodle_token") is True
    assert secrets.list_names() == [] and secrets.get_secret("moodle_token") is None


def test_bad_names_rejected():
    for bad in ["", "Has Space", "UPPER", "../x", "__robin_secret_names__"]:
        with pytest.raises(secrets.SecretError):
            secrets.set_secret(bad, "value123")


def test_loaded_secret_values_are_redacted_everywhere():
    secrets.set_secret("my_pin_like_thing", "correct-horse-battery")
    secrets.get_secret("my_pin_like_thing")
    assert "correct-horse-battery" not in redact("oops: correct-horse-battery leaked")


def test_cli_secrets_never_prints_values():
    con, buf = _console()
    value = "ghp_" + "A" * 36
    assert admin.cmd_secrets(["set", "github_token"], con, read_hidden=lambda _: value) == 0
    assert admin.cmd_secrets(["list"], con) == 0
    out = buf.getvalue()
    assert "github_token" in out and value not in out and "ghp_" not in out
    assert admin.cmd_secrets(["remove", "github_token"], con) == 0
    assert secrets.list_names() == []


# ---------------------------------------------------------------- data folder


def test_data_dir_is_private_and_outside_repo(isolated_home):
    root = paths.ensure_data_dir()
    assert root == isolated_home.resolve()
    assert paths.REPO_ROOT not in root.parents
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    save_profile(Profile(nickname="Sam"), paths.profile_path())
    assert stat.S_IMODE(paths.profile_path().stat().st_mode) == 0o600
    assert stat.S_IMODE(paths.logs_dir().stat().st_mode) == 0o700


def test_data_dir_inside_repo_is_refused(monkeypatch):
    monkeypatch.setenv("ROBIN_HOME", str(paths.REPO_ROOT / "data"))
    with pytest.raises(paths.UnsafePathError):
        paths.data_dir()


def test_normal_browser_data_is_forbidden(tmp_path):
    from pathlib import Path

    for bad in [
        Path.home() / "Library/Application Support/Google/Chrome/Default/Cookies",
        Path.home() / "Library/Safari/History.db",
        Path.home() / "Library/Application Support/Arc/User Data",
    ]:
        with pytest.raises(paths.UnsafePathError):
            paths.assert_not_forbidden(bad)
    assert paths.assert_not_forbidden(tmp_path / "ok.txt")
    assert paths.browser_profile_dir().parent == paths.data_dir()


# ---------------------------------------------------------------- .env refusal


def test_robin_refuses_to_start_with_secret_in_env(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("ROBIN_MODEL=qwen3-vl:8b-instruct\nGITHUB_TOKEN=ghp_" + "B" * 36 + "\n")
    monkeypatch.setattr("core.cli.ENV_FILE", env)
    con, buf = _console()
    monkeypatch.setattr("core.cli.Console", lambda: con)
    assert main([]) == 3
    out = buf.getvalue()
    assert "GITHUB_TOKEN" in out and "robin secrets set" in out and "ghp_" not in out


def test_env_with_only_settings_is_fine(tmp_path):
    from core.security.envcheck import secret_keys_in_env

    env = tmp_path / ".env"
    env.write_text("ROBIN_MODEL=x\nROBIN_DRY_RUN=1\nOLLAMA_HOST=http://localhost:11434\n# TOKEN=commented\n")
    assert secret_keys_in_env(env) == []
    env.write_text("MOODLE_" + "TOKEN=" + "whatever-value\n")
    assert secret_keys_in_env(env) == ["MOODLE_TOKEN"]
    env.write_text("SOMETHING=" + "AKIA" + "ABCDEFGHIJKLMNOP\n")
    assert secret_keys_in_env(env) == ["SOMETHING"]


def test_real_env_example_has_no_secrets():
    from core.security.envcheck import secret_keys_in_env

    assert secret_keys_in_env(paths.REPO_ROOT / ".env.example") == []


# ---------------------------------------------------------------- wipe / export


def _make_data():
    save_profile(Profile(nickname="Sam"), paths.profile_path())
    (paths.subdir("memory") / "facts.txt").write_text("private")
    (paths.browser_profile_dir() / "Cookies").write_text("session")
    secrets.set_secret("telegram_bot_token", "123456789:" + "x" * 35)


def test_wipe_asks_twice_and_can_be_cancelled():
    _make_data()
    con, buf = _console()
    answers = iter(["yes", "nope"])
    assert admin.cmd_wipe(con, ask=lambda _: next(answers)) == 1
    assert paths.profile_path().exists() and secrets.list_names() == ["telegram_bot_token"]
    assert "profile.json" in buf.getvalue() and "telegram_bot_token" in buf.getvalue()


def test_wipe_deletes_data_and_keychain():
    _make_data()
    con, _ = _console()
    answers = iter(["yes", "WIPE"])
    assert admin.cmd_wipe(con, ask=lambda _: next(answers)) == 0
    assert not paths.data_dir().exists()
    assert secrets.list_names() == []


def test_export_zip_is_private_and_skips_sessions(tmp_path):
    import zipfile

    _make_data()
    out = admin.export_zip(tmp_path / "backups")
    names = zipfile.ZipFile(out).namelist()
    assert "profile.json" in names and "memory/facts.txt" in names
    assert not any(n.startswith("browser-profile") for n in names)
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_export_into_repo_refused():
    with pytest.raises(paths.UnsafePathError):
        admin.export_zip(paths.REPO_ROOT / "backups")
