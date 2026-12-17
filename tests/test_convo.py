"""Step 6.5 B: the conversation tracker. FAKE multi-day WhatsApp database (fixtures/whatsapp/multiday.json, built at
02:39 on Wed 16 Dec 2026 IST, the time of the user's real failed run) and the clock frozen there. Every follow-up is
resolved in code: the model is never called (ScriptedClient with no steps)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from core import convo, days, fastlane
from core.convo import ConversationState, Topic
from tests.test_whatsapp import ROOT, chat_with_wa, wa_profile  # noqa: F401

IST = ZoneInfo("Asia/Kolkata")
AT_239 = datetime(2026, 12, 16, 2, 39, tzinfo=IST)
WED = AT_239.date()
MULTI = ROOT / "fixtures" / "whatsapp" / "multiday.json"


@pytest.fixture
def at_239(monkeypatch):
    monkeypatch.setenv("ROBIN_TIMEZONE", "Asia/Kolkata")
    import core.when

    monkeypatch.setattr(core.when, "now_local", lambda tz=None: AT_239)
    return AT_239


def multi_chat(settings, db, profile, console, tmp_path, steps=()):
    return chat_with_wa(settings, db, profile, console, tmp_path, steps, now=AT_239.timestamp(), fixture=MULTI)


def said(buf) -> str:
    return " ".join(buf.getvalue().split())


# ---------------------------------------------------------------- dates (B2)
def test_bare_weekday_is_the_most_recent_past_one_for_past_things():
    assert days.find_past("monday?", WED)[0] == [date(2026, 12, 14)]
    assert days.find_past("what happened on wednesday", WED)[0] == [date(2026, 12, 9)]  # not today
    assert days.find_past("sunday", WED)[0] == [date(2026, 12, 13)]


def test_weekday_for_future_things_is_the_next_one(monkeypatch):
    monkeypatch.setenv("ROBIN_TIMEZONE", "Asia/Kolkata")
    from core.when import parse

    w = parse("monday at 5 pm", AT_239)
    assert w is not None and w.start.date() == date(2026, 12, 21)  # remind me / schedule: NEXT Monday


def test_days_are_local_midnight_to_midnight_and_never_overlap():
    a = days.bounds(date(2026, 12, 15), IST)
    b = days.bounds(date(2026, 12, 14), IST)
    assert a == ("2026-12-15T00:00:00+05:30", "2026-12-16T00:00:00+05:30")
    assert b[1] == a[0]  # Monday ends exactly where Tuesday starts: no shared messages


def test_relative_follow_ups_move_from_the_range_being_discussed():
    tue = [date(2026, 12, 15)]
    assert days.relative("the day before", tue, WED) == [date(2026, 12, 14)]
    assert days.relative("the day before this day", [date(2026, 12, 14)], WED) == [date(2026, 12, 13)]
    assert days.relative("previous 2 days", [date(2026, 12, 13)], WED) == [date(2026, 12, 11), date(2026, 12, 12)]
    assert days.relative("the day after", [WED], WED) is None  # never the future


def test_resolver_needs_a_topic_and_recognises_follow_ups():
    st = ConversationState()
    assert convo.resolve("what about the day before", st, WED) is None  # nothing discussed yet
    st.on_chat("zibble zibble 🌸", [date(2026, 12, 15)])
    assert convo.resolve("what about the day before", st, WED).days == [date(2026, 12, 14)]
    assert convo.resolve("monday?", st, WED).days == [date(2026, 12, 14)]
    assert convo.resolve("and last week?", st, WED).days[0] == date(2026, 12, 7)
    sw = convo.resolve("what about Riya?", st, WED)
    assert sw.kind == "switch" and sw.name == "Riya" and sw.days == [date(2026, 12, 15)]
    assert convo.resolve("read it", st, WED).kind == "read"
    assert convo.resolve("reply to that saying ok see you", st, WED).text == "ok see you"
    assert convo.resolve("what's the weather like in Delhi tomorrow?", st, WED) is None
    st2 = ConversationState(topic=Topic("email", "lab report", "email"))
    assert convo.resolve("what about the time?", st2, WED) is None


def test_between_midnight_and_4am_the_date_is_always_stated():
    assert convo.say_days([date(2026, 12, 15)], WED, 2) == "Tue 15 Dec"
    assert convo.say_days([date(2026, 12, 15)], WED, 9) == "yesterday (Tue 15 Dec)"


# ---------------------------------------------------------------- the real 2:39 AM sequence (B1, B2, B4)
def test_the_zibble_zibble_follow_up_sequence_at_2_39_am(settings, db, wa_profile, console, tmp_path, at_239):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path)

    def step(line: str) -> str:
        n = len(buf.getvalue())
        chat.handle(line)
        return " ".join(buf.getvalue()[n:].split())

    out = step("summarise zibble zibble group chat's yesterday's messages")
    assert "Tue 15 Dec:" in out and "GPA" in out and "Mon 14 Dec" not in out
    out = step("what about the day before")
    assert "Mon 14 Dec:" in out and "lab record" in out and "GPA" not in out  # no overlap with Tuesday
    out = step("the day before this day")
    assert "Sun 13 Dec:" in out and "brunch" in out and "GPA" not in out
    out = step("previous 2 days")
    assert "Fri 11 Dec:" in out and "Sat 12 Dec:" in out and out.index("Fri 11 Dec") < out.index("Sat 12 Dec")
    assert "trek" in out and "Sun 13 Dec" not in out
    out = step("monday?")
    assert "Mon 14 Dec:" in out and "20 December" not in out
    out = step("what about Riya?")
    assert "Riya Friend" in out and "Mon 14 Dec:" in out
    assert client.calls == []  # every one resolved in code, with real reads


def test_today_at_2am_says_nothing_since_midnight_instead_of_a_rolling_day(settings, db, wa_profile, console,
                                                                         tmp_path, at_239):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path)
    r = chat.messaging.call("messages_read", {"channel": "whatsapp", "chat": "zibble zibble", "period": "today",
                                              "summary": True})
    assert r["count"] == 0 and "Wed 16 Dec" in r["period"] and "Tue 15 Dec" in r["period"]


def test_multi_day_request_gives_one_block_per_day_from_real_reads(settings, db, wa_profile, console, tmp_path,
                                                                   at_239):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path)
    chat.handle("summarise zibble zibble last 3 days")
    out = said(buf)
    for d in ("Mon 14 Dec:", "Tue 15 Dec:", "Wed 16 Dec: nothing."):
        assert d in out
    assert client.calls == []


def test_the_model_can_pass_the_users_words_and_code_works_out_the_dates(settings, db, wa_profile, console,
                                                                        tmp_path, at_239):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path)
    r = chat.messaging.call("messages_read", {"channel": "whatsapp", "chat": "zibble zibble",
                                              "when": "the day before Tue 15 Dec"})
    assert r["dates"] == ["2026-12-14"]
    r = chat.messaging.call("messages_read", {"channel": "whatsapp", "chat": "zibble zibble", "when": "Monday"})
    assert r["dates"] == ["2026-12-14"]


def test_route_extracts_days_before_matching(at_239):
    route, args = fastlane.match_email("summarise zibble zibble group chat's yesterday's messages", False, WED)
    assert route.name == "chat_summary" and args["days"] == ["2026-12-15"] and "period" not in args
    route, args = fastlane.match_email("what did riya say on monday", False, WED)
    assert route.name == "chat_said" and args["days"] == ["2026-12-14"] and args["summary"] is False


# ---------------------------------------------------------------- data-claim guard (B3)
def test_claims_without_a_tool_are_hidden_then_refused(settings, db, wa_profile, console, tmp_path, at_239):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path,
                                         ["Kabir asked about the GPA question.", "There are no saved messages."])
    chat.handle("did kabir ask me anything in the group on friday?")
    out = said(buf)
    assert "GPA" not in out and "no saved messages" not in out and "I haven't checked that yet." in out
    assert len(client.calls) == 2  # the reminder retry happened


def test_a_claim_then_a_real_read_shows_only_the_read(settings, db, wa_profile, console, tmp_path, at_239):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path, [
        "You have 3 new messages.",
        [("messages_read", {"channel": "whatsapp", "chat": "cs101", "when": "Tuesday"})],
        "Kabir posted the Assignment 4 deadline (Fri 18 Dec)."])
    chat.handle("did anyone in cs101 post a deadline on tuesday?")
    out = said(buf)
    assert "3 new messages" not in out and "Assignment 4" in out


def test_general_questions_and_answers_without_claims_still_pass(settings, db, wa_profile, console, tmp_path):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path,
                                         ["A deadline is the latest time something can be handed in."])
    chat.handle("explain what a deadline means in simple words")
    assert "A deadline is the latest" in said(buf) and len(client.calls) == 1


def test_claim_detector():
    from core.agent import claims_data

    for t in ("You have 3 new emails.", "There are no messages from Riya.", "Nothing saved about that.",
              "Riya said she'd be late.", "Your calendar is clear tomorrow."):
        assert claims_data(t), t
    for t in ("You said Monday, so I'll look then.", "I can check WhatsApp for you.", "An email is a message."):
        assert not claims_data(t), t


def test_what_did_the_group_talk_about_on_a_day(settings, db, wa_profile, console, tmp_path, at_239):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path)
    chat.handle("what did the zibble zibble group talk about on 14 dec?")
    out = said(buf)
    assert "Mon 14 Dec:" in out and "lab record" in out and client.calls == []
