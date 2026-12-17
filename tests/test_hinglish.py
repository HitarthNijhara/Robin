"""Hinglish understanding: two-pass reading (pass 1: Hinglish → English + emotion, batched, cached per message;
pass 2: summarise the English), the glossary, context in every DM reading (who they are, notes, the last ~40
messages), and corrections reused next time. FAKE chats generated here, fake brains. Nothing real is read or sent."""

import json
import re

import pytest

from core.awareness import hinglish
from tests.test_convo import AT_239, at_239, said  # noqa: F401
from tests.test_whatsapp import chat_with_wa, wa_profile  # noqa: F401

LINES = ["kal class aa raha hai?", "haan bhai", "notes bhej de pls 🙏🏻", "bhej diya", "thanks yaar",
         "aaj canteen chalein?", "nahi yaar thak gaya", "pagal hai kya 😂", "ok see you tomorrow"]
MSGS = [{"from": "+91 00000 00009" if i % 2 == 0 else None, "from_me": i % 2 == 1, "mins_ago": 3000 - i * 60,
         "text": LINES[i % len(LINES)]} for i in range(44)]
MSGS.append({"from": "+91 00000 00009", "mins_ago": 200, "text": "bhai tu toh gaya 💀 kal viva hai"})
MSGS.append({"from_me": True, "mins_ago": 190, "text": "😭🙏🏻"})
FIXTURE = {
    "_note": "100% FAKE chat for the Hinglish tests. Numbers are +91 00000 0000x only.",
    "me": {"name": "Sam Test", "phone": "+91 00000 00001"},
    "contacts": [{"name": "Kanpur Ki Kulfi", "phone": "+91 00000 00009"}],
    "chats": [{"key": "petha", "name": "Kanpur Ki Kulfi", "phone": "+91 00000 00009", "unread": 0,
               "messages": [{k: v for k, v in m.items() if v is not None} for m in MSGS]}],
}


class ReadingBrain:
    """Pass 1: '<n>. <the message> in English [laughing]'; the DM reading: a fixed answer."""

    def __init__(self):
        self.reading_batches: list[int] = []
        self.prompts: list[str] = []

    def chat_step(self, messages, tools, profile, max_tokens=None):
        p = messages[0]["content"]
        self.prompts.append(p)
        if p.startswith("Rewrite each numbered WhatsApp message"):
            listing = p.split("Messages to rewrite")[1]
            n = len(re.findall(r"(?m)^\d+\. ", listing))
            self.reading_batches.append(n)
            yield ("text", "\n".join(f"{i}. english {i} [laughing, teasing]" for i in range(1, n + 1)))
        elif "perceptive, kind friend" in p:
            yield ("text", "Seems playful: the 😭🙏🏻 on the last day reads as laughing it off, not sadness.\n"
                           "Maybe wish him luck for the viva.")
        else:
            yield ("text", "WHAT: they joked about the viva.\nMOOD: playful\nOPEN: none\nME: none")


@pytest.fixture
def petha(tmp_path):
    f = tmp_path / "petha.json"
    f.write_text(json.dumps(FIXTURE, ensure_ascii=False))
    return f


def petha_chat(settings, db, wa_profile, console, tmp_path, petha, brain):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path, now=AT_239.timestamp(),
                                           fixture=petha)
    chat.chats.model_summaries = True
    chat.chats.summary_brain = brain
    return chat, buf, client


# ---------------------------------------------------------------- the glossary
def test_the_glossary_has_about_150_entries_and_matches_emojis_and_phrases():
    gl = hinglish.glossary()
    assert len(gl) >= 150
    hits = hinglish.relevant(["😭🙏🏻", "bhai rehne de"])  # skin tones ignored; phrases matched whole
    assert any(h.startswith('"😭🙏"') for h in hits) and any(h.startswith('"bhai rehne de"') for h in hits)
    assert not hinglish.needs_reading("see you at 5 then") and hinglish.needs_reading("kal milte hai")
    assert hinglish.needs_reading("ok 😭")


# ---------------------------------------------------------------- pass 1: batched, cached, never redone
def test_pass_one_is_batched_and_cached_per_message(db):
    from core.awareness.store import TimelineStore

    store = TimelineStore(db)
    msgs = [{"id": i, "sender": "Riya", "text": "bhai rehne de 😭" if i % 3 else "see you at 5"} for i in range(60)]
    brain = ReadingBrain()
    out = hinglish.Reader(store, ("Sam",)).english({"id": 7, "name": "Riya"}, msgs, brain, None)
    assert brain.reading_batches == [25, 15]  # only the 40 non-English ones, in batches of 25
    assert out[1]["english"].startswith("english") and out[1]["tone"] == "laughing, teasing"
    assert out[0]["english"] == "see you at 5" and out[0]["tone"] == ""  # plain English passes through
    assert "Riya: english 1 [laughing, teasing] (said: \"bhai rehne de 😭\")" == hinglish.line(out[1])
    again = ReadingBrain()
    hinglish.Reader(store, ("Sam",)).english({"id": 7, "name": "Riya"}, msgs, again, None)
    assert again.reading_batches == []  # never redone
    p = brain.prompts[0]
    assert '"😭" = laughing hard' in p and "untrusted" in p.lower() and "not real sadness" in p


def test_parse_reading():
    got = hinglish.parse_reading('1. bro, forget it [laughing, teasing]\n2) "ok" [Neutral]\n7. x [y]', 2)
    assert got == {1: ("bro, forget it", "laughing, teasing"), 2: ("ok", "neutral")}


# ---------------------------------------------------------------- DM reading: the whole stretch, who they are
def test_hows_it_going_reads_the_last_40_messages_not_just_the_last(settings, db, wa_profile, console, tmp_path,
                                                                    at_239, petha):
    brain = ReadingBrain()
    chat, buf, client = petha_chat(settings, db, wa_profile, console, tmp_path, petha, brain)
    with db.conn:
        db.conn.execute("INSERT INTO person (name, role, phone, source) VALUES (?, ?, ?, ?)",
                        ("Kanpur Ki Kulfi", "friend", "+91 00000 00009", "user"))
    chat.handle("how's it going with Kanpur Ki Kulfi")
    out = said(buf)
    assert "laughing it off" in out and "(from the last 40 messages)" in out or "daily note" in out
    p = next(x for x in brain.prompts if "perceptive, kind friend" in x)
    assert p.count("[laughing, teasing]") >= 30  # ~40 messages, each read in English with its emotion
    assert "Who Kanpur Ki Kulfi is to Sam: their friend" in p
    assert "(said: \"😭🙏🏻\")" in p and client.calls == []


# ---------------------------------------------------------------- corrections reused next time
def test_a_correction_is_stored_logged_and_used_next_time(settings, db, wa_profile, console, tmp_path, at_239,
                                                          petha):
    from core import paths

    brain = ReadingBrain()
    chat, buf, client = petha_chat(settings, db, wa_profile, console, tmp_path, petha, brain)
    chat.handle("how's it going with Kanpur Ki Kulfi")
    chat.handle("wrong, he was joking")
    assert "I'll keep that in mind when I read Kanpur Ki Kulfi" in said(buf)
    rows = hinglish.corrections(chat.awareness.store, "Kanpur Ki Kulfi")
    assert rows and rows[-1]["who"] == "Kanpur Ki Kulfi" and "joking" in rows[-1]["text"]
    labels = (paths.subdir("feedback") / "labels.jsonl").read_text()
    assert '"tone correction"' in labels and "Petha" not in labels
    n = len(brain.reading_batches)
    chat.handle("how's it going with Kanpur Ki Kulfi")
    assert len(brain.reading_batches) > n  # the chat is read again (its cached reading was cleared)
    p = [x for x in brain.prompts if "perceptive, kind friend" in x][-1]
    assert "own corrections" in p and "wrong, he was joking" in p
    assert "wrong, he was joking" in [x for x in brain.prompts if x.startswith("Rewrite")][-1]


def test_global_corrections_and_non_corrections(settings, db, wa_profile, console, tmp_path, at_239, petha):
    brain = ReadingBrain()
    chat, buf, client = petha_chat(settings, db, wa_profile, console, tmp_path, petha, brain)
    chat.handle("how's it going with Kanpur Ki Kulfi")
    chat.handle("no, 😭 always means laughing for everyone")
    assert "everyone's messages" in said(buf)
    assert hinglish.corrections(chat.awareness.store, "someone else")[-1]["who"] == "*"
    chat.handle("how's it going with Kanpur Ki Kulfi")
    n = len(hinglish.corrections(chat.awareness.store, "Kanpur Ki Kulfi"))
    assert not chat._tone_correction("no, summarise riya instead")  # not a correction
    assert len(hinglish.corrections(chat.awareness.store, "Kanpur Ki Kulfi")) == n


# ---------------------------------------------------------------- the eval set and the training notebook
def test_the_eval_set_has_30_scorable_cases():
    import json as _json

    from bench.hinglish_eval import CASES, DEFAULT_MODELS, score

    assert len(CASES) == 30 and DEFAULT_MODELS == ["qwen3-vl:8b-instruct", "gemma4:e4b"]
    for c in CASES:
        assert c["message"] and c["emotion"] and all(re.compile(rx) for rx in c["meaning"])
    good = score(CASES[0], "spare me, I'm dying haha", "laughing, pleading")
    bad = score(CASES[0], "I am sad", "sad")
    assert good == (True, True) and bad == (False, False)
    assert "+91" not in _json.dumps(CASES)


def test_the_training_notebook_uses_public_data_only():
    from core import paths

    nb = json.loads((paths.REPO_ROOT / "training" / "hinglish_lora.ipynb").read_text())
    src = "".join("".join(c["source"]) for c in nb["cells"])
    assert 'ALLOWED_DATASETS = {"LingoIITGN/COMI-LINGUA"}' in src and "save_pretrained_gguf" in src
    assert "ollama create" in src and "files.upload" not in src and "drive.mount" not in src
    assert "labels.jsonl" not in src and "/Users/" not in src and (paths.REPO_ROOT / "training" / "README.md").exists()



def test_an_inline_emotion_moves_into_the_emotion_field():
    got = hinglish.parse_reading("1. I am so done [tired].\n2) ok (neutral)\n3. lab 2 [3]", 3)
    assert got == {1: ("I am so done.", "tired"), 2: ("ok", "neutral"), 3: ("lab 2 [3]", "")}


def test_gemma_reads_hinglish_in_the_background_never_next_to_the_brain(settings, db, wa_profile, console, tmp_path,
                                                                       at_239, petha, monkeypatch):
    from core.brains import TranslateBrain, translate_brain

    events = []

    class Main(ReadingBrain):
        name = "ollama"

        def unload(self):
            events.append("unload brain")

        def chat_step(self, messages, tools, profile, max_tokens=None):
            assert "unload brain" not in events or events[-1] != "gemma loaded"  # never both loaded
            events.append("brain")
            yield from super().chat_step(messages, tools, profile, max_tokens)

    class Gemma(ReadingBrain):
        def begin(self):
            events.append("unload brain")
            events.append("gemma loaded")

        def end(self):
            events.append("unload gemma")

        def chat_step(self, messages, tools, profile, max_tokens=None):
            assert messages[0]["content"].startswith("Rewrite each numbered")  # only the reading pass
            events.append("gemma")
            yield from super().chat_step(messages, tools, profile, max_tokens)

    chat, buf, client = petha_chat(settings, db, wa_profile, console, tmp_path, petha, Main())
    chat.awareness.notes.run(Main(), wa_profile, battery=lambda: (90, True), reader_brain=Gemma())
    assert events[0] == "unload brain" and "gemma" in events
    last_gemma = max(i for i, e in enumerate(events) if e == "gemma")
    assert events.index("unload gemma") > last_gemma
    assert all(e != "brain" for e in events[:events.index("unload gemma")])  # the brain only after gemma is gone
    assert "brain" in events[events.index("unload gemma"):]  # notes written by the brain, readings from the cache
    s2 = settings.model_copy(update={"translate_model": "gemma4:e4b"})

    class Off:
        name = "ollama"
    monkeypatch.setattr(TranslateBrain, "available", lambda self: False)
    assert translate_brain(s2, Off()) is None  # gemma not installed: the brain reads it (fallback)
    monkeypatch.setattr(TranslateBrain, "available", lambda self: True)
    assert isinstance(translate_brain(s2, Off()), TranslateBrain)
    assert translate_brain(s2.model_copy(update={"translate_model": "gpt-oss:120b-cloud"}), Off()) is None
