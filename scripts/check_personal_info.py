#!/usr/bin/env python3
"""Block personal info from entering the repo. Runs as a pre-commit hook and inside pytest.

Flags, in any file outside fixtures/:
  - real-looking email addresses (example.com / example.org / example.net / *.example are fine)
  - phone numbers (fake ones made of zeros, like +91 00000 00001, are fine)
Flags everywhere:
  - absolute home paths like /Users/<name>/ or /home/<name>/
  - words from your private denylist: docs/private/denylist.txt (one per line, gitignored),
    e.g. your real name, college, personal project names. The list itself is never committed.

Usage: python scripts/check_personal_info.py [files...]   (no files = every tracked file)
Exit code 1 if anything is found.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DENYLIST = ROOT / "docs" / "private" / "denylist.txt"
SKIP_FILES = {"uv.lock"}
SKIP_DIRS = ("docs/private/", ".venv/", ".git/")
FAKE_DATA_DIRS = ("fixtures/",)

EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b")
SAFE_EMAIL_DOMAIN = re.compile(r"@([\w-]+\.)*example(\.(com|org|net|edu))?$|@example\.[a-z]+$", re.I)
PHONE = re.compile(r"(?<![\w.:/-])\+?\(?\d[\d \t()-]{8,}\d(?![\w.:/-])")
HOME_PATH = re.compile(r"(/Users/|/home/)([A-Za-z0-9._-]+)/")
PLACEHOLDER_USERS = {"you", "me", "name", "user", "username", "runner", "shared", "example", "USER", "$USER"}


def _is_phone(s: str) -> bool:
    digits = re.sub(r"\D", "", s)
    if not 10 <= len(digits) <= 13:
        return False
    looks_formatted = s.startswith("+") or bool(re.search(r"[\s()-]", s.strip()))
    return looks_formatted or re.fullmatch(r"[6-9]\d{9}", digits) is not None  # bare mobile number


def _is_fake_phone(s: str) -> bool:
    digits = re.sub(r"\D", "", s)
    # e.g. +91 00000 00001: country code, then zeros, then maybe a few digits
    return re.fullmatch(r"\d{0,3}0{5,}\d{0,5}", digits) is not None


def _denylist() -> list[re.Pattern]:
    if not DENYLIST.exists():
        return []
    words = [w.strip() for w in DENYLIST.read_text(encoding="utf-8").splitlines()]
    return [re.compile(rf"(?<![\w]){re.escape(w)}(?![\w])", re.I) for w in words if w and not w.startswith("#")]


def tracked_files() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [f for f in out.splitlines() if f]
    except (OSError, subprocess.CalledProcessError):  # not a git repo yet (e.g. a fresh public export)
        skip = {".git", ".venv", "__pycache__", ".pytest_cache", "node_modules", ".ruff_cache"}
        return [p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*")
                if p.is_file() and not skip & set(p.relative_to(ROOT).parts)]


def _mask(s: str) -> str:
    return s[:3] + "…" if len(s) > 4 else "…"


def check_file(rel: str, deny: list[re.Pattern]) -> list[str]:
    if rel in SKIP_FILES or rel.startswith(SKIP_DIRS):
        return []
    path = ROOT / rel
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []  # binary or missing
    fake_ok = rel.startswith(FAKE_DATA_DIRS)
    problems = []
    for n, line in enumerate(text.splitlines(), 1):
        if "personal-info: ignore" in line:
            continue
        if not fake_ok:
            for m in EMAIL.finditer(line):
                if not SAFE_EMAIL_DOMAIN.search(m.group(0)):
                    problems.append(f"{rel}:{n}: email address ({_mask(m.group(0))}). Use name@example.com instead.")
            for m in PHONE.finditer(line):
                if _is_phone(m.group(0)) and not _is_fake_phone(m.group(0)):
                    problems.append(f"{rel}:{n}: phone number ({_mask(m.group(0))}). Use +91 00000 00001 style fakes.")
        for m in HOME_PATH.finditer(line):
            if m.group(2) not in PLACEHOLDER_USERS and not m.group(2).startswith("<"):
                problems.append(f"{rel}:{n}: absolute home path ({m.group(1)}{_mask(m.group(2))}/). Use ~ or a relative path.")
        for pat in deny:
            if pat.search(line):
                problems.append(f"{rel}:{n}: word from your private denylist (docs/private/denylist.txt).")
    return problems


def main(argv: list[str]) -> int:
    files = argv or tracked_files()
    deny = _denylist()
    problems = [p for f in files for p in check_file(Path(f).as_posix(), deny)]
    for p in problems:
        print(p)
    if problems:
        print(f"\n{len(problems)} personal-info problem(s). Fix them, or if it's fake data, move it to fixtures/.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
