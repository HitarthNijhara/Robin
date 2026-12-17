"""The ONLY place where Robin's file paths are defined.

All user data lives in ONE folder on the user's Mac, outside the repo:
    ~/Library/Application Support/Robin/      (override with ROBIN_HOME, e.g. in tests)
Folders are created with permissions 700 (only you), files with 600.
Nothing ever writes user data inside the repo.
"""

import os
import stat
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = Path.home() / "Library" / "Application Support" / "Robin"

# Sub-folders inside the data folder (created on demand).
SUBDIRS = (
    "db",               # SQLite databases (Step 2+)
    "memory",           # long-term memory (Step 3)
    "logs",             # Robin's own logs (secrets redacted)
    "backups",          # nightly backups (Step 14)
    "browser-profile",  # Robin's OWN browser profile for Moodle/Microsoft sessions (Step 5/7)
    "cache",
    "snapshots",        # camera / screen snapshots (Step 13)
    "recordings",       # voice / lecture recordings (Step 9/11)
    "whatsapp",         # read-only COPIES of the WhatsApp database (Step 6)
    "moodle",           # the Moodle mirror: files/<course>/<section>/<file> (Step 7.5), read-only copies
    "skills",           # your changed copies of skills (Step 8): skills/<name>.yaml
    "feedback",         # the user's "done / not a task / ignore" labels, names masked (a possible fine-tune later)
)

# Robin must never read the user's normal browsers' cookies, passwords or profiles.
_HOME = Path.home()
FORBIDDEN_PATHS = (
    _HOME / "Library" / "Application Support" / "Google" / "Chrome",
    _HOME / "Library" / "Application Support" / "Arc",
    _HOME / "Library" / "Application Support" / "BraveSoftware",
    _HOME / "Library" / "Application Support" / "Firefox",
    _HOME / "Library" / "Application Support" / "Microsoft Edge",
    _HOME / "Library" / "Safari",
    _HOME / "Library" / "Cookies",
    _HOME / "Library" / "Containers" / "com.apple.Safari",
    _HOME / "Library" / "Keychains",
)


class UnsafePathError(Exception):
    pass


def data_dir() -> Path:
    raw = os.environ.get("ROBIN_HOME")
    path = Path(raw).expanduser() if raw else DEFAULT_DATA_DIR
    path = path.resolve()
    if path == REPO_ROOT or REPO_ROOT in path.parents:
        raise UnsafePathError(f"Robin's data folder can't be inside the repo ({path}). Unset ROBIN_HOME.")
    return path


def profile_path() -> Path:
    return data_dir() / "profile.json"


def subdir(name: str) -> Path:
    if name not in SUBDIRS:
        raise ValueError(f"unknown data folder: {name}")
    path = data_dir() / name
    _secure_mkdir(path)
    return path


def logs_dir() -> Path:
    return subdir("logs")


def browser_profile_dir() -> Path:
    return subdir("browser-profile")


def ensure_data_dir() -> Path:
    """Create the data folder (700) and tighten permissions of anything already in it."""
    root = data_dir()
    _secure_mkdir(root)
    for p in root.rglob("*"):
        if p.is_symlink():
            continue
        if p.is_dir():
            p.chmod(0o700)
        else:
            p.chmod(0o600)
    return root


def _secure_mkdir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    # parents we created inside the data folder too
    root = data_dir()
    for parent in path.parents:
        if parent == root or root in parent.parents:
            parent.chmod(0o700)


def secure_write_text(path: Path, text: str) -> None:
    """Write a user-data file atomically with permissions 600."""
    _secure_mkdir(path.parent)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def is_private(path: Path) -> bool:
    """True if only the owner can read it (no group/other permission bits)."""
    mode = path.stat().st_mode
    return not (mode & (stat.S_IRWXG | stat.S_IRWXO))


def assert_not_forbidden(path: Path) -> Path:
    """Refuse paths inside the user's normal browsers / keychains. Use before any file read."""
    p = Path(path).expanduser().resolve()
    for bad in FORBIDDEN_PATHS:
        if p == bad or bad in p.parents:
            raise UnsafePathError(f"Robin never reads {bad} (your normal browser / keychain data).")
    return p
