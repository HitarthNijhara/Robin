"""The repo itself must stay clean: no secrets, no personal info, no user data files."""

import subprocess
import sys

from core.paths import REPO_ROOT
from core.security.redact import find_secrets

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import check_personal_info  # noqa: E402

SKIP = {"uv.lock"}
# These files define secret PATTERNS (not values), so they'd match themselves.
PATTERN_FILES = {"core/security/redact.py", "scripts/check_personal_info.py", "memory/safety.py"}


def _repo_files() -> list[str]:
    return check_personal_info.tracked_files()


def test_no_personal_info_in_repo():
    deny = check_personal_info._denylist()
    problems = [p for f in _repo_files() for p in check_personal_info.check_file(f, deny)]
    assert problems == []


def test_no_secret_looking_strings_in_repo(monkeypatch):
    import core.security.redact as redact_mod

    # only secret-LOOKING text counts here, not fake values earlier tests put in the fake keychain (e.g. the fake
    # Moodle token in fixtures/moodle), which Robin remembers for redaction while the test run lasts
    monkeypatch.setattr(redact_mod, "_known_values", type(redact_mod._known_values)())
    hits = []
    for rel in _repo_files():
        if rel in SKIP or rel in PATTERN_FILES:
            continue
        try:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if find_secrets(line):
                hits.append(f"{rel}:{n}")
    assert hits == []


def test_no_user_data_files_in_repo():
    bad_suffixes = (".db", ".sqlite", ".sqlite3", ".pem", ".key", ".p12", ".wav", ".mp3", ".mp4")
    bad = [f for f in _repo_files() if f.endswith(bad_suffixes) or f == ".env" or f.startswith("docs/private/")]
    assert bad == []


def test_private_docs_and_env_are_gitignored(tmp_path):
    where = REPO_ROOT
    if not (REPO_ROOT / ".git").exists():  # a fresh export, not a repo yet: check the same .gitignore in a scratch repo
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        (tmp_path / ".gitignore").write_text((REPO_ROOT / ".gitignore").read_text())
        where = tmp_path
    for path in ["docs/private/contextrobin.md", ".env", "x.db", "browser-profile/Cookies", "storage_state.json"]:
        r = subprocess.run(["git", "check-ignore", "-q", path], cwd=where)
        assert r.returncode == 0, f"{path} is not gitignored"


def test_checker_catches_planted_personal_info(tmp_path, monkeypatch):
    planted = REPO_ROOT / "tests" / "_planted_tmp.md"
    at, users = "@", "/Us" + "ers/"
    planted.write_text(f"reach me: real.person{at}gmail.com or +91 98765 4{3210}, files in {users}janedoe/x\n")
    try:
        problems = check_personal_info.check_file("tests/_planted_tmp.md", [])
    finally:
        planted.unlink()
    assert len(problems) == 3


def test_public_scan_reports_categories_never_the_words(tmp_path):
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import public_scan

    deny = tmp_path / "deny.txt"
    deny.write_text("# [friends and contacts]\nZorblaxia\n# [college]\nFakeU Institute\n")
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "a.md").write_text("hello\nZorblaxia said hi at FakeU Institute\n")
    words = public_scan.load_denylist(deny)
    found = public_scan.scan_files(tmp_path / "x", public_scan.dir_files(tmp_path / "x"), words)
    assert found == ["a.md:2: college", "a.md:2: friends and contacts"]
    assert not any("Zorblaxia" in f or "FakeU" in f for f in found)
