import json
import re

import httpx
import pytest

from core import fastlane, privacy
from core.agent import Agent
from core.brains import make_brain
from core.brains.apple import AppleBrain, render_prompt
from core.cli import Chat
from core.config import Settings
from core.llm import Brain
from core.net import NetworkBlocked
from core.paths import REPO_ROOT
from core.tools.base import Tool, params
from core.tools.builtin import builtin_tools
from core.tools.executor import ToolExecutor
from core.tools.registry import ToolRegistry
from core.tools.select import ToolSelector
from tests.conftest import ScriptedClient

# ---------------------------------------------------------------- no cloud AI, localhost only


def test_no_cloud_llm_or_telemetry_sdk_installed():
    assert privacy.forbidden_packages() == {"cloud_llm": [], "telemetry": []}


def test_no_cloud_llm_sdk_in_the_lockfile():
    lock = (REPO_ROOT / "uv.lock").read_text()
    names = set(re.findall(r'^name = "([^"]+)"', lock, re.M))
    assert not names & privacy.CLOUD_LLM_PACKAGES


def test_no_code_imports_a_cloud_llm():
    pattern = re.compile(r"^\s*(?:import|from)\s+(openai|anthropic|groq|google\.genai|google\.generativeai|mistralai|"
                         r"cohere|litellm|together|replicate)\b", re.M)
    offenders = [p.relative_to(REPO_ROOT).as_posix() for p in REPO_ROOT.glob("**/*.py")
                 if ".venv" not in p.parts and pattern.search(p.read_text(encoding="utf-8"))]
    assert offenders == []


@pytest.mark.parametrize("brain", ["openai", "groq", "gemini", "openrouter", "cloud"])
def test_only_local_brains_exist(brain, monkeypatch):
    monkeypatch.setenv("ROBIN_BRAIN", brain)
    with pytest.raises(Exception):
        Settings(_env_file=None)
    with pytest.raises(privacy.PrivacyViolation):
        privacy.check_brain_settings(brain, "x", "http://127.0.0.1:11434")


@pytest.mark.parametrize("host", ["http://0.0.0.0:11434", "http://192.168.1.20:11434", "https://ollama.com"])
def test_ollama_must_be_localhost(host):
    s = Settings(_env_file=None).model_copy(update={"ollama_host": host})
    with pytest.raises(privacy.PrivacyViolation):
        make_brain(s)


@pytest.mark.parametrize("model", ["gpt-oss:120b-cloud", "qwen3-coder:480b-cloud", "deepseek-v3.1:671b-cloud"])
def test_ollama_cloud_models_refused(model):
    s = Settings(_env_file=None).model_copy(update={"model": model})
    with pytest.raises(privacy.PrivacyViolation):
        make_brain(s)


def test_local_model_ok():
    assert make_brain(Settings(_env_file=None)).label == "ollama:qwen3-vl:8b-instruct"


def test_apple_brain_only_talks_to_localhost():
    brain = AppleBrain(Settings(_env_file=None))
    assert brain.url.startswith("http://127.0.0.1:")
    with pytest.raises(NetworkBlocked):
        brain.client.get("https://apple.com")  # the guarded client refuses anything else


def test_privacy_env_opt_outs(monkeypatch):
    for k in privacy.PRIVACY_ENV:
        monkeypatch.delenv(k, raising=False)
    privacy.apply_privacy_env()
    import os

    assert os.environ["DO_NOT_TRACK"] == "1" and os.environ["OTEL_SDK_DISABLED"] == "true"


def test_doctor_flags_a_listener_on_all_interfaces(monkeypatch):
    from core import doctor

    monkeypatch.setattr(doctor, "listen_addresses", lambda port: ["*"])
    assert doctor.check_listener("Ollama server", 11434, True)[0] == doctor.BAD
    monkeypatch.setattr(doctor, "listen_addresses", lambda port: ["127.0.0.1"])
    assert doctor.check_listener("Ollama server", 11434, True)[0] == doctor.OK


def test_claude_code_deny_rules_present():
    from core import doctor

    assert doctor.check_deny_rules()[0] == doctor.OK


# ---------------------------------------------------------------- Apple brain (mocked helper)


def test_apple_render_prompt_keeps_tool_records():
    system, prompt = render_prompt([
        {"role": "system", "content": "be Robin"},
        {"role": "user", "content": "how's my battery?"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "system_status", "arguments": {}}}]},
        {"role": "tool", "tool_name": "system_status", "content": '{"battery_percent": 40}'},
    ])
    assert system == "be Robin" and "Robin called: system_status({})" in prompt and "battery_percent" in prompt


def test_apple_brain_streams_text_and_tool_calls(settings, profile):
    def handler(request: httpx.Request):
        if request.url.path == "/health":
            return httpx.Response(200, json={"available": True})
        body = json.loads(request.content)
        if body["tools"]:
            lines = [{"type": "tool_calls", "calls": [{"name": "get_time", "arguments": {}}]}, {"type": "done"}]
        else:
            lines = [{"type": "text", "content": "Good "}, {"type": "text", "content": "evening."}, {"type": "done"}]
        return httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))

    brain = AppleBrain(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert "".join(brain.stream_reply("sys", [{"role": "user", "content": "hi"}], profile)) == "Good evening."
    out = list(brain.chat_step([{"role": "user", "content": "time?"}], [{"type": "function"}], profile))
    assert out == [("tool_calls", [("get_time", {})])]


# ---------------------------------------------------------------- tool preselection


def _top5_registry(db):
    reg = ToolRegistry(_many_tools(db))
    reg.STRATEGY = "top5"  # the Step 3 strategy (groups are tested in test_action_levels.py)
    return reg


def _many_tools(db):
    extra = [Tool(f"mock_{i}", f"Mock tool number {i} about topic{i}.", params(), "read", lambda a: {}) for i in range(10)]
    return builtin_tools(db) + extra


def test_preselection_offers_five_of_many_in_a_stable_order(db):
    reg = _top5_registry(db)
    for msg in ["how's my battery", "what time is it", "remember my gym is at 7"]:
        names = [t.name for t in reg.select(msg)]
        assert len(names) == 5
        assert names == [n for n in reg.names() if n in names]  # registry order → same prompt for same picks
    assert "system_status" in [t.name for t in reg.select("is my laptop charging?")]
    assert "get_time" in [t.name for t in reg.select("what's the date today")]


def test_tell_someone_needs_tools_but_tell_me_does_not(db):
    reg = _top5_registry(db)
    assert reg.select("tell Rahul I'm running late") and reg.select("could you let mom know I'm home")
    assert reg.select("tell me about black holes") == []


@pytest.mark.parametrize("msg", ["briefly, what is inflation?", "explain recursion briefly", "tell me a joke",
                                 "I'm stressed about my exams", "what should I study first, bio or C?"])
def test_with_many_tools_no_tool_questions_get_no_tools(db, msg):
    assert _top5_registry(db).select(msg) == []


def test_few_tools_are_all_offered_every_time_in_the_same_order(db):
    from tests.conftest import make_memory

    reg = ToolRegistry(builtin_tools(db, make_memory(db)))
    assert reg.select("how's my battery") == reg.select("briefly, what is inflation?")
    assert {t.name for t in reg.select("hi")} == set(reg.names())
    assert len(reg.all()) <= reg.STABLE_MAX


def test_general_question_is_a_single_model_call(settings, db, profile):
    client = ScriptedClient(["Inflation is the general rise in prices over time."])
    reg = ToolRegistry(builtin_tools(db))
    agent = Agent(Brain(settings, client=client), reg, ToolExecutor(reg, db, dry_run=True, confirm=lambda p, s: False))
    res = agent.run("sys", [{"role": "user", "content": "briefly, what is inflation?"}], profile)
    assert len(client.calls) == 1 and res.steps == 1 and res.outcomes == []
    assert client.calls[0]["options"]["num_predict"] == 160  # "briefly" → short reply cap


def test_with_many_tools_a_general_question_is_one_call_without_tools(settings, db, profile):
    client = ScriptedClient(["Inflation is the general rise in prices over time."])
    reg = _top5_registry(db)
    agent = Agent(Brain(settings, client=client), reg, ToolExecutor(reg, db, dry_run=True, confirm=lambda p, s: False))
    res = agent.run("sys", [{"role": "user", "content": "briefly, what is inflation?"}], profile)
    assert len(client.calls) == 1 and client.calls[0]["tools"] is None and res.steps == 1
    assert client.calls[0]["options"]["num_predict"] == 160  # "briefly" → short reply cap


def test_no_tool_pass_falls_back_to_tools_if_the_model_wants_one(settings, db, profile):
    client = ScriptedClient(['<tool_call>{"name": "get_time"}</tool_call>', [("get_time", {})], "It's nine."])
    reg = _top5_registry(db)
    agent = Agent(Brain(settings, client=client), reg, ToolExecutor(reg, db, dry_run=True, confirm=lambda p, s: False))
    shown = []
    res = agent.run("sys", [{"role": "user", "content": "how late is it getting"}], profile, on_text=shown.append)
    assert client.calls[0]["tools"] is None and client.calls[1]["tools"]  # retried with tools
    assert "<tool_call>" not in "".join(shown) and res.outcomes[0].tool == "get_time"


def test_reply_budget():
    from core.agent import BRIEF_TOKENS, SIMPLE_TOKENS, reply_budget

    assert reply_budget("briefly, what is inflation?") == BRIEF_TOKENS
    assert reply_budget("in short, what's DNS") == BRIEF_TOKENS
    assert reply_budget("thanks robin") == SIMPLE_TOKENS
    assert reply_budget("explain how recursion works with an example in python") is None


def test_prompt_order_stable_parts_first_changing_parts_last(settings, db, profile, console):
    """System prompt + tools identical every message; time + memories only inside the newest message."""
    con, _ = console
    client = ScriptedClient(["One.", "Two."])
    chat = Chat(settings, profile, Brain(settings, client=client), con, db=db)
    chat.memory.add("my bio end-sem is on Jan 10")
    chat.handle("what should I revise for bio")
    chat.handle("and how long before it?")
    first, second = client.calls[0]["messages"], client.calls[1]["messages"]
    assert first[0] == second[0]  # the system prompt is byte-identical
    assert "[Context] Now:" not in first[0]["content"] and "Jan 10" not in first[0]["content"]
    assert second[-1]["content"].startswith("[Context] Now: ") and second[-1]["role"] == "user"
    # earlier turns are sent exactly as before (no stale context), so the cached prefix still matches
    assert second[1] == {"role": "user", "content": "what should I revise for bio"}
    assert all("[Context] Now:" not in m["content"] for m in second[:-1])


def test_preselection_is_logged(db, caplog):
    import logging

    caplog.set_level(logging.INFO, logger="robin.tools")
    _top5_registry(db).select("how's my battery")
    assert any("tools offered:" in r.getMessage() for r in caplog.records)


def test_selector_small_toolsets_unchanged(db):
    tools = builtin_tools(db)
    assert ToolSelector(tools).select("anything", k=5) == tools


# ---------------------------------------------------------------- fast lane


@pytest.mark.parametrize("text,route", [
    ("what time is it", "time"), ("What's the time?", "time"), ("time", "time"),
    ("what's the date today", "date"), ("how's my battery", "battery"), ("battery?", "battery"),
    ("how much battery do I have left", "battery"), ("how's my laptop doing", "system"),
    ("remember my bio exam is jan 10", "remember"), ("remember that I prefer studying at night", "remember"),
    ("forget that", "forget"), ("send hi to Rahul", "send"), ("text mom I'll be late", "send"),
    ("tell Alex that the lab moved to 3pm", "send"), ("message him that I'm on my way", "send"),
])
def test_fast_lane_patterns(text, route):
    hit = fastlane.match(text)
    assert hit is not None and hit[0].name == route


@pytest.mark.parametrize("text", ["tell me a joke", "message the group that I'm late", "remember to call mom at 6", "what time does the library close?",
                                  "explain how batteries work", "do you remember my exam?", "time management tips"])
def test_fast_lane_falls_through(text):
    assert fastlane.match(text) is None


def test_fast_lane_runs_tool_without_the_model(settings, db, profile, console):
    con, buf = console
    client = ScriptedClient([])
    chat = Chat(settings, profile, Brain(settings, client=client), con, db=db)
    chat.handle("remember my bio exam is jan 10")
    chat.handle("what time is it")
    assert client.calls == []  # no model call at all
    assert db.memory_texts() == ["my bio exam is jan 10"]
    out = buf.getvalue()
    assert "Noted" in out and "It's " in out
    rows = db.recent_actions(2)
    assert {r["tool"] for r in rows} == {"remember", "get_time"} and {r["brain"] for r in rows} == {"fastlane"}
    # recorded like a real tool call, so the model sees how it was answered
    assert any(m.get("tool_calls") for m in chat.history) and any(m["role"] == "tool" for m in chat.history)
    chat.handle("forget that")
    assert db.memory_texts() == []


# ---------------------------------------------------------------- accuracy guards


def test_ambiguous_pronoun_gets_a_clarifying_question(settings, db, profile, console):
    con, buf = console
    asked = []
    client = ScriptedClient([[("fake_send_message", {"to": "him", "text": "on my way"})], "should not be reached"])
    chat = Chat(settings, profile, Brain(settings, client=client), con, db=db,
                registry=ToolRegistry(builtin_tools(db)), ask=lambda q: asked.append(q) or "yes")
    chat.handle("could you message him that I'm on my way?")  # not a fast-lane pattern: goes to the model
    out = buf.getvalue()
    assert "Who should I send it to?" in out and asked == []  # never reached the yes/no gate
    assert len(client.calls) == 1 and db.recent_actions(1)[0]["status"] == "blocked"
    assert db.conn.execute("SELECT COUNT(*) FROM message").fetchone()[0] == 0


def test_live_data_without_tool_is_retried_and_the_guess_hidden(settings, db, profile):
    steps = ["Your battery is at 99 percent.", [("system_status", {})], "Battery at 41 percent, sir."]
    client = ScriptedClient(steps)
    reg = ToolRegistry(builtin_tools(db))
    agent = Agent(Brain(settings, client=client), reg, ToolExecutor(reg, db, dry_run=True, confirm=lambda p, s: False))
    shown = []
    res = agent.run("sys", [{"role": "user", "content": "is my battery ok for the lecture today?"}], profile,
                    on_text=shown.append)
    assert res.retried and "99" not in "".join(shown) and "41" in "".join(shown)
    assert "[Robin system reminder] Use the system_status tool" in client.calls[1]["messages"][-1]["content"]
    assert not any("system reminder" in str(m.get("content")) for m in res.new_messages)  # not kept in history


def test_normal_questions_are_not_held_back(settings, db, profile):
    client = ScriptedClient(["Recursion is a function calling itself."])
    reg = ToolRegistry(builtin_tools(db))
    agent = Agent(Brain(settings, client=client), reg, ToolExecutor(reg, db, dry_run=True, confirm=lambda p, s: False))
    res = agent.run("sys", [{"role": "user", "content": "explain recursion"}], profile)
    assert not res.retried and len(client.calls) == 1


def test_history_keeps_20_turns_and_tool_records():
    from core.agent import trim_history

    h = []
    for i in range(30):
        h += [{"role": "user", "content": f"q{i}"},
              {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "get_time", "arguments": {}}}]},
              {"role": "tool", "content": "x"}, {"role": "assistant", "content": f"a{i}"}]
    t = trim_history(h)
    assert t[0] == {"role": "user", "content": "q10"} and sum(m["role"] == "user" for m in t) == 20
    assert sum(1 for m in t if m.get("tool_calls")) == 20


def test_keep_alive_five_minutes_and_16k_context():
    from core.llm import OPTIONS

    # Step 5: 48 tools + the system prompt are ~6,800 tokens; 8k overflowed after a few turns (cache lost)
    assert Settings(_env_file=None).keep_alive == "5m" and OPTIONS["num_ctx"] == 16384


def test_prompt_always_fits_the_context_window():
    from core.agent import fit_context

    turns = []
    for i in range(30):
        turns += [{"role": "user", "content": f"question {i} " + "x" * 2000}, {"role": "assistant", "content": "ok"}]
    turns.append({"role": "user", "content": "newest"})
    kept = fit_context(turns, base_chars=28000)
    assert kept[0]["role"] == "user" and kept[-1]["content"] == "newest"  # whole turns dropped, oldest first
    assert len(kept) < len(turns) and sum(len(m["content"]) for m in kept) <= (16384 - 2500) * 3.6 - 28000
    assert fit_context(turns[-1:], base_chars=10**9) == turns[-1:]  # never drops the newest message


def test_fast_lane_send_still_goes_through_the_gate(settings, db, profile, console):
    con, buf = console
    client = ScriptedClient([])
    asked = []
    chat = Chat(settings, profile, Brain(settings, client=client), con, db=db,
                registry=ToolRegistry(builtin_tools(db)), ask=lambda q: asked.append(q) or "yes")
    chat.handle("send hi to Rahul")
    out = buf.getvalue()
    assert client.calls == [] and len(asked) == 1  # no model, but the yes/no gate still asked
    assert "to: Rahul" in out and "Dry run: nothing was actually sent." in out
    assert db.recent_actions(1)[0]["status"] == "dry_run"
    chat.handle("message him that I'm on my way")
    assert "Who should I send it to?" in buf.getvalue() and len(asked) == 1
