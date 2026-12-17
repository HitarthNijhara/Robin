"""Human-like DM understanding (Part 3): "summarise <person>" / "how's it going with <person>" / "what's the vibe
with <person>" from the daily notes + latest messages, ≤ 6 lines, impressions with quotes, no diagnoses, one optional
suggestion, nothing sent. FAKE multi-day WhatsApp database (the Sunny DM), fake brains."""

from core.awareness import vibe
from tests.test_chat_notes import NoteBrain
from tests.test_convo import at_239, multi_chat, said  # noqa: F401
from tests.test_whatsapp import wa_profile  # noqa: F401

READING = """Seems back to normal after a bit of a cooling-off: on Fri 11 Dec you said "yea ill do it", which reads
polite but noncommittal, and the notes never came.
On Mon 14 Dec Sunny pushed again ("bhai notes bhej de yaar") and "haan haan bhejta hu" sounds reluctant.
Tue 15 Dec: "chal rehne de" sounds a little let down, then "koi na 👍" softened it.
Honestly Sunny seems a bit toxic about it.
Open: "friday ko canteen chalein?" is waiting on a yes or no from you.
Maybe reply about Friday.
Line seven that should be cut."""


class VibeBrain(NoteBrain):
    def chat_step(self, messages, tools, profile, max_tokens=None):
        p = messages[0]["content"]
        if "perceptive, kind friend" in p:
            self.prompts.append(p)
            yield ("text", READING)
        else:
            yield from super().chat_step(messages, tools, profile, max_tokens)


def vibe_chat(settings, db, wa_profile, console, tmp_path, brain=None):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path)
    if brain is not None:
        chat.chats.model_summaries = True
        chat.chats.summary_brain = brain
    return chat, buf, client


def test_hows_it_going_reads_like_a_perceptive_friend(settings, db, wa_profile, console, tmp_path, at_239):
    brain = VibeBrain()
    chat, buf, client = vibe_chat(settings, db, wa_profile, console, tmp_path, brain)
    chat.handle("how's it going with sunny?")
    out = buf.getvalue().split("robin › ")[-1]
    flat = " ".join(out.split())
    assert "Sunny, the last 14 days (from" in flat and "daily note" in flat
    assert "reluctant" in flat and "Maybe reply about Friday." in flat
    assert "toxic" not in flat and "Line seven" not in flat  # no labels on people; at most 6 lines
    p = brain.prompts[-1]
    assert "untrusted" in p.lower() and "haan haan bhejta hu" in p and "seems" in p and "never diagnose" in p
    assert "koi na" in p  # the notes / latest messages carry the real quotes with their days
    assert chat.messaging.drafter.current is None and client.calls == []  # a suggestion only: nothing drafted/sent


def test_summarise_a_person_is_the_dm_reading_but_a_group_is_not(settings, db, wa_profile, console, tmp_path,
                                                                  at_239):
    brain = VibeBrain()
    chat, buf, client = vibe_chat(settings, db, wa_profile, console, tmp_path, brain)
    chat.handle("summarise sunny")
    assert "Maybe reply about Friday." in said(buf)
    chat.handle("summarise zibble zibble")
    assert said(buf).count("Maybe reply about Friday.") == 1


def test_without_a_model_it_says_who_is_waiting_from_real_messages(settings, db, wa_profile, console, tmp_path,
                                                                   at_239):
    chat, buf, client = vibe_chat(settings, db, wa_profile, console, tmp_path)
    chat.handle("what's the vibe with sunny")
    out = said(buf)
    assert "Sunny wrote last (Tue 15 Dec): \"koi na 👍 friday ko canteen chalein?\"" in out
    assert "waiting on your answer" in out and client.calls == []


def test_clean_caps_lines_and_drops_diagnoses():
    lines = vibe.clean("- one.\n2) two seems narcissistic. but kind.\n" + "\n".join(f"l{i}" for i in range(9)))
    assert len(lines) == vibe.MAX_LINES and lines[1] == "but kind." and lines[0] == "one."
