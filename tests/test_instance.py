"""One Robin at a time (temp folders only; never the real data folder's lock)."""

import os
import subprocess
import sys

from core import instance

HOLD = "import sys,time; from pathlib import Path; from core import instance; " \
       "assert instance.acquire(Path(sys.argv[1])) is None; print('ok', flush=True); time.sleep(30)"


def test_a_second_robin_is_refused_while_the_first_runs_and_allowed_after(tmp_path):
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(tmp_path)], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "ok"
        assert instance.acquire(tmp_path) == p.pid  # held: who holds it
        assert instance.held_by(tmp_path / instance.LOCK_NAME) == p.pid
    finally:
        p.kill()
        p.wait()
    assert instance.held_by(tmp_path / instance.LOCK_NAME) is None  # freed by the OS, even after a kill
    try:
        assert instance.acquire(tmp_path) is None
        assert instance.holder(tmp_path / instance.LOCK_NAME) == os.getpid()
        assert oct(os.stat(tmp_path / instance.LOCK_NAME).st_mode & 0o777) == "0o600"
    finally:
        instance.release()


def test_held_by_never_creates_the_lock_file(tmp_path):
    assert instance.held_by(tmp_path / instance.LOCK_NAME) is None
    assert not (tmp_path / instance.LOCK_NAME).exists()


def test_the_chat_says_robin_is_already_running(monkeypatch, capsys):
    from core import cli

    monkeypatch.setattr(instance, "acquire", lambda data_dir=None: 4242)
    assert cli.main([]) == 1
    assert "Robin is already running in another window (pid 4242)" in capsys.readouterr().out
