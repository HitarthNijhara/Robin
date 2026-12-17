#!/usr/bin/env python3
"""Build a clean public copy of Robin: the current files only, ready to become a NEW repository with one commit.

    python scripts/make_public_export.py ~/Projects/robin-public

Copies every tracked (and not-ignored new) file, except: .git, .env*, docs/private/, the data folder (never in the
repo), feedback / label files, caches, local Claude Code settings and build output. It refuses to write into an
existing non-empty folder or inside this repo. Run `python scripts/public_scan.py --dir <export>` on the result.
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCLUDE_PREFIXES = ("docs/private/", ".claude/settings.local.json", ".claude/worktrees/", "apple/build/")
EXCLUDE_NAMES = {".env", ".DS_Store", "labels.jsonl"}
EXCLUDE_PARTS = {"__pycache__", ".pytest_cache", ".venv", "feedback", "build"}


def files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.splitlines()
    keep = []
    for rel in out:
        p = Path(rel)
        if not (ROOT / rel).is_file():
            continue  # deleted in the working tree
        if rel.startswith(EXCLUDE_PREFIXES) or p.name in EXCLUDE_NAMES or (p.name.startswith(".env") and
                                                                           p.name != ".env.example"):
            continue
        if EXCLUDE_PARTS & set(p.parts[:-1]):
            continue
        keep.append(rel)
    return sorted(keep)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    dest = Path(argv[0]).expanduser().resolve()
    if dest == ROOT or ROOT in dest.parents:
        print("The export must be outside this repository.")
        return 2
    if dest.exists() and any(dest.iterdir()):
        print(f"{dest} exists and isn't empty: choose a new folder.")
        return 2
    picked = files()
    for rel in picked:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, target)
    print(f"Exported {len(picked)} files to {dest}")
    print("Next: python scripts/public_scan.py --dir " + str(dest))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
