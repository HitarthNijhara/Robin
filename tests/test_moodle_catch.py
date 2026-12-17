"""The moodlemobile:// catcher (v2): the catcher only HANDS the address to the waiting `--catch` over a 0600 Unix
socket; Robin alone checks it (md5(site + passport), 10 minutes) and writes the Keychain (old items deleted first).
FIXTURES ONLY: the fake Moodle, the fake keychain, temp folders. Nothing contacts a real Moodle; no real catch runs."""

import base64
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import quote

import pytest

from core import secrets
from core.profile import Profile
from core.setup import moodle_catch as mc
from tests.conftest import FakeIO

MOD = Path(__file__).resolve().parents[1] / "modules" / "moodle"
sys.path.insert(0, str(MOD))

from moodle_fake import BASE, FakeMoodle  # noqa: E402

FAKE_VALUE = "0" * 31 + "1"  # the FAKE Moodle's token
PRIVATE = "p" * 31 + "1"  # FAKE private token


def launch(site: str, passport: str, value: str = FAKE_VALUE, private: str = "", style: str = "std") -> str:
    sig = hashlib.md5(f"{site}{passport}".encode()).hexdigest()
    raw = f"{sig}:::{value}" + (f":::{private}" if private else "")
    b = base64.b64encode(raw.encode()).decode()
    if style == "nopad":
        b = b.rstrip("=")
    elif style == "urlsafe":
        b = base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")
    elif style == "pct":
        b = quote(b, safe="")
    return f"moodlemobile://token={b}" + ("/" if style == "slash" else "")


@pytest.fixture
def sock(monkeypatch):
    d = tempfile.mkdtemp(prefix="rc")  # Unix socket paths must be short (≤ 104 bytes)
    path = os.path.join(d, "c.sock")
    monkeypatch.setenv("ROBIN_CATCH_SOCKET", path)
    yield path
    shutil.rmtree(d, ignore_errors=True)


def catcher(path: str, make_url, replies: list, delay: float = 0.05):
    """A stand-in for the catcher app: waits for the socket, hands over the address, keeps the reply."""
    def run():
        for _ in range(200):
            if os.path.exists(path):
                break
            time.sleep(0.02)
        time.sleep(delay)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(path)
        s.sendall(make_url().encode())
        s.shutdown(socket.SHUT_WR)
        replies.append(s.recv(2048).decode())
        s.close()
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def _checks():
    from core.setup.moodle import MoodleChecks

    return MoodleChecks(transport=FakeMoodle().transport())


def passport_from(io) -> str:
    said = "\n".join(io.said)
    return said.split("passport=", 1)[1].split("&", 1)[0]


def io_with_catcher(sock, replies, holder, make_url):
    """A FakeIO that starts the stand-in catcher right after Robin prints the link (as the user would)."""
    io = FakeIO([])
    orig = io.say

    def say(text):
        orig(text)
        if "passport=" in text and "t" not in holder:
            holder["t"] = catcher(sock, lambda: make_url(passport_from(io)), replies)
    io.say = say
    return io


# ---------------------------------------------------------------- parsing + checking
@pytest.mark.parametrize("style", ["std", "nopad", "urlsafe", "pct", "slash"])
def test_url_variants_parse(style):
    sig, value, private = mc.parse_url(launch(BASE, "123", private=PRIVATE, style=style))
    assert value == FAKE_VALUE and private == PRIVATE and len(sig) == 32


@pytest.mark.parametrize("bad", ["https://lms.example.edu/token=abc", "moodlemobile://login", "moodlemobile://token=!!!",
                                 "moodlemobile://token=" + base64.b64encode(b"nope").decode(),
                                 "moodlemobile://token=" + base64.b64encode(b"x" * 32 + b":::" + b"y" * 5).decode()])
def test_bad_urls_are_refused_in_plain_words(bad):
    with pytest.raises(mc.CatchError) as e:
        mc.parse_url(bad)
    assert FAKE_VALUE not in str(e.value)


def test_signature_and_age_are_checked():
    now = time.time()
    assert mc.check_url(launch(BASE, "123"), BASE, "123", now, now) == (FAKE_VALUE, "")
    with pytest.raises(mc.CatchError, match="different login attempt"):
        mc.check_url(launch(BASE, "124"), BASE, "123", now, now)
    with pytest.raises(mc.CatchError, match="different login attempt"):
        mc.check_url(launch("https://other.example.edu", "123"), BASE, "123", now, now)
    with pytest.raises(mc.CatchError, match="more than 10 minutes old"):
        mc.check_url(launch(BASE, "123"), BASE, "123", now - 601, now)


# ---------------------------------------------------------------- `--catch`: socket hand-off, single Keychain writer
def test_catch_over_the_socket_stores_the_token_and_prints_only_names(sock, capsys, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    replies, holder = [], {}
    secrets.set_secret("moodle_token", "1" * 32)  # an old item (e.g. made by the v1 catcher): replaced
    io = io_with_catcher(sock, replies, holder, lambda pp: launch(BASE, pp, private=PRIVATE))
    p = mc.catch_flow(Profile(moodle_url=BASE), io, _checks(), wait=10, poll=0.1, installed=lambda: True)
    holder["t"].join(5)
    said = "\n".join(io.said)
    assert replies == ["ok"] and "Connected to Example College LMS as Sam Test" in said
    assert secrets.get_secret("moodle_token") == FAKE_VALUE and secrets.get_secret("moodle_privatetoken") == PRIVATE
    assert not os.path.exists(sock) and "lms.example.edu" in p.connected_hosts
    for text in (said, capsys.readouterr().out, caplog.text, p.model_dump_json()):
        assert FAKE_VALUE not in text and PRIVATE not in text


def test_the_socket_is_private(sock):
    srv = mc._listen(Path(sock), 0.1)
    try:
        assert oct(os.stat(sock).st_mode & 0o777) == "0o600"
    finally:
        mc._close(srv, Path(sock))
    assert not os.path.exists(sock)


def test_a_wrong_address_is_refused_and_robin_keeps_waiting_then_times_out(sock):
    io, replies = FakeIO([]), []
    catcher(sock, lambda: launch(BASE, "1"), replies)  # a different passport
    mc.catch_flow(Profile(moodle_url=BASE), io, _checks(), wait=1.5, poll=0.1, installed=lambda: True)
    said = "\n".join(io.said)
    assert replies and replies[0].startswith("error: the address was made for a different login attempt")
    assert "Nothing arrived" in said and "NEW private window" in said
    assert secrets.get_secret("moodle_token") is None and not os.path.exists(sock)


def test_keychain_items_robin_cant_delete_get_exact_steps(sock, monkeypatch):
    from keyring.errors import KeyringError

    def refuse(name):
        raise KeyringError("access denied")

    monkeypatch.setattr(secrets, "delete_secret", refuse)
    replies, holder = [], {}
    io = io_with_catcher(sock, replies, holder, lambda pp: launch(BASE, pp))
    mc.catch_flow(Profile(moodle_url=BASE), io, _checks(), wait=5, poll=0.1, installed=lambda: True)
    holder["t"].join(5)
    said = "\n".join(io.said)
    assert "Open Keychain Access, search \"robin\", delete \"moodle_token\"" in said
    assert replies and replies[0].startswith("error: macOS won't let Robin remove")


def test_an_old_catcher_is_rebuilt(sock):
    io, calls = FakeIO([]), []
    mc.catch_flow(Profile(moodle_url=BASE), io, _checks(), wait=0.2, poll=0.1, installed=lambda: bool(calls),
                  install=lambda: calls.append(1) or (True, "installed"))
    assert calls == [1] and "Installing Robin Moodle Catcher" in "\n".join(io.said)


def test_doctor_row(monkeypatch):
    monkeypatch.setattr(mc, "handler_app", lambda: "")
    assert mc.doctor_row()[2].startswith("not installed")
    monkeypatch.setattr(mc, "catcher_installed", lambda: True)
    assert "registered for moodlemobile" in mc.doctor_row()[2]


# ---------------------------------------------------------------- the Swift app: hand-off only (no Keychain)
@pytest.fixture(scope="module")
def catcher_bin(request):
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        pytest.skip("needs macOS + swiftc")
    src = (mc.CATCHER_DIR / "main.swift").read_bytes()
    assert b"SecItem" not in src and b"import Security" not in src  # the app never writes the Keychain
    d = request.config.cache.mkdir("moodle-catcher")
    out = Path(d) / f"catcher-{hashlib.sha256(src).hexdigest()[:12]}"
    if not out.exists():
        subprocess.run(["swiftc", "-O", "-swift-version", "5", str(mc.CATCHER_DIR / "main.swift"), "-o", str(out)],
                       check=True, capture_output=True, timeout=600)
    return out


def test_the_swift_catcher_hands_the_address_over_and_prints_only_the_reply(catcher_bin, sock):
    got = []
    srv = mc._listen(Path(sock), 5)

    def serve():
        conn, _ = srv.accept()
        got.append(conn.recv(4096).decode())
        conn.sendall(b"ok")
        conn.close()
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    url = launch(BASE, "4242")
    r = subprocess.run([str(catcher_bin), "--send", url, sock], capture_output=True, text=True, timeout=30)
    t.join(5)
    mc._close(srv, Path(sock))
    assert got == [url] and r.stdout.strip() == "ok" and FAKE_VALUE not in r.stdout + r.stderr
    r = subprocess.run([str(catcher_bin), "--send", url, sock], capture_output=True, text=True, timeout=30)
    assert "Robin isn't waiting" in r.stdout  # nobody listening: nothing stored anywhere
