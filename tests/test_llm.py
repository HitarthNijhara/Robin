import httpx
import ollama
import pytest

from core.llm import MAX_HISTORY_MESSAGES, Brain, BrainError
from tests.conftest import FakeOllamaClient


def _run(brain, profile):
    return "".join(brain.stream_reply("system", [{"role": "user", "content": "hi"}], profile))


def test_streams_reply(settings, profile):
    assert _run(Brain(settings, client=FakeOllamaClient("hey there")), profile).strip() == "hey there"


@pytest.mark.parametrize(
    "error,kind,hint",
    [
        (ConnectionError("down"), "offline", "ollama serve"),
        (httpx.ConnectError("down"), "offline", "ollama serve"),
        (ollama.ResponseError("model 'qwen3-vl:8b-instruct' not found", 404), "missing_model", "ollama pull qwen3-vl:8b-instruct"),
        (httpx.ReadTimeout("slow"), "timeout", "too long"),
        (ollama.ResponseError("boom", 500), "other", "boom"),
    ],
)
def test_errors_become_friendly_brain_errors(settings, profile, error, kind, hint):
    brain = Brain(settings, client=FakeOllamaClient(error=error))
    with pytest.raises(BrainError) as e:
        _run(brain, profile)
    assert e.value.kind == kind
    assert hint in str(e.value)
    assert profile.nickname in str(e.value)


def test_history_is_trimmed(settings, profile):
    client = FakeOllamaClient()
    history = [{"role": "user", "content": str(i)} for i in range(100)]
    list(Brain(settings, client=client).stream_reply("sys", history, profile))
    assert len(client.calls[0]["messages"]) == MAX_HISTORY_MESSAGES + 1


def test_installed_models(settings):
    assert Brain(settings, client=FakeOllamaClient()).installed_models() == ["qwen3-vl:8b-instruct"]


def test_reply_length_is_capped_and_no_thinking(settings, profile):
    client = FakeOllamaClient()
    _run(Brain(settings, client=client), profile)
    assert client.calls[0]["options"]["num_predict"] > 0
    assert client.calls[0]["think"] is False
