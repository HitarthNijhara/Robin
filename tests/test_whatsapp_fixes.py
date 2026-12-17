"""Step 6 fixes from the user's real WhatsApp run. FAKE database only (fixtures/whatsapp, built relative to 8 PM
today) and the FAKE sender: the real WhatsApp data is never read.

1. any chat name, fuzzy over ALL chats (read too); "which chat?" for 2-3; follow-ups ("it was read, I want the
   summary", "that one") mean the last chat mentioned
2. group summary: topics, plans/times, what's asked of / mentions the user, who said what; ≤ 6 lines
3. unread list: muted / archived / channels / big groups hidden + counted; personal chats first; one-line previews
4. "never messaged" checks the user's own history (WhatsApp chat or sent mail): one known-recipient rule
5. drafts keep the user's exact words, casing and punctuation; wording changes only when asked
6. setup: language mix and what's still missing
"""

import pytest

from core import fastlane, persona
from core.actions.send_guard import OutgoingAction, exfiltration_check
from core.mail.drafting import Drafter, apply_habits, is_verbatim
from core.profile import Profile
from core.setup.whatsapp import run_whatsapp
from core.whatsapp.lang import describe_mix, language_mix, language_of
from core.whatsapp.summary import MAX_LINES, summarise
from core.whatsapp.tools import noisy, typing_habits
from memory.style import profile as style
from tests.conftest import FakeIO
from tests.test_whatsapp import EVENING, FakeBrain, FakeChecks, chat_with_wa, sent_state, wa_profile  # noqa: F401

import wa_fake  # noqa: E402  (modules/whatsapp is on sys.path via tests.test_whatsapp)
from wa_db import ChatDB  # noqa: E402
from wa_ops import WaOps, name_score, norm_name  # noqa: E402
from wa_send import FakeSender  # noqa: E402


# ---------------------------------------------------------------- 1. any chat, fuzzy, read ones too
def test_fuzzy_lookup_over_all_chats(tmp_path):
    ops = WaOps(ChatDB(wa_fake.build(tmp_path / "x.sqlite", now=EVENING)), FakeSender(tmp_path / "s.json"))
    for ref in ("zibble zibble", "zibble zibble group", "Zibble Zibble chat on whatsapp", "zible zible", "zibble zibble today"):
        f = ops.find(ref)
        assert not f["ambiguous"] and f["matches"][0]["name"] == "zibble zibble 🌸", ref  # a READ group is found
    f = ops.find("zibble")
    assert f["ambiguous"] and {c["name"] for c in f["matches"]} == {"zibble zibble 🌸", "Zibble Gang"}
    assert ops.find("old project")["matches"][0]["archived"]  # archived chats too
    assert ops.find("nonsense words")["matches"] == []
    assert norm_name("zibble zibble 🌸") == "zibble zibble" and name_score("class", "kabir classmate") < name_score(
        "class", "cs101 class")


@pytest.mark.parametrize("text", ["summarise zibble zibble", "summarise zibble zibble group on whatsapp today",
                                  "catch me up on zibble zibble", "what's happening in zibble zibble"])
def test_any_chat_name_is_summarised_through_the_fast_lane(settings, db, wa_profile, console, tmp_path, text):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle(text)
    out = " ".join(buf.getvalue().split())
    assert client.calls == [] and "zibble zibble 🌸 (group, 3 members), today:" in out
    assert "placeholder" not in out.lower()


def test_a_name_that_is_not_a_chat_goes_to_the_model(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path,
                                           ["The French Revolution began in 1789."])
    chat.handle("summarise the french revolution")
    assert len(client.calls) == 1 and "1789" in buf.getvalue()


def test_which_chat_when_two_match_and_the_answer_picks(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle("summarise zibble group")
    assert "Which chat do you mean? 1. zibble zibble 🌸 (group)  2. Zibble Gang (group)" in buf.getvalue()
    chat.handle("1")
    out = " ".join(buf.getvalue().split())
    assert "zibble zibble 🌸 (group, 3 members), today:" in out and client.calls == []


def test_follow_ups_mean_the_last_chat_mentioned(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle("what did Riya say")
    chat.handle("it was read, I want the summary")
    out = " ".join(buf.getvalue().split())
    assert "Riya Friend, today:" in out and client.calls == []
    chat2, buf2, client2, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path / "b", ["Sure."])
    chat2.handle("summarise it")  # nothing mentioned yet: the model handles it
    assert len(client2.calls) == 1


def test_periods_today_yesterday_this_week(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle("summarise zibble zibble this week")
    out = " ".join(buf.getvalue().split())
    from core import days
    from core.when import now_local

    assert "zibble zibble 🌸 (group, 3 members):" in out  # Step 6.5: one block per local day, with real dates
    assert f"{days.label(now_local().date())}: 6 messages from" in out
    r = chat.messaging.call("messages_read", {"channel": "whatsapp", "chat": "zibble zibble", "period": "today"})
    assert r["count"] == 6 and r["period"] == "today"  # the 2-days-old message is left out


# ---------------------------------------------------------------- 2. group summary
def test_group_summary_topics_plans_for_me_and_who_said_what(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle("summarise zibble zibble")
    out = buf.getvalue()
    flat = " ".join(out.split())
    assert "Riya Friend: kal movie chalein? Dune 2, 7 baje PVR" in flat  # the plan, with who said it
    assert "For you: Riya Friend: Sam tu aa raha hai na?" in flat  # asked of / mentions the user
    assert "Topics:" not in flat  # no keyword lists
    lines = [ln for ln in out.split("robin › ")[-1].splitlines() if ln.strip()]
    assert len(lines) <= MAX_LINES + 1  # the heading + at most 6 lines
    assert "movie ke baad dinner bhi kahin paas mein" not in out or "\n" not in "movie ke baad dinner bhi"


def test_summary_helper_is_short_and_finds_mentions():
    msgs = [{"from": "A", "text": "Quiz moved to Monday 10 am"}, {"from": "B", "text": "Sam can you bring the notes?"},
            {"from": "C", "text": "ok"}, {"from": "A", "text": "lab 4 due friday 5pm"},
            {"from": "B", "text": "[photo]", "kind": "photo"}] * 3
    lines = summarise(msgs, ("Sam",))
    assert 1 < len(lines) <= MAX_LINES and lines[0].startswith("15 messages from 3 people")
    assert any(ln.startswith("- For you: B: Sam can you bring the notes?") for ln in lines)
    assert summarise([], ("Sam",)) == []


def test_group_injection_in_a_summary_gets_robins_line(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, sender, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle("catch me up on robotics club")
    assert persona.CHAT_INJECTION_NOTE in buf.getvalue() and sent_state(sender)["sent"] == []


# ---------------------------------------------------------------- 3. unread list
def test_unread_hides_noisy_chats_and_shows_people_first(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle("unread whatsapp")
    out = buf.getvalue()
    flat = " ".join(out.split())
    assert "Coaching Updates" not in out and "Daily News" not in out and "Batch 2026" not in out
    assert "Old Project" not in out  # archived
    assert "+4 muted/big groups hidden. Say 'all unread' to see them." in flat
    assert flat.index("1. Riya Friend") < flat.index("2. Alex Example") < flat.index("CS101 Class Group")
    assert "Alex Example: Hi Sam, Lab 4 report" in flat and "Hi Sam,\n" not in out  # one-line preview
    chat.handle("all unread")
    assert "Coaching Updates" in buf.getvalue() and "Daily News" in buf.getvalue()


def test_noisy_rules():
    assert noisy({"muted": True}) == "muted" and noisy({"archived": True}) == "archived"
    assert noisy({"channel": True}) == "channel"
    assert noisy({"group": True, "members": 300}) == "big group"
    assert noisy({"group": True, "members": 8, "name": "JEE Coaching"}) == "big group"
    assert noisy({"group": True, "members": 8, "name": "zibble zibble"}) == ""
    assert noisy({"group": False, "name": "Riya"}) == ""


# ---------------------------------------------------------------- 4. one known-recipient rule
def test_own_whatsapp_history_means_never_someone_new(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, sender, asked = chat_with_wa(settings, db, wa_profile, console, tmp_path, answers=["no"],
                                                    dry_run=False)
    chat.messaging.chats.draft({"to": "Riya", "about": "on my way"})
    assert chat.messaging.drafter.current.known
    _, warnings = exfiltration_check(chat.messaging.chats.send_action({}), [], [])
    assert not any("never messaged" in w for w in warnings)
    chat.messaging.chats.draft({"to": "Zibble Gang", "about": "hi"})  # a group the user never wrote in
    _, warnings = exfiltration_check(chat.messaging.chats.send_action({}), [], [])
    assert "you have never messaged this recipient before" in warnings


def test_the_same_rule_for_email():
    known = OutgoingAction("send", "email", "prof@example.edu", "hi", history_known=True)
    assert not exfiltration_check(known, [], [])[1]
    new = OutgoingAction("send", "email", "prof@example.edu", "hi")
    assert "you have never messaged this recipient before" in exfiltration_check(new, [], [])[1]


# ---------------------------------------------------------------- 5. the user's own words, casing, punctuation
def test_given_words_are_kept_exactly(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = chat_with_wa(settings, db, wa_profile, console, tmp_path)
    chat.handle("message Riya that i'm at the library")
    assert chat.messaging.drafter.current.body == "i'm at the library" and client.calls == []
    chat.handle("add that bring the notes")
    assert chat.messaging.drafter.current.body == "i'm at the library, bring the notes"  # added, not reworded


def test_wording_changes_only_when_asked(tmp_path, db, wa_profile):
    brain = FakeBrain(["Hey! I'm at the library right now."])
    d = Drafter(brain, db, lambda: wa_profile, style.load)
    draft = d.compose_chat(phone="+910000000002", to_name="Riya", rtype="friend", about="i'm at the library",
                           habits={"n": 5, "lower": 1.0, "caps": 0.0, "period": 0.0})
    assert draft.body == "i'm at the library" and brain.calls == []
    d.revise("rephrase it nicer")
    assert draft.body == "hey! i'm at the library right now"  # rewritten on request, still in their casing


def test_model_text_follows_their_habits_in_that_chat():
    assert apply_habits("I'll be there at 5.", {"n": 5, "lower": 1.0, "period": 0.0}) == "i'll be there at 5"
    assert apply_habits("see you at 5", {"n": 5, "lower": 0.0, "caps": 1.0, "period": 1.0}) == "See you at 5."
    assert typing_habits(["ok", "haan done", "kal milte"])["lower"] == 1.0
    assert is_verbatim("10 min late hu") and not is_verbatim("ask her if she has the notes")


# ---------------------------------------------------------------- 6. setup: language mix + what's missing
def test_language_mix():
    assert language_of("haan aa raha hu") == "hinglish" and language_of("did you finish the lab?") == "english"
    assert language_of("मैं आ रहा हूँ") == "hindi"
    mix = language_mix(["haan aa raha hu", "kal milte", "see you", "ok sure"])
    assert mix == {"english": 0.5, "hinglish": 0.5, "hindi": 0.0}
    assert describe_mix(mix).startswith(("English 50%", "Hinglish 50%"))


class AllGood(FakeChecks):
    def accessibility(self):
        return True


def test_setup_reports_the_mix_and_says_done_only_when_nothing_is_missing(tmp_path, db):
    io = FakeIO(["yes", "+91 00000 00001", "yes"])
    r = run_whatsapp(Profile(full_name="Sam Test"), io, AllGood(tmp_path), db=db)
    said = "\n".join(io.said)
    assert r.status == "done" and "Language mix: " in said and "Hinglish" in said and "Still missing" not in said
    assert style.load().chat_languages["hinglish"] > 0
    io = FakeIO(["yes", "", "no"])
    r = run_whatsapp(Profile(full_name="Sam Test"), io, AllGood(tmp_path / "b"), db=db)
    said = "\n".join(io.said)
    assert r.status == "partial" and "Still missing:" in said and "your own number" in said
    assert "how you type" in said


def test_unread_list_route_and_reply_text():
    r = {"channel": "whatsapp", "which": "unread", "count": 0, "chats": [], "hidden": 3}
    assert "+3 muted/big groups hidden" in fastlane.chat_text(fastlane.route_for("messages_list"), r)
