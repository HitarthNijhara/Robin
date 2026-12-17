import io
import sys
from types import SimpleNamespace

import pytest
from rich.console import Console

from core.config import Settings
from core.db import DB
from core.profile import Profile


@pytest.fixture
def settings(isolated_home) -> Settings:
    s = Settings(_env_file=None)
    assert s.profile_path == isolated_home / "profile.json"
    return s


@pytest.fixture
def db(isolated_home) -> DB:
    d = DB()
    yield d
    d.close()


@pytest.fixture
def profile() -> Profile:
    return Profile(full_name="Sam Test", nickname="Sammy", address="nickname")


@pytest.fixture
def console():
    buf = io.StringIO()
    return Console(file=buf, force_terminal=False, width=120, color_system=None), buf


def make_memory(db):
    """A real MemoryStore on the test database, with the no-model keyword embedder."""
    from memory.embed import KeywordEmbedder
    from memory.store import MemoryStore

    return MemoryStore(db, KeywordEmbedder())


class FakeIO:
    """Scripted answers for setup questions."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.said: list[str] = []
        self.asked: list[str] = []

    def say(self, text):
        self.said.append(text)

    def ask(self, question):
        self.asked.append(question)
        return self.answers.pop(0) if self.answers else ""

    def ask_secret(self, question):
        return self.ask(question)


class FakeOllamaClient:
    """Pretends to be ollama.Client: streams a fixed reply, records what it was sent."""

    def __init__(self, reply="Good evening, Sammy. What can I do for you?", error: Exception | None = None):
        self.reply = reply
        self.error = error
        self.calls: list[dict] = []

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        for word in self.reply.split(" "):
            yield SimpleNamespace(message=SimpleNamespace(content=word + " "))

    def list(self):
        return SimpleNamespace(models=[SimpleNamespace(model="qwen3-vl:8b-instruct")])


def _part(content="", tool_calls=None):
    return SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tool_calls, thinking=None))


class ScriptedClient:
    """Fake ollama client for the agent: plays back one step per model call.

    A step is a string (the final answer, streamed word by word), a list of (tool_name, args) tool calls,
    or an Exception to raise.
    """

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls: list[dict] = []

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        step = self.steps.pop(0) if self.steps else "Done."
        if isinstance(step, Exception):
            raise step
        if isinstance(step, str):
            for word in step.split(" "):
                yield _part(word + " ")
        else:
            calls = [SimpleNamespace(function=SimpleNamespace(name=n, arguments=a)) for n, a in step]
            yield _part("", calls)

    def list(self):
        return SimpleNamespace(models=[SimpleNamespace(model="qwen3-vl:8b-instruct")])
