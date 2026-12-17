#!/usr/bin/env python3
"""Personal-data scan before going public. Reports `file:line: category`, NEVER the matched text.

    python scripts/public_scan.py                 # the working tree (tracked + untracked, not ignored)
    python scripts/public_scan.py --dir PATH      # any folder (e.g. the export), every text file in it
    python scripts/public_scan.py --history       # every line ever added in the git history

Categories: the "# [category]" groups of the private denylist (docs/private/denylist.txt, or --denylist PATH),
plus email address, phone number, home path (/Users/<name>/), and secrets (gitleaks, if installed).
Exit code 1 if anything is found.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from check_personal_info import (  # noqa: E402
    EMAIL, FAKE_DATA_DIRS, HOME_PATH, PHONE, PLACEHOLDER_USERS, SAFE_EMAIL_DOMAIN, _is_fake_phone, _is_phone)

SKIP_PARTS = {".git", ".venv", "__pycache__", ".pytest_cache", "node_modules", "build"}
SKIP_NAMES = {"uv.lock"}


def load_denylist(path: Path) -> list[tuple[str, re.Pattern]]:
    if not path.exists():
        return []
    cat, out = "private denylist", []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        m = re.match(r"^#\s*\[(.+)\]\s*$", line)
        if m:
            cat = m.group(1)
            continue
        if line and not line.startswith("#"):
            out.append((cat, re.compile(rf"(?<![\w]){re.escape(line)}(?![\w])", re.I)))
    return out


def line_findings(rel: str, text: str, deny) -> list[str]:
    """Categories found in one line (each at most once)."""
    if "personal-info: ignore" in text:
        return []
    found = []
    if not rel.startswith(FAKE_DATA_DIRS):
        if any(not SAFE_EMAIL_DOMAIN.search(m.group(0)) for m in EMAIL.finditer(text)):
            found.append("email address")
        if any(_is_phone(m.group(0)) and not _is_fake_phone(m.group(0)) for m in PHONE.finditer(text)):
            found.append("phone number")
    if any(m.group(2) not in PLACEHOLDER_USERS and not m.group(2).startswith("<") for m in HOME_PATH.finditer(text)):
        found.append("home path")
    found += sorted({cat for cat, rx in deny if rx.search(text)})
    return found


def scan_files(base: Path, files: list[str], deny) -> list[str]:
    out = []
    for rel in files:
        p = Path(rel)
        if p.name in SKIP_NAMES or SKIP_PARTS & set(p.parts) or rel.startswith("docs/private/"):
            continue
        try:
            text = (base / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            out += [f"{rel}:{n}: {c}" for c in line_findings(rel, line, deny)]
    return out


def tree_files() -> list[str]:
    r = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                       capture_output=True, text=True, check=True)
    return [f for f in r.stdout.splitlines() if f and (ROOT / f).is_file()]


def dir_files(base: Path) -> list[str]:
    return [p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()]


def scan_history(deny) -> list[str]:
    """Every added line in every commit: `commit:file:line: category`."""
    log = subprocess.run(["git", "log", "--all", "-p", "--no-color", "--format=@@COMMIT %h", "-U0"], cwd=ROOT,
                         capture_output=True, text=True, errors="replace", check=True).stdout
    out, commit, rel, n = [], "", "", 0
    for line in log.splitlines():
        if line.startswith("@@COMMIT "):
            commit = line.split()[1]
        elif line.startswith("+++ "):
            rel = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("@@ "):
            m = re.search(r"\+(\d+)", line)
            n = int(m.group(1)) if m else 0
        elif line.startswith("+") and rel:
            if not (Path(rel).name in SKIP_NAMES or rel.startswith("docs/private/")):
                out += [f"{commit}:{rel}:{n}: {c}" for c in line_findings(rel, line[1:], deny)]
            n += 1
    return sorted(set(out))


def gitleaks(target: Path, history: bool) -> list[str]:
    if shutil.which("gitleaks") is None:
        return ["(gitleaks not installed: secrets not checked)"]
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "r.json"
        cmd = ["gitleaks", "git" if history else "dir", str(target), "--no-banner", "--redact", "--exit-code", "0",
               "-r", str(report)]
        subprocess.run(cmd, capture_output=True, text=True)
        try:
            hits = json.loads(report.read_text() or "[]")
        except (OSError, ValueError):
            hits = []
    return [f"{h.get('Commit', '')[:7] + ':' if history else ''}{h.get('File')}:{h.get('StartLine')}: secret "
            f"({h.get('RuleID')})" for h in hits]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", type=Path)
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--denylist", type=Path, default=ROOT / "docs" / "private" / "denylist.txt")
    a = ap.parse_args()
    deny = load_denylist(a.denylist)
    if a.history:
        found = scan_history(deny) + gitleaks(ROOT, True)
        where = "git history"
    elif a.dir:
        base = a.dir.resolve()
        found = scan_files(base, dir_files(base), deny) + gitleaks(base, False)
        where = str(base)
    else:
        found = scan_files(ROOT, tree_files(), deny) + gitleaks(ROOT, False)
        where = "working tree"
    real = [f for f in found if not f.startswith("(")]
    for f in found:
        print(f)
    cats: dict[str, int] = {}
    for f in real:
        c = f.rsplit(": ", 1)[-1]
        cats[c] = cats.get(c, 0) + 1
    print(f"\n{where}: " + ("clean" if not real else f"{len(real)} finding(s): " + ", ".join(
        f"{c} {n}" for c, n in sorted(cats.items()))) + f" (denylist: {len(deny)} words)")
    return 1 if real else 0


if __name__ == "__main__":
    sys.exit(main())
