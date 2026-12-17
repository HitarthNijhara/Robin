"""The fast read path: Mail's local "Envelope Index" + .emlx bodies. FAKE index only (mail_fake_index.py, built from
fixtures/mail): the real ~/Library/Mail is never opened in tests (the root conftest points ROBIN_MAIL_DIR at an
empty fake folder)."""

import hashlib
import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import mail_index  # noqa: E402
from mail_fake_index import COLLEGE, build, emlx_file  # noqa: E402
from mail_index import EnvelopeIndex, IndexMailBackend, IndexUnavailable, access_status, locate  # noqa: E402
from mail_ops import MailOps, SentReader  # noqa: E402

ME = ["sam.test@example.edu", "sam.test@example.com"]


@pytest.fixture
def fake_mail(tmp_path, monkeypatch):
    root = build(tmp_path / "Mail")
    monkeypatch.setenv("ROBIN_MAIL_DIR", str(root))
    return root


def ops_for(root):
    return MailOps(IndexMailBackend(EnvelopeIndex(root)), self_addresses=ME)


def digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---------------------------------------------------------------- finding it, and never changing it
def test_tests_never_point_at_the_real_mail_folder():
    assert "no-real-mail" in os.environ["ROBIN_MAIL_DIR"]  # root conftest
    assert access_status() == "missing"


def test_finds_the_newest_version_folder(fake_mail):
    version, idx = locate(fake_mail)
    assert version.name == "V10" and idx.name == "Envelope Index"  # V9 exists but has no index
    assert EnvelopeIndex(fake_mail).check()["version"] == "V10"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores folder permissions")
def test_no_full_disk_access_is_reported_as_such(tmp_path):
    locked = tmp_path / "Mail"
    locked.mkdir()
    locked.chmod(0)
    try:
        with pytest.raises(IndexUnavailable) as e:
            locate(locked)
        assert e.value.kind == "no_access" and "Full Disk Access" in str(e.value)
        assert access_status(locked) == "no_access"
    finally:
        locked.chmod(0o700)


def test_read_only_never_writes_or_changes_the_index(fake_mail):
    _, idx = locate(fake_mail)
    before = {p.name: digest(p) for p in idx.parent.iterdir() if p.name.startswith("Envelope Index")}
    ops = ops_for(fake_mail)
    ops.headers(), ops.search("lab"), ops.message(101), list(SentReader(ops.b, ME, ["example.edu"]).read())
    after = {p.name: digest(p) for p in idx.parent.iterdir() if p.name.startswith("Envelope Index")}
    assert before["Envelope Index"] == after["Envelope Index"]
    conn = EnvelopeIndex(fake_mail)._connect()
    with pytest.raises(sqlite3.OperationalError, match="readonly|read-only|query_only"):
        conn.execute("DELETE FROM messages")
    conn.close()


def test_unknown_layout_falls_back_instead_of_guessing(tmp_path):
    root = tmp_path / "Mail"
    (root / "V10" / "MailData").mkdir(parents=True)
    sqlite3.connect(root / "V10" / "MailData" / "Envelope Index").execute("CREATE TABLE something (x)").connection.close()
    with pytest.raises(IndexUnavailable) as e:
        EnvelopeIndex(root).check()
    assert e.value.kind == "layout"


# ---------------------------------------------------------------- listing + search
def test_listing_unread_dates_flags(fake_mail):
    ops = ops_for(fake_mail)
    inbox = ops.headers()["messages"]
    ids = [m["id"] for m in inbox]
    assert 111 not in ids  # 45 days old
    assert 900 not in ids  # in Archive, not an Inbox
    assert [m["date"] for m in inbox] == sorted((m["date"] for m in inbox), reverse=True)
    unread = {m["id"] for m in ops.headers(unread_only=True)["messages"]}
    assert 101 in unread and 103 not in unread
    m107 = next(m for m in inbox if m["id"] == 107)
    assert m107["replied"] and m107["subject"] == "Re: Extension request"  # prefix + subject joined
    prof = next(m for m in inbox if m["id"] == 101)
    assert prof["from_name"] == "Prof. Placeholder" and prof["to"] == ["sam.test@example.edu"]
    assert prof["preview"].startswith("Assignment 3 for C Programming") and "Assistant Professor" in prof["sig"]


def test_search_by_subject_and_sender(fake_mail):
    ops = ops_for(fake_mail)
    r = ops.search("end-sem")
    assert r["method"] == "index" and [m["id"] for m in r["messages"]] == [103]
    r = ops.search("", sender="placeholder")
    assert {101, 107, 110} <= {m["id"] for m in r["messages"]}


def test_old_layout_flags_and_mac_dates(tmp_path):
    root = build(tmp_path / "Mail", layout="old")
    ops = ops_for(root)
    ids = [m["id"] for m in ops.headers()["messages"]]
    assert 101 in ids and 111 not in ids  # Mac-absolute dates understood
    assert 101 in {m["id"] for m in ops.headers(unread_only=True)["messages"]}  # read from the flags bitmask


# ---------------------------------------------------------------- bodies, one at a time
def test_bodies_plain_html_partial_missing_and_attachment_names(tmp_path):
    root = build(tmp_path / "Mail", partial_ids=(102,), missing_emlx_ids=(104,))
    ops = ops_for(root)
    assert ops.message(101)["body"].startswith("Dear students,")
    assert "biology lab is moved to 3 pm" in ops.message(110)["body"]  # HTML → text
    assert ops.message(102)["body"].startswith("Hi Sam,")  # .partial.emlx
    assert ops.message(104)["body"].startswith("Hey everyone")  # no file yet: the index's own summary
    assert ops.message(103)["attachments"] == ["end-sem-timetable.pdf"]  # names only, never opened
    assert emlx_file(root, COLLEGE, "Inbox", 101).exists()


def test_bodies_are_read_one_email_at_a_time(fake_mail, monkeypatch):
    opened = []
    real = mail_index.read_emlx
    monkeypatch.setattr(mail_index, "read_emlx", lambda p, n=20000: opened.append(p.name) or real(p, n))
    ops = ops_for(fake_mail)
    ops.headers(previews=False)
    assert opened == []  # listing never opens a body
    ops.message(101)
    assert opened == ["101.emlx"]


# ---------------------------------------------------------------- sent mail for the style profile
def test_style_read_uses_only_own_sent_folders(fake_mail, monkeypatch):
    opened = []
    real = mail_index.read_emlx
    monkeypatch.setattr(mail_index, "read_emlx", lambda p, n=20000: opened.append(str(p)) or real(p, n))
    b = IndexMailBackend(EnvelopeIndex(fake_mail))
    r = SentReader(b, ME, ["example.edu"])
    assert [SentReader.label(x) for x in r.boxes()] == ["sam.test@example.edu › Sent Items",
                                                        "sam.test@example.com › [Gmail]/Sent Mail"]
    got = [s for batch, _, _ in r.read() for s in batch]
    assert len(got) == 7 and all(s["body"] for s in got)
    assert opened and all("Sent Items.mbox" in p or "Sent Mail.mbox" in p for p in opened)


def test_style_setup_through_the_index(fake_mail, tmp_path):
    from core.db import DB
    from core.profile import Profile
    from core.setup.mail import run_style
    from memory.style import profile as style
    from tests.conftest import FakeIO

    class Checks:
        def sent_reader(self, own, college, limit=200):
            return SentReader(IndexMailBackend(EnvelopeIndex(fake_mail)), own, college, limit)

    io = FakeIO(["yes", "yes"])
    db = DB()
    r = run_style(Profile(full_name="Sam Test", mail_addresses=ME, mail_college_domains=["example.edu"]), io,
                  Checks(), db=db)
    db.close()
    assert r.status == "done" and style.load().greetings["professor"] == ["Respected Sir,"]
    assert "Reading sent mail… 7/7" in io.said


# ---------------------------------------------------------------- the fallback when the index can't be used
@pytest.mark.mac
def test_without_full_disk_access_reading_falls_back_to_the_mail_app(tmp_path, monkeypatch):
    import mail_backend

    locked = tmp_path / "Mail"
    locked.mkdir()
    locked.chmod(0)
    monkeypatch.setenv("ROBIN_MAIL_DIR", str(locked))
    try:
        b = mail_backend.real_backend()  # builds objects only: no osascript runs here
        assert b.source == "mail app" and b.index_problem == "no_access"
    finally:
        locked.chmod(0o700)


# ---------------------------------------------------------------- speed (target: under 0.5 s)
def test_listing_and_search_are_fast_on_a_big_inbox(tmp_path):
    root = build(tmp_path / "Mail", extra_inbox=20000)
    ops = ops_for(root)
    for fn in (lambda: ops.headers(), lambda: ops.headers(unread_only=True), lambda: ops.search("end-sem"),
               lambda: ops.search("", sender="bulk7")):
        ops._cache.clear()
        t0 = time.monotonic()
        fn()
        assert time.monotonic() - t0 < 0.5
