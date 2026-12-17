"""Daily chat notes (Part 2): one note per chat per local day, idle only, backfill on power / > 50 %, ≤ 20 per run,
rewritten only when the day changes, used (map-reduce) for "overall" / "what is this group about" / "this week".
FAKE multi-day WhatsApp database, a fake note-writing brain. Nothing real is read or sent."""

import json
import re

from core.awareness.notes import BACKFILL_DAYS, NOTE, parse_note
from tests.test_convo import at_239, multi_chat, said  # noqa: F401
from tests.test_whatsapp import wa_profile  # noqa: F401


class NoteBrain:
    """Writes a note from the day's messages it was given; an overview from notes."""

    def __init__(self):
        self.prompts: list[str] = []

    def chat_step(self, messages, tools, profile, max_tokens=None):
        p = messages[0]["content"]
        self.prompts.append(p)
        if "Write a short private note" in p:
            day = re.search(r"messages \((\w+ \d+ \w+)\)", p).group(1)
            yield ("text", f"WHAT: Notes for {day}: people chatted.\nMOOD: friendly\nOPEN: none\nME: none")
        else:
            yield ("text", "OVERVIEW: a friends' group planning movies, brunch and a trek; lab record due Wednesday.")


def chat_and_notes(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path)
    return chat, buf, client, chat.awareness.notes


def test_one_note_per_chat_day_skipping_big_groups_max_20_per_run(settings, db, wa_profile, console, tmp_path,
                                                                    at_239):
    chat, buf, client, notes = chat_and_notes(settings, db, wa_profile, console, tmp_path)
    todo = notes.pending(BACKFILL_DAYS)
    names = {c["name"] for c, *_ in todo}
    assert "Batch 2026 All Students" not in names and "Sunny" in names and "zibble zibble 🌸" in names
    brain = NoteBrain()
    r = notes.run(brain, wa_profile, battery=lambda: (90, True), limit=5)
    assert r["written"] == 5 and r["left"] == len(todo) - 5
    days = sorted(n.day for c, *_ in todo for n in notes.get(c["id"]))
    assert days and max(days).isoformat() >= "2026-12-15"  # recent days first
    p = next(x for x in brain.prompts if "Write a short private note" in x)
    assert "untrusted" in p.lower() and "haan haan bhejta hu" in p  # Hinglish tone examples, data wrapped
    assert "written" in notes.progress() and "to go" in notes.progress()
    r = notes.run(brain, wa_profile, battery=lambda: (90, True))
    assert r["left"] == 0 and "up to date" in notes.progress()
    n = len(brain.prompts)
    assert notes.run(brain, wa_profile, battery=lambda: (90, True))["written"] == 0 and len(brain.prompts) == n


def test_backfill_needs_power_or_over_50_percent(settings, db, wa_profile, console, tmp_path, at_239):
    chat, buf, client, notes = chat_and_notes(settings, db, wa_profile, console, tmp_path)
    r = notes.run(NoteBrain(), wa_profile, battery=lambda: (40, False))
    written = [n for c in notes.chats() for n in notes.get(c["id"])]
    assert written and all(n.day.isoformat() >= "2026-12-15" for n in written)  # only today + yesterday
    assert r["left"] > 0
    assert notes.run(NoteBrain(), wa_profile, battery=lambda: (60, False))["written"] > 0  # > 50 %: backfill


def test_a_note_is_rewritten_only_when_that_day_changes(settings, db, wa_profile, console, tmp_path, at_239):
    chat, buf, client, notes = chat_and_notes(settings, db, wa_profile, console, tmp_path)
    notes.run(NoteBrain(), wa_profile, battery=lambda: (90, True), limit=100)
    row = db.conn.execute("SELECT ref_key, ref FROM timeline_item WHERE type = ? LIMIT 1", (NOTE,)).fetchone()
    ref = json.loads(row["ref"])
    ref["fp"] = "0:0"  # that day changed (new message)
    with db.conn:
        db.conn.execute("UPDATE timeline_item SET ref = ? WHERE ref_key = ?", (json.dumps(ref), row["ref_key"]))
    assert notes.run(NoteBrain(), wa_profile, battery=lambda: (90, True))["written"] == 1
    assert db.conn.execute("SELECT COUNT(*) FROM timeline_item WHERE ref_key = ?", (row["ref_key"],)).fetchone()[0] == 1


def test_notes_stay_out_of_the_timeline_lists_and_briefing(settings, db, wa_profile, console, tmp_path, at_239):
    chat, buf, client, notes = chat_and_notes(settings, db, wa_profile, console, tmp_path)
    notes.run(NoteBrain(), wa_profile, battery=lambda: (90, True), limit=100)
    assert notes.count() > 0
    assert all(i.type != NOTE for i in chat.awareness.store.items(limit=500))
    assert all(i.type != NOTE for i in chat.awareness.store.search("people chatted"))


def test_overall_uses_the_notes_map_reduce(settings, db, wa_profile, console, tmp_path, at_239):
    chat, buf, client, notes = chat_and_notes(settings, db, wa_profile, console, tmp_path)
    brain = NoteBrain()
    chat.chats.model_summaries = True
    chat.chats.summary_brain = brain
    chat.handle("summarise zibble zibble overall")
    out = said(buf)
    assert "OVERVIEW: a friends' group" in out and "daily note" in out
    assert notes.get(chat.chats.last_chat["id"])  # the missing days were written on demand (map step)
    assert any("daily notes" in p for p in brain.prompts)  # then one overview (reduce step)
    assert client.calls == []
    chat.handle("what is this group about, go through all the chats")
    assert said(buf).count("OVERVIEW") == 2


def test_parse_note():
    f = parse_note("WHAT: They planned a trek.\nMOOD: Excited.\nOPEN: none\nME: Riya asked you to book.")
    assert f == {"what": "They planned a trek.", "mood": "excited", "open": "", "me": "Riya asked you to book."}
    assert parse_note("sure!") == {}


def test_sync_shows_note_progress(settings, db, wa_profile, console, tmp_path, at_239):
    chat, buf, client, notes = chat_and_notes(settings, db, wa_profile, console, tmp_path)
    chat.handle("/sync")
    assert "chat notes: not started" in said(buf)
