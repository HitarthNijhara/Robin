"""One Robin at a time: a second `uv run robin` would start a second scheduler (every notification twice) and a second
sync writing the same database. The chat holds an exclusive lock on <data>/robin.lock (with its pid) while it runs; the
OS frees it when the process ends, even after a crash, so there's no stale lock to clean up."""

import fcntl
import os
from pathlib import Path

LOCK_NAME = "robin.lock"
_held = []  # keeps the open file (and so the lock) for the life of the process


def lock_path(data_dir: Path | None = None) -> Path:
    from core import paths

    return (data_dir or paths.data_dir()) / LOCK_NAME


def acquire(data_dir: Path | None = None) -> int | None:
    """Take the lock. None on success; else the pid of the Robin that holds it (0 if unknown)."""
    from core import paths

    path = lock_path(data_dir)
    if data_dir is None:
        paths.data_dir().mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return holder(path) or 0
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode())
    _held.append(fd)
    return None


def release() -> None:
    while _held:
        fd = _held.pop()
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def held_by(path: Path) -> int | None:
    """Read-only check (opens nothing for writing, creates nothing): the pid holding the lock, or None if it's free."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        return holder(path) or 0
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


def holder(path: Path) -> int | None:
    try:
        return int(path.read_text().strip() or 0)
    except (OSError, ValueError):
        return None
