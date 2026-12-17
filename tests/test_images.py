"""Images, on-device only: OCR of WhatsApp photos and email image attachments during sync (Apple Vision, faked here),
on-demand descriptions with the local vision model (faked), max 3 per summary, nothing on battery < 30 %, stickers
as a mood word. FAKE WhatsApp database + FAKE media files written by the test; never real Vision, never real data.
Media files are only read: never changed, moved or sent."""

import base64
import email
import json
from email.message import EmailMessage

import pytest

from core import fastlane, media
from core.awareness.indexer import Indexer, Owner
from core.awareness.store import TimelineStore
from tests.test_convo import AT_239, at_239, said  # noqa: F401
from tests.test_mail import MAIL  # noqa: F401 (puts the Mail module on sys.path, as its server does)
from tests.test_whatsapp import chat_with_wa, wa_profile  # noqa: F401

from mail_index import read_emlx_images  # noqa: E402

NOTICE = "NOTICE: Lab-1 submission deadline 19 December 2026, 5 pm\nफीस जमा करने की अंतिम तिथि 20 दिसंबर"
FIXTURE = {
    "_note": "100% FAKE chats with FAKE media files for the image tests. Numbers are +91 00000 0000x only.",
    "me": {"name": "Sam Test", "phone": "+91 00000 00001"},
    "contacts": [{"name": "Riya Friend", "phone": "+91 00000 00002"},
                 {"name": "Kabir Classmate", "phone": "+91 00000 00005"}],
    "chats": [{"key": "cs", "name": "CS Section B", "group": True, "unread": 0,
               "members": ["+91 00000 00002", "+91 00000 00005"],
               "messages": [
                   {"from": "+91 00000 00005", "mins_ago": 150, "text": "dekho notice"},
                   {"from": "+91 00000 00005", "mins_ago": 149, "kind": "image", "media": "Media/cs/notice.jpg"},
                   {"from": "+91 00000 00002", "mins_ago": 140, "kind": "image", "media": "Media/cs/cat1.jpg"},
                   {"from": "+91 00000 00002", "mins_ago": 130, "kind": "image", "media": "Media/cs/cat2.jpg"},
                   {"from": "+91 00000 00002", "mins_ago": 120, "kind": "image", "media": "Media/cs/cat3.jpg"},
                   {"from": "+91 00000 00002", "mins_ago": 110, "kind": "image", "media": "Media/cs/cat4.jpg"},
                   {"from": "+91 00000 00005", "mins_ago": 100, "kind": "sticker", "emoji": "😂"},
                   {"from": "+91 00000 00002", "mins_ago": 90, "kind": "sticker", "emoji": "😂"},
                   {"from": "+91 00000 00002", "mins_ago": 80, "text": "lol ok"}]}],
}


@pytest.fixture
def fixture_file(tmp_path):
    f = tmp_path / "images.json"
    f.write_text(json.dumps(FIXTURE, ensure_ascii=False))
    return f


@pytest.fixture
def fake_ocr(monkeypatch):
    seen: list[list[str]] = []

    def run(files):
        seen.append(list(files))
        return {f: NOTICE for f in files if "notice" in f}

    monkeypatch.setattr(media, "OCR_RUNNER", run)
    monkeypatch.setattr(media, "battery_ok", lambda: True)
    return seen


def wa_chat(settings, db, wa_profile, console, tmp_path, fixture_file, steps=()):
    return chat_with_wa(settings, db, wa_profile, console, tmp_path, steps, now=AT_239.timestamp(),
                        fixture=fixture_file)


# ---------------------------------------------------------------- OCR during sync → awareness
def test_photo_text_becomes_a_deadline_and_the_file_is_untouched(settings, db, wa_profile, console, tmp_path,
                                                                 at_239, fixture_file, fake_ocr):
    chat, buf, *_ = wa_chat(settings, db, wa_profile, console, tmp_path, fixture_file)
    notice = next(tmp_path.rglob("notice.jpg"))
    before = (notice.read_bytes(), notice.stat().st_mtime_ns)
    rep = chat.awareness.sync()
    assert rep.ocr == 5 and "5 image(s) read on-device" in rep.line() and "Lab-1" not in rep.line()
    items = [i for i in chat.awareness.store.items(types=("deadline",)) if i.ref.get("ocr")]
    assert items and items[0].due.startswith("2026-12-19") and "[photo text]" in items[0].summary
    assert (notice.read_bytes(), notice.stat().st_mtime_ns) == before  # read only: never changed or moved
    assert len(list(tmp_path.rglob("*.jpg"))) == 5


def test_no_ocr_on_low_battery(settings, db, wa_profile, console, tmp_path, at_239, fixture_file, fake_ocr,
                               monkeypatch):
    monkeypatch.setattr(media, "battery_ok", lambda: False)
    chat, *_ = wa_chat(settings, db, wa_profile, console, tmp_path, fixture_file)
    rep = chat.awareness.sync()
    assert rep.ocr == 0 and fake_ocr == []


def test_photo_paths_never_reach_the_model(settings, db, wa_profile, console, tmp_path, at_239, fixture_file):
    chat, *_ = wa_chat(settings, db, wa_profile, console, tmp_path, fixture_file)
    r = chat.messaging.call("messages_read", {"channel": "whatsapp", "chat": "CS Section B", "period": "today"})
    assert "Media/" not in json.dumps(r) and "media_path" not in json.dumps(r)


# ---------------------------------------------------------------- email image attachments
def emlx(tmp_path, images):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "office@example.edu", "sam.test@example.edu", "Exam poster"
    msg.set_content("Please find attached the poster.")
    for name, data in images:
        msg.add_attachment(data, maintype="image", subtype="png", filename=name)
    msg.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf", filename="rules.pdf")
    raw = msg.as_bytes()
    f = tmp_path / "1.emlx"
    f.write_bytes(str(len(raw)).encode() + b"\n" + raw + b"<?xml version=\"1.0\"?><plist></plist>")
    return f


def test_email_image_attachments_are_read_for_ocr_only(tmp_path):
    f = emlx(tmp_path, [(f"p{i}.png", b"\x89PNG fake " + bytes([i])) for i in range(5)])
    got = read_emlx_images(f)
    assert len(got) == 3 and all(n.endswith(".png") for n, _ in got)  # max 3, images only (not the PDF)
    assert email.message_from_bytes(f.read_bytes().split(b"\n", 1)[1])  # the file is unchanged and still readable


def test_a_poster_in_a_college_email_lands_in_the_timeline(db, fake_ocr):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    now = datetime(2026, 12, 14, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    head = {"id": 7, "subject": "Exam poster", "preview": "Please find attached the poster.",
            "from_email": "office@example.edu", "from_name": "College Office", "to": ["sam.test@example.edu"],
            "date": now.isoformat()}

    def call(name, **a):
        if name == "mail_headers":
            return {"messages": [head] if a["box"] == "inbox" else []}
        if name == "mail_message":
            assert a.get("images") is True
            return {"images": [{"name": "notice.png", "b64": base64.b64encode(b"fake png").decode()}]}
        raise LookupError(name)

    store = TimelineStore(db)
    idx = Indexer(store, call, lambda n: n in ("mail_headers", "mail_message"), ("Sam",), lambda: now,
                  owner=Owner(("Sam",), ("sam.test@example.edu",), ("example.edu",)))
    idx.sync()
    dl = [i for i in store.items(types=("deadline",)) if "[image text]" in i.summary]
    assert dl and dl[0].due.startswith("2026-12-19") and dl[0].ref["trusted"]
    assert not list(__import__("core.paths", fromlist=["x"]).subdir("cache").glob("ocr-*"))  # temp files gone


# ---------------------------------------------------------------- on demand: describe, max 3, battery
class VisionBrain:
    name = "ollama"
    label = "ollama:qwen3-vl:8b-instruct"

    def __init__(self):
        self.images: list[str] = []

    def chat_step(self, messages, tools, profile, max_tokens=None):
        self.images += messages[0].get("images") or []
        yield ("text", "A printed college notice about a lab submission deadline on 19 December.")


def test_whats_in_that_photo_describes_the_latest_photo(settings, db, wa_profile, console, tmp_path, at_239,
                                                        fixture_file, monkeypatch):
    monkeypatch.setattr(media, "battery_ok", lambda: True)
    chat, buf, client, *_ = wa_chat(settings, db, wa_profile, console, tmp_path, fixture_file)
    vb = VisionBrain()
    chat.chats.vision_brain = vb
    route, args = fastlane.match_email("what's in that photo?", False)
    assert route.name == "chat_photo" and args["chat"] == "it" and args["photo"]
    chat.handle("what's in the last photo in CS Section B?")
    out = said(buf)
    assert "The latest photo in CS Section B (from Riya" in out and "college notice" in out
    assert len(vb.images) == 1 and vb.images[0].endswith("cat4.jpg") and client.calls == []
    monkeypatch.setattr(media, "battery_ok", lambda: False)
    chat.handle("what's in that photo?")
    assert "Battery is under 30 %" in said(buf) and len(vb.images) == 1


def test_a_summary_describes_at_most_3_photos_and_gives_stickers_a_mood(settings, db, wa_profile, console, tmp_path,
                                                                        at_239, fixture_file, monkeypatch):
    monkeypatch.setattr(media, "battery_ok", lambda: True)
    summary = "Kabir shared a notice about the Lab-1 deadline. Riya posted cat photos and everyone laughed."
    reading = "1. look at this notice [neutral]\n2. lol, ok [laughing]"  # pass 1 (Hinglish → English) comes first
    chat, buf, client, *_ = wa_chat(settings, db, wa_profile, console, tmp_path, fixture_file,
                                    steps=[reading, summary])
    chat.chats.model_summaries = True
    vb = VisionBrain()
    chat.chats.vision_brain = vb
    r = chat.messaging.call("messages_read", {"channel": "whatsapp", "chat": "CS Section B", "period": "today",
                                              "summary": True})
    lines = r["summary"]
    assert len(vb.images) == 3  # 5 photos: only the latest 3 described
    assert "2 sticker (mostly laughing)" in lines[0] and lines[-1].startswith("Photos: ")
    assert "Topics" not in " ".join(lines)


def test_sticker_moods():
    assert media.sticker_mood("😂") == "laughing" and media.sticker_mood("❤️") == "love"
    assert media.sticker_mood("") == "reaction"
