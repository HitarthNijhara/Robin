"""Is Ollama reusing its prompt cache? Compares the OLD prompt layout with the NEW one on the same chat.

    uv run python bench/cache_check.py [model]

OLD (Step 2): clock + memories inside the system prompt, a different set of 5 tools per message.
NEW (Step 3): the system prompt never changes, all tools (or none) in a fixed order, and the clock + memories
go at the END, inside the newest message.

For every message Ollama reports the prompt size and how long it spent reading the prompt
(`prompt_eval_duration`). Short reading time = the cached prefix was reused; only the new part was read.
A third layout, STABLE, offers all tools on every message (no tool-less fast pass).

Step 4 (many tools): `all`, `groups` (core + memory always first, then the groups the message is about) and the
same with short descriptions (`all_short`, `groups_short`):  uv run python bench/cache_check.py <model> all,groups
Step 5: add --mail to use Robin's 10 real email tools instead of the 3 email mocks (before/after the mail tools).
Uses fake memories and a temporary data folder.
"""

import os
import sys
import tempfile
import time
from datetime import datetime, timedelta

os.environ["ROBIN_HOME"] = tempfile.mkdtemp(prefix="robin-cache-")

from core import persona  # noqa: E402
from core.agent import reply_budget, with_context  # noqa: E402
from core.config import Settings  # noqa: E402
from core.llm import Brain  # noqa: E402
from core.profile import Profile  # noqa: E402
from core.tools.base import Tool, params  # noqa: E402
from core.tools.registry import ToolRegistry  # noqa: E402
from core.tools.select import ToolSelector  # noqa: E402

MESSAGES = ["briefly, what is inflation?", "how's my battery?", "I'm stressed about my exams",
            "what should I study first, bio or C?", "remember I prefer studying at night"]
MEMORIES = "- my bio end-sem is on Jan 10 (date: Sunday 10 January 2027)\n- C lab is every Thursday at 2"


def tools() -> list[Tool]:
    from core.tools.builtin import builtin_tools
    from tests.conftest import make_memory
    from core.db import DB

    db = DB()
    base = builtin_tools(db, make_memory(db))
    # a few mocks so the OLD layout's 5-of-N preselection has something to vary over
    mocks = [Tool(n, d, params(), "read", lambda a: {}, tags=t) for n, d, t in [
        ("calendar_list", "List calendar events. Use this when the user asks what's on.", ["calendar", "schedule"]),
        ("reminder_create", "Create a reminder. Use this when the user says 'remind me'.", ["remind"]),
        ("messages_search", "Search email. Use this when the user asks about emails.", ["email", "inbox"]),
    ]]
    return base + mocks


def run(layout: str, brain: Brain, profile: Profile, all_tools: list[Tool]) -> list[dict]:
    reg = ToolRegistry(all_tools)
    reg.STABLE_MAX = len(all_tools)  # NEW layout: offer all of them, always in the same order
    history: list[dict] = []
    rows = []
    t0 = datetime(2026, 12, 15, 21, 30)
    for i, msg in enumerate(MESSAGES):
        now = t0 + timedelta(minutes=2 * i)
        history.append({"role": "user", "content": msg})
        if layout == "old":
            offered = ToolSelector(all_tools).select(msg, 5)
            system = persona.build_system_prompt(profile, tools=[t.name for t in all_tools])
            system += f"\nWhat you know about the user:\n{MEMORIES}\nToday is {now:%A %d %B %Y}. It is {now:%H:%M}."
            messages = [{"role": "system", "content": system}, *history]
        else:
            # "new": no tools for general questions; "stable": all tools on every message
            offered = reg.select(msg) if layout == "new" else reg.all()
            system = persona.build_system_prompt(profile, tools=[t.name for t in all_tools])
            context = persona.context_block(now, MEMORIES if i >= 2 else "")
            messages = [{"role": "system", "content": system}, *with_context(history, context)]
        schemas = [t.schema() for t in offered] or None
        start = time.monotonic()
        first = None
        text, calls = "", []
        for kind, value in brain.chat_step(messages, schemas, profile, reply_budget(msg)):
            if kind == "text":
                first = first or time.monotonic()
                text += value
            else:
                calls = value
        total = time.monotonic() - start
        st = brain.last_stats
        rows.append({"msg": msg, "tools": len(offered), "read": st.get("prompt_eval_count"),
                     "read_s": (st.get("prompt_eval_duration") or 0) / 1e9,
                     "first": (first - start) if first else total, "total": total})
        if calls:
            history.append({"role": "assistant", "content": "",
                            "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in calls]})
            history.append({"role": "tool", "tool_name": calls[0][0], "content": '{"status": "ok"}'})
            history.append({"role": "assistant", "content": "Done."})
        else:
            history.append({"role": "assistant", "content": text.strip()})
    return rows


STEP4_MESSAGES = ["add a study session tomorrow at 5", "what's on my calendar this week?",
                  "briefly, what is inflation?", "set volume to 30", "am I free thursday afternoon?",
                  "find my resume pdf", "I'm stressed about my exams", "remind me to call mom in 2 hours"]


def with_real_email(tools: list[Tool]) -> list[Tool]:
    """Step 5: swap the 3 future-email mocks for Robin's 10 REAL email tools (real names/descriptions, mocked results)."""
    from core.mail.tools import spec_tools

    mocks = {"messages_search", "message_draft", "message_send"}
    if not any(t.name in mocks for t in tools) or any(t.name == "timeline_search" for t in tools):
        return tools
    rest = [t for t in tools if t.name not in mocks and t.group != "email"]
    out = rest + spec_tools(lambda n: (lambda a: {"status": "ok"}))
    try:  # Step 6.5: the timeline tool Robin registers too
        from core.awareness import timeline_tool

        out.append(timeline_tool(type("A", (), {"store": None})()))
    except ImportError:
        pass
    return out


def run_strategy(strategy: str, short: bool, brain: Brain, profile: Profile, mail: bool = False) -> list[dict]:
    """Step 4: Robin's real tools (+ future-module mocks, 41) offered by `strategy`, everyday messages in a row.
    Step 5 (`mail`): with the real email tools instead of the email mocks."""
    from bench.toolcall import build_tools

    tools = build_tools(short=short)
    if mail:
        tools = with_real_email(tools)
    reg = ToolRegistry(tools)
    reg.STRATEGY = strategy
    system = persona.build_system_prompt(profile, tools=reg.names())
    brain.warm_up(system, [t.schema() for t in reg.select("hello")])
    history: list[dict] = []
    rows = []
    t0 = datetime(2026, 12, 15, 21, 30)
    for i, msg in enumerate(STEP4_MESSAGES):
        history.append({"role": "user", "content": msg})
        offered = reg.select(msg)
        messages = [{"role": "system", "content": system},
                    *with_context(history, persona.context_block(t0 + timedelta(minutes=2 * i)))]
        start, first, text, calls = time.monotonic(), None, "", []
        for kind, value in brain.chat_step(messages, [t.schema() for t in offered] or None, profile,
                                           reply_budget(msg)):
            first = first or time.monotonic()
            if kind == "text":
                text += value
            else:
                calls = value
        total = time.monotonic() - start
        st = brain.last_stats
        rows.append({"msg": msg, "tools": len(offered), "read": st.get("prompt_eval_count"),
                     "read_s": (st.get("prompt_eval_duration") or 0) / 1e9,
                     "first": (first - start) if first else total, "total": total})
        if calls:
            history.append({"role": "assistant", "content": "",
                            "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in calls]})
            history.append({"role": "tool", "tool_name": calls[0][0], "content": '{"status": "ok"}'})
            history.append({"role": "assistant", "content": "Done."})
        else:
            history.append({"role": "assistant", "content": text.strip()})
    return rows


def _print(title: str, rows: list[dict]) -> None:
    print(f"\n{title}")
    print(f"{'message':40} {'tools':>5} {'prompt tokens':>14} {'re-reading':>10} {'first word':>11} {'total':>7}")
    for r in rows:
        print(f"{r['msg'][:40]:40} {r['tools']:5} {r['read'] or 0:14} {r['read_s']:9.2f}s {r['first']:10.2f}s "
              f"{r['total']:6.2f}s")
    n = len(rows)
    print(f"{'average':40} {'':5} {sum(r['read'] or 0 for r in rows) / n:14.0f} "
          f"{sum(r['read_s'] for r in rows) / n:9.2f}s {sum(r['first'] for r in rows) / n:10.2f}s "
          f"{sum(r['total'] for r in rows) / n:6.2f}s")


def main(model: str | None) -> None:
    settings = Settings()
    if model:
        settings = settings.model_copy(update={"model": model})
    brain = Brain(settings)
    profile = Profile(full_name="Sam Test", nickname="Sammy")
    mail = "--mail" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    picks = args[1].split(",") if len(args) > 1 else ["all", "groups", "all_short", "groups_short"]
    if any(p in ("old", "new", "stable") for p in picks):  # the Step 3 comparison
        all_tools = tools()
        brain.warm_up(persona.build_system_prompt(profile, tools=[t.name for t in all_tools]),
                      [t.schema() for t in all_tools])
    for layout in picks:
        if layout in ("old", "new", "stable"):
            _print(f"{layout.upper()} layout ({settings.model})", run(layout, brain, profile, all_tools))
        else:
            strategy, short = layout.replace("_short", ""), layout.endswith("_short")
            _print(f"{layout} ({settings.model}, Robin's tools + {'real email tools + ' if mail else ''}future mocks)",
                   run_strategy(strategy, short, brain, profile, mail))


if __name__ == "__main__":
    _args = [a for a in sys.argv[1:] if not a.startswith("--")]
    main(_args[0] if _args else None)
