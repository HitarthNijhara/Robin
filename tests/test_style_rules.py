"""The style system after the user's real run: comments are never saved as rules, AI phrases in partly AI-written
sent mail are never "theirs", AI-looking emails count less, chosen greetings/sign-offs, WhatsApp tone weight (Step 6),
`robin style` and `robin style rebuild`. FAKE data only (fixtures/style/sent_mixed.json)."""

import json
from pathlib import Path

from core.cli import cmd_style, cmd_style_rebuild
from core.mail.drafting import Drafter
from core.profile import Profile
from memory.style import aiisms, examples
from memory.style import profile as style
from tests.test_setup_outcomes import me_profile, said, style_run

ROOT = Path(__file__).resolve().parent.parent
MIXED = json.loads((ROOT / "fixtures" / "style" / "sent_mixed.json").read_text())
TYPED, AI = MIXED["typed"], MIXED["ai"]
NAMES = ("Sam Test", "Sam")
COMMENT = "more or less me, half of that was a bot haha"


def build(samples=None, tone="my-typing"):
    """These tests are about the "my-typing" email tone (the polished tone is tested in test_style_fixes2.py)."""
    return style.build(samples if samples is not None else TYPED + AI, source="sent emails", names=NAMES, tone=tone)


def drafter(prof, **kw):
    return Drafter(None, None, lambda: Profile(full_name="Sam Test", **kw), lambda: prof)


# ---------------------------------------------------------------- 1. comments are not rules
def test_setup_never_saves_a_comment_as_a_rule(tmp_path, monkeypatch):
    io, _, _ = style_run(tmp_path, monkeypatch, ["yes", COMMENT])
    assert style.load().rules == []  # "more or less…" is agreement, not an instruction
    assert not any("Save this as a rule" in q for q in io.asked)


def test_setup_says_so_when_free_text_is_not_an_instruction(tmp_path, monkeypatch):
    io, _, _ = style_run(tmp_path, monkeypatch, ["yes", "hmm chatgpt wrote half of these", ""])
    assert style.NOT_A_RULE in said(io) and style.load().rules == []


def test_setup_asks_before_saving_a_real_rule(tmp_path, monkeypatch):
    io, _, _ = style_run(tmp_path, monkeypatch, ["yes", "I never write 'Dear', I write 'Hi'", "no", ""])
    assert any("Save this as a rule? yes / no" in q for q in io.asked)
    assert style.load().rules == [] and style.load().replacements == {}  # said no → nothing saved
    io, _, _ = style_run(tmp_path, monkeypatch, ["yes", "I never write 'Dear', I write 'Hi'", "yes", ""])
    prof = style.load()
    assert prof.rules == ["I never write 'Dear', I write 'Hi'"] and prof.replacements == {"Dear": "Hi"}


def test_instruction_or_not():
    for text in ("I never write 'Dear', I write 'Hi'", "keep emails to professors short", "don't use 'kindly'",
                 "always sign off with Regards", "allow 'Additionally'", "use 'Hi' instead of 'Hello'"):
        assert style.is_instruction(text), text
    for text in (COMMENT, "hmm chatgpt wrote half of these", "lol", "yes pretty much", "that's me"):
        assert not style.is_instruction(text), text
    assert style.approves(COMMENT) and style.approves("pretty much") and not style.approves("keep it short")
    prof, said_ = style.add_rule(style.StyleProfile(), COMMENT)
    assert prof.rules == [] and said_ == style.NOT_A_RULE


def test_old_comment_rule_is_removed_on_rebuild(db):
    examples.store_samples(db, TYPED + AI)
    old = build()
    old.rules = [COMMENT, "keep emails to professors short"]
    style.save(old)
    prof, removed = style.rebuild(db, NAMES)
    assert removed == [COMMENT] and prof.rules == ["keep emails to professors short"]
    assert style.load().rules == ["keep emails to professors short"]


# ---------------------------------------------------------------- 2. AI phrases are never auto-exempted
def test_ai_phrases_in_sent_mail_are_never_kept():
    prof = build(AI * 3)  # every AI phrase appears many times in "their" mail
    assert prof.allowed_ai_isms == []
    d = drafter(prof)
    system = d.system_prompt("professor")
    for phrase in ("I am writing to", "Additionally", "Thank you for your time and consideration"):
        assert f'"{phrase}"' in system.split("NEVER USE:")[1].split("\n")[0]
    body, fixed = d.finish("Respected Sir,\nI am writing to ask for an extension. Additionally, the lab is done.\n"
                           "Thank you for your time and consideration.\nThank you,", "professor")
    assert aiisms.found(body) == [] and {"I am writing to", "Additionally"} <= set(fixed)
    assert not any("addition" in x or "consideration" in x or "writing to" in x for x in prof.phrases)


def test_old_profile_with_auto_kept_ai_phrases_no_longer_exempts_them():
    old = json.loads(build().model_dump_json())
    old["uses_ai_isms"] = ["I am writing to", "Additionally", "Thank you for your time and consideration"]
    prof = style.StyleProfile.model_validate(old)  # the field from before is ignored
    assert prof.allowed_ai_isms == []
    body, _ = drafter(prof).finish("Respected Sir,\nAdditionally, the lab is done.\nThank you,", "professor")
    assert "Additionally" not in body


def test_only_an_explicit_allow_exempts_a_phrase():
    prof, said_ = style.add_rule(build(), "allow 'Additionally'")
    assert prof.allowed_ai_isms == ["Additionally"] and "allowed" in said_
    body, _ = drafter(prof).finish("Respected Sir,\nAdditionally, the lab is done.\nThank you,", "professor")
    assert "Additionally, the lab is done." in body
    assert '"Additionally"' not in drafter(prof).system_prompt("professor").split("NEVER USE:")[1].split("\n")[0]
    # removing the rule takes the exemption away again
    prof, said_ = style.remove_rule(prof, 1)
    assert prof.allowed_ai_isms == [] and "Removed rule 1" in said_
    # a phrase that isn't an AI phrase needs no allowing: nothing changes
    base = build()
    same, said_ = style.add_rule(base, "allow 'cheers'")
    assert same is base and "isn't on the AI-phrase list" in said_


# ---------------------------------------------------------------- 3. AI-looking emails count less
def test_judge_spots_ai_written_and_typed_emails():
    for m in AI:
        assert aiisms.judge(m["body"], 20)[0] == "ai", m["body"][:40]
    for m in TYPED:
        assert aiisms.judge(m["body"], 20) == ("typed", aiisms.TYPED_WEIGHT)
    one_phrase = "Respected Sir,\nI am writing to ask about the quiz on Monday, is it still on?\nThank you,"
    assert aiisms.judge(one_phrase, 20)[0] == "normal"  # one AI phrase alone isn't enough


def test_ai_emails_are_down_weighted_in_the_profile():
    # 4 AI-written professor emails vs 3 typed ones: the typed greeting/sign-off still win
    prof = build(TYPED + AI + AI[:1])
    assert prof.greetings["professor"][0] == "Respected Sir," and prof.signoffs["professor"][0] == "Thank you,"
    assert prof.down_weighted == {"professor": 4, "admin": 1} and prof.typed == 5
    assert prof.length_words["professor"] < 40  # the long polished ones don't set the length
    text = style.describe(prof)
    assert "5 of your 10 sent emails looked AI-written" in text and "professors 4" in text
    assert "5 short ones you clearly typed yourself" in text
    assert "Hope" not in text and "I was unwell" not in text  # counts only, never an email


def test_drafting_examples_prefer_typed_emails(db):
    examples.store_samples(db, TYPED + AI)
    ex = examples.retrieve(db, to="prof.placeholder@example.edu", rtype="professor",
                           purpose="ask for an extension, I was unwell", k=3)
    assert [e["kind"] for e in ex] == ["typed", "typed", "typed"]
    ex = examples.retrieve(db, rtype="professor", purpose="extension", k=9)
    kinds = [e["kind"] for e in ex]
    assert kinds.index("ai") > max(i for i, k in enumerate(kinds) if k == "typed")  # AI-looking ones come last


# ---------------------------------------------------------------- 4. chosen greeting and sign-off
def test_chosen_greeting_and_signoff_win_over_learned_ones():
    prof = style.set_preference(build(), "greeting", "professor", "Dear Professor <name>,")
    prof = style.set_preference(prof, "signoff", "everyone", "Cheers,")
    assert prof.greetings_for("professor")[0] == "Dear Professor {name},"
    assert prof.signoffs_for("TA")[0] == "Cheers," and prof.signoffs_for("professor")[0] == "Thank you,"
    d = drafter(prof)
    assert '"Dear Professor {name},"' in d.system_prompt("professor")
    assert d.finish("Hi Alex,\nDone with the lab.", "TA")[0].endswith("Cheers,\nSam Test")
    text = style.describe(prof)
    assert 'professors: greeting "Dear Professor {name},"' in text and 'everyone else: sign-off "Cheers,"' in text
    # preferences survive a rebuild
    assert style.build(TYPED, source="sent emails", names=NAMES, old=prof).pref_signoff == {"everyone": "Cheers,"}


def test_robin_style_menu(console):
    con, buf = console
    style.save(build())
    answers = iter(["greeting", "Respected Sir,", "Hi <name>,", "sign-off", "", "Thanks,", COMMENT,
                    "allow 'Additionally'", "yes", "keep it short", "no", "remove rule 1", ""])
    assert cmd_style(con, ask=lambda q: next(answers)) == 0
    prof = style.load()
    assert prof.pref_greeting == {"professor": "Respected Sir,", "everyone": "Hi {name},"}
    assert prof.pref_signoff == {"everyone": "Thanks,"}
    assert prof.rules == [] and prof.allowed_ai_isms == []  # comment refused, "keep it short" declined, allow removed
    out = buf.getvalue()
    assert style.NOT_A_RULE.split(":")[0] in out and "Removed rule 1" in out and "looked AI-written" in out


def test_robin_style_rebuild_command(db, console):
    con, buf = console
    assert cmd_style_rebuild(con, me_profile()) == 1  # nothing saved yet
    examples.store_samples(db, TYPED + AI)
    old = build(TYPED)
    old.rules = [COMMENT]
    style.save(old)
    assert cmd_style_rebuild(con, me_profile()) == 0
    out = buf.getvalue()
    assert "Removed 1 saved note(s)" in out and "4 of your 9 sent emails looked AI-written" in out
    assert COMMENT not in out and "medical certificate" not in out
    assert style.load().rules == [] and style.load().down_weighted == {"professor": 3, "admin": 1}


# ---------------------------------------------------------------- 5. Step 6: WhatsApp counts more for tone
def test_whatsapp_messages_weigh_more_for_tone_but_not_for_email_greetings():
    chats = [{"body": f"haha yeah i'll be there in 5, don't wait {i} 😅", "type": "friend", "channel": "whatsapp"}
             for i in range(3)]
    emails = build(TYPED)
    both = build(TYPED + chats)
    assert both.channels == {"email": 5, "whatsapp": 3} and both.counts == emails.counts
    assert both.greetings == emails.greetings and both.signoffs == emails.signoffs
    plain_share = 3 / 8  # what the emoji share would be if chats counted the same as emails
    assert both.emoji > plain_share and both.contractions > emails.contractions
    assert "WhatsApp messages, which count double for tone" in style.describe(both)


def test_store_and_reload_samples_per_channel(db):
    examples.store_samples(db, TYPED)
    examples.store_samples(db, [{"body": "on my way", "type": "friend", "to": "+91 00000 00001"}],
                           channel="whatsapp")
    examples.store_samples(db, TYPED[:2])  # replacing email samples keeps the WhatsApp ones
    got = examples.stored_samples(db)
    assert sorted(s["channel"] for s in got) == ["email", "email", "whatsapp"]
    assert examples.retrieve(db, purpose="on my way", channel="whatsapp")[0]["body"] == "on my way"

