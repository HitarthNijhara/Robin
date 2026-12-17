import pytest

from core.profile import Profile, apply_profile_command

P = Profile(full_name="Sam Test", nickname="Sammy", address="sir")


@pytest.mark.parametrize(
    "line,nickname",
    [("call me Sammy", "Sammy"), ("Call me Captain.", "Captain"), ("robin, call me HN from now on", "HN"),
     ("please call me big S", "big S"), ("address me as Boss", "Boss")],
)
def test_call_me_sets_nickname_and_address(line, nickname):
    new, kind = apply_profile_command(line, P)
    assert kind == "address_nickname"
    assert new.nickname == nickname and new.address_as == nickname


@pytest.mark.parametrize("line", ["address me as sir", "call me sir", "Robin, call me sir please"])
def test_address_me_as_sir(line):
    new, kind = apply_profile_command(line, P.model_copy(update={"address": "nickname"}))
    assert kind == "address_sir" and new.address_as == "sir"


def test_use_my_first_name():
    new, kind = apply_profile_command("use my first name", P)
    assert kind == "address_first_name" and new.address_as == "Sam"


def test_first_name_without_full_name_asks_for_it():
    p = Profile(nickname="Sammy")
    new, kind = apply_profile_command("use my first name", p)
    assert kind == "need_full_name" and new.address_as == "sir"


def test_full_name_in_chat():
    new, kind = apply_profile_command("my full name is Alex Example", P)
    assert kind == "full_name" and new.full_name == "Alex Example" and new.first_name == "Alex"


@pytest.mark.parametrize(
    "line", ["call me later", "can you call me tomorrow", "what's the weather", "hello", "explain recursion",
             "write a mail to my prof about the lab report and call me sir in it please ok"],
)
def test_normal_chat_is_not_a_command(line):
    assert apply_profile_command(line, P) is None


def test_address_as_falls_back_to_sir():
    assert Profile(address="nickname").address_as == "sir"  # no nickname yet
    assert Profile(address="first_name").address_as == "sir"  # no full name yet
    assert Profile().address_as == "sir"
