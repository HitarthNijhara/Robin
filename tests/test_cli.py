import pytest

from core.cli import Chat, is_exit_phrase
from core.llm import Brain
from core.profile import load_profile
from tests.conftest import FakeOllamaClient


@pytest.fixture
def chat(settings, profile, console):
    con, buf = console
    client = FakeOllamaClient()
    c = Chat(settings, profile, Brain(settings, client=client), con)
    c.buf, c.client = buf, client
    return c


def _chat_with_reply(settings, profile, console, reply):
    con, buf = console
    c = Chat(settings, profile, Brain(settings, client=FakeOllamaClient(reply)), con)
    c.buf = buf
    return c


def test_normal_message_streams_reply_and_keeps_history(chat):
    assert chat.handle("what is recursion") is True
    assert "Good evening, Sammy. What can I do for you?" in chat.buf.getvalue()
    assert [m["role"] for m in chat.history] == ["user", "assistant"]
    call = chat.client.calls[0]
    sent = call["messages"]
    assert sent[0]["role"] == "system" and 'ADDRESS the user as "Sammy"' in sent[0]["content"]
    # time + memories ride at the END (in the newest message); the history keeps the plain text
    assert sent[-1]["role"] == "user" and sent[-1]["content"].startswith("[Context] Now: ")
    assert sent[-1]["content"].endswith("User message: what is recursion")
    assert chat.history[0] == {"role": "user", "content": "what is recursion"}
    assert call["keep_alive"] == "5m" and call["think"] is False
    assert call["options"]["num_ctx"] == 16384


def test_history_is_kept_across_turns(chat):
    chat.handle("what is recursion")
    chat.handle("and again")
    assert len(chat.client.calls[1]["messages"]) == 1 + 3  # system + user, assistant, user


def test_clear(chat):
    chat.handle("what is recursion")
    assert chat.handle("/clear") is True
    assert chat.history == []


@pytest.mark.parametrize("line", ["/exit", "close yourself", "Close yourself.", "bye robin", "Bye, Robin!"])
def test_exit_commands(chat, line):
    assert chat.handle(line) is False
    assert "Sammy" in chat.buf.getvalue()  # goodbye uses the chosen form of address
    assert chat.client.calls == []  # never sent to the model


def test_exit_phrase_detection():
    assert is_exit_phrase("close yourself")
    assert not is_exit_phrase("how do I close yourself-service tickets")


def test_call_me_updates_and_saves_profile(chat, settings):
    chat.handle("call me Captain")
    assert chat.profile.nickname == "Captain" and chat.profile.address_as == "Captain"
    assert load_profile(settings.profile_path).nickname == "Captain"
    assert chat.client.calls == []
    chat.handle("what is recursion")
    assert 'ADDRESS the user as "Captain"' in chat.client.calls[0]["messages"][0]["content"]


def test_address_changes_in_chat(chat, settings):
    chat.handle("address me as sir")
    assert chat.profile.address_as == "sir"
    chat.handle("use my first name")
    assert chat.profile.address_as == "Sam"
    chat.handle("use my nickname")
    assert chat.profile.address_as == "Sammy"
    assert load_profile(settings.profile_path).address == "nickname"


def test_help_profile_model_and_unknown(chat):
    for cmd in ["/help", "/profile", "/model", "/nope"]:
        assert chat.handle(cmd) is True
    out = chat.buf.getvalue()
    assert "/clear" in out and "Sam Test" in out and "address as" in out
    assert "qwen3-vl:8b-instruct" in out and "/nope" in out


def test_ollama_offline_gives_friendly_error_not_crash(settings, profile, console):
    """Point at a port where nothing is listening: real ollama client, real connection failure."""
    con, buf = console
    settings = settings.model_copy(update={"ollama_host": "http://127.0.0.1:1", "timeout": 3})
    chat = Chat(settings, profile, Brain(settings), con)
    assert chat.handle("what is recursion") is True
    out = buf.getvalue()
    assert "can't reach Ollama" in out and "ollama serve" in out
    assert chat.history == []  # failed turn not kept


def test_emojis_and_bold_always_stripped(settings, profile, console):
    c = _chat_with_reply(settings, profile, console, "**Step 1** done 😎🔥 nicely ✨")
    c.handle("status report")
    out = c.buf.getvalue()
    assert "**" not in out and "😎" not in out and "✨" not in out and "Step 1" in out
    assert "😎" not in c.history[-1]["content"]


def test_banned_opener_is_stripped_and_counted(settings, profile, console):
    c = _chat_with_reply(settings, profile, console, "Certainly! Recursion is when a function calls itself.")
    c.handle("explain recursion")
    out = c.buf.getvalue()
    assert "Certainly" not in out and "Recursion is when a function calls itself." in out
    import json

    from core import paths

    stats = json.loads((paths.logs_dir() / "persona_stats.json").read_text())
    assert stats == {"certainly": 1}


def test_short_reply_without_opener_is_untouched(settings, profile, console):
    c = _chat_with_reply(settings, profile, console, "Done.")
    c.handle("thanks")
    assert "Done." in c.buf.getvalue()


@pytest.mark.parametrize("line", ["hello", "Good morning!", "hey robin", "hi there"])
def test_pure_greetings_are_answered_locally(chat, line):
    assert chat.handle(line) is True
    assert chat.client.calls == []  # instant, and the model can't invent an inbox or the weather
    assert "Sammy" in chat.buf.getvalue()


def test_greeting_with_a_question_goes_to_the_model(chat):
    chat.handle("good morning, how's my day looking?")
    assert len(chat.client.calls) == 1
