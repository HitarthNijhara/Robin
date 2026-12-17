"""Two routing leftovers from the bench (fast lane, no model for the routing). FAKE mailbox + FAKE WhatsApp only.

1. "email / mail / write to <person> that …" with no email open is ALWAYS a new email, never a reply.
2. "did anyone message me on whatsapp yesterday?" → messages_list(channel=whatsapp) for that local day.
"""

from datetime import date

import pytest

from core import fastlane
from tests.test_convo import at_239, multi_chat, said  # noqa: F401
from tests.test_mail import me_profile  # noqa: F401 (fixture)
from tests.test_people_and_summaries import chat_with_mail
from tests.test_whatsapp import wa_profile  # noqa: F401

WED = date(2026, 12, 16)


@pytest.mark.parametrize("line,to,about", [
    ("email Prof Rao that I'll miss class tomorrow", "Prof Rao", "I'll miss class tomorrow"),
    ("mail my professor saying I am sick today", "my professor", "I am sick today"),
    ("write to the TA asking for an extension on lab 3", "the TA", "asking for an extension on lab 3"),
    ("send an email to Riya about the trek plan", "Riya", "the trek plan"),
    ("please email alex.ta@example.edu that the report is attached", "alex.ta@example.edu", "the report is attached"),
])
def test_email_to_someone_that_is_a_new_email_in_the_fast_lane(line, to, about):
    route, args = fastlane.match_email(line, False, WED)
    assert route.name == "email_new" and route.tool == "message_draft"
    assert args == {"channel": "email", "to": to, "about": about}


@pytest.mark.parametrize("line", ["email him that I'm late", "email back saying ok", "reply to the TA that ok",
                                  "message Riya on whatsapp that I'll be late"])
def test_pronouns_replies_and_whatsapp_are_not_new_emails(line):
    hit = fastlane.match_email(line, False, WED)
    assert hit is None or hit[0].name != "email_new"


DRAFT = "Subject: Missing class tomorrow\n\nDear Professor,\n\nI will not be able to attend class tomorrow.\n\nThank you,"


def test_new_email_drafts_without_the_model_routing(settings, db, me_profile, console, tmp_path):
    chat, buf, client, _ = chat_with_mail(settings, db, me_profile, console, tmp_path, steps=[DRAFT],
                                          ask=lambda q: "professor")
    chat.handle("email prof.placeholder@example.edu that I'll miss class tomorrow")
    d = chat.messaging.drafter.current
    assert d is not None and "prof.placeholder@example.edu" in str(d.show()["to"])
    assert len(client.calls) == 1 and not client.calls[0].get("tools")  # only the draft text, no tool routing
    assert "Re:" not in d.show()["subject"]  # a NEW email, not a reply


def test_with_an_email_open_the_model_decides(settings, db, me_profile, console, tmp_path):
    chat, buf, client, _ = chat_with_mail(settings, db, me_profile, console, tmp_path, steps=["Which one, sir?"],
                                          ask=lambda q: "professor")
    chat.handle("any new emails?")
    chat.handle("read 1")
    assert chat.convo.topic is not None and chat.convo.topic.kind == "email"
    n = len(client.calls)
    chat.handle("email the professor that I'll be there")
    assert len(client.calls) > n and client.calls[n].get("tools")  # the model (it may be a reply)


def test_did_anyone_message_me_on_whatsapp_yesterday(settings, db, wa_profile, console, tmp_path, at_239):
    chat, buf, client, _, _ = multi_chat(settings, db, wa_profile, console, tmp_path)
    route, args = fastlane.match_email("did anyone message me on whatsapp yesterday?", False, WED)
    assert route.tool == "messages_list" and args["channel"] == "whatsapp" and args["days"] == ["2026-12-15"]
    chat.handle("did anyone message me on whatsapp yesterday?")
    out = said(buf)
    assert "on Tue 15 Dec:" in out and "zibble zibble" in out and "from them" in out
    assert "Batch 2026" not in out.split("Tue 15 Dec:")[1].split("muted")[0]  # big groups counted apart
    assert client.calls == []
    chat.handle("who texted me on monday?")
    assert "Mon 14 Dec" in said(buf) and client.calls == []
