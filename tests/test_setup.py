import json

import pytest

from core.profile import IDENTITY_VERSION, Profile, load_profile, save_profile
from core.setup import run_setup, sections
from core.setup.identity import run_missing_identity
from tests.conftest import FakeIO


def test_identity_is_registered():
    assert "identity" in [s.name for s in sections()]


def test_setup_order_full_name_nickname_address(settings):
    io = FakeIO(["Sam Test", "Sammy", "Sammy"])
    p = run_setup(None, io, settings.profile_path)

    assert io.asked[0] == "May I have your full name?"
    assert io.asked[1] == "And what do your friends call you?"
    assert io.asked[2] == "How would you prefer I address you: sir, Sammy, or Sam?"
    # no tone, vibe or reply-length questions; then the Mac, Mail and style sections each ask first (Enter = later /
    # no: nothing is asked of macOS, Mail is never read)
    assert len(io.asked) == 8 and io.asked[3].startswith("Set them up now?")
    assert io.asked[4].startswith("Set it up now?") and io.asked[5].startswith("May I read your sent mail")
    assert io.asked[6].startswith("Set it up now?")  # WhatsApp (Step 6): asked first, never read without a yes
    assert io.asked[7].startswith("Your Moodle's address")  # Moodle (Step 7): Enter = later
    saved = json.loads(settings.profile_path.read_text())
    assert (saved["full_name"], saved["nickname"], saved["address"]) == ("Sam Test", "Sammy", "nickname")
    assert "slang" not in saved and "emojis" not in saved and "roast" not in saved
    # "later" to mac/mail/style: they are NOT marked as set up, and the last line says so (never a false "all done")
    assert p.sections_done == ["identity"]
    assert io.said[-1].startswith("Setup is finished, Sammy, except: mac (not yet), mail (not yet), style (not yet), "
                                  "whatsapp (not yet), moodle (not yet).")


@pytest.mark.parametrize("answer,expected", [("", "sir"), ("sir", "sir"), ("first name", "Sam"), ("Sam", "Sam"),
                                             ("2", "Sammy"), ("banana", "sir")])
def test_address_answers(settings, answer, expected):
    p = run_setup(None, FakeIO(["Sam Test", "Sammy", answer]), settings.profile_path)
    assert p.address_as == expected


def test_everything_skipped_uses_defaults(settings):
    io = FakeIO(["", "", ""])
    p = run_setup(None, io, settings.profile_path)
    assert (p.full_name, p.nickname, p.address_as) == ("", "", "sir")
    assert "Everything is in order" not in io.said[-1] and "except: mac (not yet)" in io.said[-1]


def test_intro_is_formal_and_first(settings):
    io = FakeIO(["", "", ""])
    run_setup(None, io, settings.profile_path)
    assert io.said[0].startswith("Good day. I'm Robin")


def test_second_run_skips_setup(settings, monkeypatch, console):
    """With a current profile saved, `robin` goes straight to chat (no setup questions)."""
    run_setup(None, FakeIO(["Sam Test", "Sammy", "sir"]), settings.profile_path)
    from core import cli

    con, buf = console
    monkeypatch.setattr(cli, "Console", lambda: con)
    monkeypatch.setattr(cli, "run_setup", lambda *a, **k: pytest.fail("setup should not run again"))
    monkeypatch.setattr(cli, "run_missing_identity", lambda *a, **k: pytest.fail("no migration needed"))
    monkeypatch.setattr(cli.Brain, "warm_up_in_background", lambda self, *a, **k: None)
    monkeypatch.setattr(con, "input", lambda *a, **k: "close yourself")
    assert cli.main([]) == 0
    assert "sir" in buf.getvalue()


def test_old_profile_is_migrated(settings):
    """A profile from the Gen Z version: keeps the nickname, drops vibe fields, asks only what's missing."""
    settings.profile_path.parent.mkdir(parents=True)
    settings.profile_path.write_text(json.dumps(
        {"nickname": "Sammy", "slang": "max", "emojis": True, "roast": "savage", "sections_done": ["identity"]}
    ))
    old = load_profile(settings.profile_path)
    assert old.nickname == "Sammy" and old.needs_identity_update
    assert not hasattr(old, "slang")

    io = FakeIO(["Sam Test", "first name"])
    new = run_missing_identity(old, io)
    assert io.asked == ["May I have your full name?", "How would you prefer I address you: sir, Sammy, or Sam?"]
    assert (new.full_name, new.nickname, new.address_as) == ("Sam Test", "Sammy", "Sam")
    assert not new.needs_identity_update
    save_profile(new, settings.profile_path)
    saved = json.loads(settings.profile_path.read_text())
    assert "slang" not in saved and saved["identity_version"] == IDENTITY_VERSION


def test_migration_runs_on_start(settings, monkeypatch, console):
    settings.profile_path.parent.mkdir(parents=True)
    settings.profile_path.write_text(json.dumps({"nickname": "Sammy", "slang": "max"}))
    from core import cli

    con, buf = console
    answers = iter(["Sam Test", "sir", "close yourself"])
    monkeypatch.setattr(cli, "Console", lambda: con)
    monkeypatch.setattr(cli.Brain, "warm_up_in_background", lambda self, *a, **k: None)
    monkeypatch.setattr(con, "input", lambda *a, **k: next(answers))
    assert cli.main([]) == 0
    p = load_profile(settings.profile_path)
    assert (p.full_name, p.nickname, p.address_as, p.needs_identity_update) == ("Sam Test", "Sammy", "sir", False)
    assert "Everything is in order. Welcome home, sir." in buf.getvalue()


def test_setup_single_section_and_unknown_section(settings):
    p = run_setup(None, FakeIO(["A Person", "", ""]), settings.profile_path)
    p = run_setup(p, FakeIO(["B Person", "Bee", "Bee"]), settings.profile_path, only="identity")
    assert load_profile(settings.profile_path).address_as == "Bee"
    with pytest.raises(KeyError):
        run_setup(p, FakeIO([]), settings.profile_path, only="voice")


def test_broken_profile_file_is_treated_as_first_run(settings):
    settings.profile_path.parent.mkdir(parents=True)
    settings.profile_path.write_text("{not json")
    assert load_profile(settings.profile_path) is None
    assert settings.profile_path.with_suffix(".broken.json").exists()


def test_new_profile_is_current_version():
    assert Profile().identity_version == IDENTITY_VERSION
