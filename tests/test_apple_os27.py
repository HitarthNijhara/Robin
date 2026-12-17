"""Apple brain on OS 27 (on-device only): Private Cloud Compute refused like Ollama :cloud models, the real context
size from the helper, top-5 tools + compact history for a small context, and the hybrid option (off by default).
No real helper, model or network: fake brains and an httpx mock transport."""

import json

import httpx
import pytest

from core import privacy
from core.agent import SMALL_TOOLS, Agent, compact_history, small_context
from core.brains import FallbackBrain, make_brain, short_job_brain
from core.brains.apple import HELPER_SOURCE, AppleBrain
from core.config import Settings
from core.llm import BrainError
from core.profile import Profile
from core.tools.base import Tool, params

HEALTH = {"available": True, "reason": "available", "context_size": 8192, "on_device": True, "pcc": False,
          "variant": "AFM 3 Core Advanced", "core_advanced": True, "os": "27.3.0"}


# ---------------------------------------------------------------- Private Cloud Compute: refused, three ways
@pytest.mark.parametrize("name", ["pcc", "private-cloud-compute", "PrivateCloudCompute", "cloud", "server"])
def test_apple_model_setting_refuses_private_cloud_compute(name):
    with pytest.raises(privacy.PrivacyViolation):
        privacy.check_apple_model(name)
    s = Settings(_env_file=None).model_copy(update={"brain": "apple", "apple_model": name})
    with pytest.raises(privacy.PrivacyViolation):
        make_brain(s)
    hybrid = Settings(_env_file=None).model_copy(update={"hybrid": True, "apple_model": name})
    with pytest.raises(privacy.PrivacyViolation):
        make_brain(hybrid)


def test_on_device_is_the_default_and_allowed():
    assert Settings(_env_file=None).apple_model == "on-device" and not Settings(_env_file=None).hybrid
    privacy.check_apple_model("on-device")
    privacy.check_apple_health(HEALTH)


@pytest.mark.parametrize("bad", [{"pcc": True}, {"on_device": False}, {"variant": "Private Cloud Compute"}])
def test_a_helper_that_reports_pcc_is_refused(bad):
    with pytest.raises(privacy.PrivacyViolation):
        privacy.check_apple_health({**HEALTH, **bad})


def test_the_helper_source_never_uses_the_pcc_model():
    privacy.check_apple_source(HELPER_SOURCE.read_text())  # the real file: comments mention it, code never does
    with pytest.raises(privacy.PrivacyViolation):
        privacy.check_apple_source("let model = PrivateCloudComputeLanguageModel()\n")
    privacy.check_apple_source("// never PrivateCloudComputeLanguageModel\nlet model = SystemLanguageModel.default\n")


def fake_helper(health: dict, chat_lines=('{"type":"text","content":"OK"}', '{"type":"done"}')):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/health":
            return httpx.Response(200, json=health)
        return httpx.Response(200, text="\n".join(chat_lines))

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_apple_brain_reads_the_real_context_and_refuses_pcc():
    s = Settings(_env_file=None).model_copy(update={"brain": "apple"})
    b = AppleBrain(s, client=fake_helper(HEALTH))
    assert "".join(v for k, v in b.chat_step([{"role": "user", "content": "hi"}], None, Profile()) if k == "text") == "OK"
    assert b.context_tokens == 8192 and small_context(b) == 8192
    assert b.installed_models() == ["apple AFM 3 Core Advanced"]
    bad = AppleBrain(s, client=fake_helper({**HEALTH, "pcc": True, "on_device": False}))
    with pytest.raises(BrainError):
        list(bad.chat_step([{"role": "user", "content": "hi"}], None, Profile()))


# ---------------------------------------------------------------- small context: top 5 tools + compact history
class CaptureBrain:
    name = "apple"
    label = "apple:on-device"
    context_tokens = 8192

    def __init__(self):
        self.tools_seen, self.messages_seen = [], []

    def chat_step(self, messages, tools, profile, max_tokens=None):
        self.tools_seen.append([t["function"]["name"] for t in tools or []])
        self.messages_seen.append(list(messages))  # a copy: the agent appends to the same list
        yield ("text", "Done.")


def many_tools():
    names = ["calendar_list", "reminder_create", "messages_list", "messages_read", "message_draft", "remember",
             "recall", "app_open", "volume_set", "focus_set", "system_status", "get_time", "timeline_search",
             "file_find", "calendar_create_event", "messages_search", "messages_replies", "weather"]
    return [Tool(n, f"{n.replace('_', ' ')} tool", params({"q": {"type": "string"}}), "read", lambda a: {"ok": True},
                 tags=n.split("_")) for n in names]


def test_a_small_context_brain_gets_at_most_5_tools_and_a_compact_history(db):
    from core.tools.executor import ToolExecutor
    from core.tools.registry import ToolRegistry

    reg = ToolRegistry(many_tools())
    brain = CaptureBrain()
    agent = Agent(brain, reg, ToolExecutor(reg, db, dry_run=True, confirm=lambda *a, **k: False))
    history = []
    for i in range(8):
        history += [{"role": "user", "content": f"old question {i}"},
                    {"role": "tool", "content": "x" * 3000, "tool_name": "messages_read"},
                    {"role": "assistant", "content": f"old answer {i}"}]
    history.append({"role": "user", "content": "what's on my calendar tomorrow?"})
    agent.run("SYSTEM", history, Profile())
    assert 1 <= len(brain.tools_seen[0]) <= SMALL_TOOLS and "calendar_list" in brain.tools_seen[0]
    sent = brain.messages_seen[0]
    users = [m for m in sent if m["role"] == "user"]
    assert len(users) <= 3 and users[-1]["content"].endswith("what's on my calendar tomorrow?")
    assert all(len(m["content"]) < 700 for m in sent if m["role"] == "tool")


def test_compact_history_never_cuts_the_newest_message():
    h = [{"role": "user", "content": "a"}, {"role": "tool", "content": "y" * 2000}]
    assert compact_history(h)[-1]["content"] == "y" * 2000


def test_the_default_ollama_brain_is_not_small():
    assert small_context(make_brain(Settings(_env_file=None))) is None


# ---------------------------------------------------------------- hybrid: off by default, falls back
class Failing:
    label = "apple:on-device"

    def chat_step(self, *a, **k):
        raise BrainError("offline", "helper not running")
        yield  # pragma: no cover


class Main:
    label = "ollama:qwen3-vl:8b-instruct"
    name = "ollama"

    def chat_step(self, *a, **k):
        yield ("text", "from qwen")

    def warm_up(self, *a):
        return 1.0


def test_hybrid_is_off_by_default_and_falls_back_to_the_main_brain():
    main = Main()
    assert short_job_brain(Settings(_env_file=None), main) is main
    hy = short_job_brain(Settings(_env_file=None).model_copy(update={"hybrid": True}), main)
    assert isinstance(hy, FallbackBrain) and isinstance(hy.first, AppleBrain)
    fb = FallbackBrain(Failing(), main)
    assert "".join(v for k, v in fb.chat_step([], None, Profile()) if k == "text") == "from qwen"
    assert fb.warm_up() == 1.0  # everything else is the main brain's


def test_hybrid_sends_summaries_and_judging_to_the_short_brain_but_routing_to_the_main(settings, db, console):
    from core.cli import Chat
    from tests.conftest import ScriptedClient

    s = settings.model_copy(update={"hybrid": True})
    con, _ = console
    from core.llm import Brain

    chat = Chat(s, Profile(full_name="Sam Test"), Brain(s, client=ScriptedClient([])), con, db=db)
    assert isinstance(chat.short_brain, FallbackBrain) and chat.agent.brain is chat.brain
    assert json.dumps(chat.short_brain.label).count("apple") == 1
