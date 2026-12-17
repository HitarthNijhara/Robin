"""Speed check: 5 everyday commands through the real chat path (fast lane, agent, tools, safety gate).

    uv run python bench/speed.py [model]               everyday commands (fast lane + model)
    uv run python bench/speed.py --questions [model]   5 questions that need the model
    uv run python bench/speed.py --mac [model]         10 everyday Mac commands (macOS module in FAKE mode:
                                                       nothing on your Mac changes)
    uv run python bench/speed.py --mail [model]        10 email commands on the FAKE mailbox (fixtures/mail):
                                                       Robin's own time; the Mail app's time: bench/mail_speed.py

Cold = model unloaded, first command right after Robin starts. Warm = model already loaded.
"Send" commands are answered "no" at the safety gate, so nothing is ever sent.
Uses a temporary data folder, never your real one.
"""

import io
import os
import subprocess
import sys
import tempfile
import time

COMMANDS = [
    "what time is it",
    "how's my battery",
    "remember my bio exam is jan 10",
    "send hi to Rahul",
    "briefly, what is inflation?",
]

# Questions only the model can answer (no fast lane): the Step 3 speed target is <= 3 s to first word, warm.
QUESTIONS = [
    "briefly, what is inflation?",
    "explain recursion briefly",
    "I'm stressed about my exams",
    "what should I study first, bio or C?",
    "good morning",
]


MAC_COMMANDS = [
    "what's on today",
    "volume to 30",
    "add a study session tomorrow at 5",
    "remind me to call mom in 2 hours",
    "am I free thursday afternoon?",
    "what's on my calendar this week?",
    "find my resume pdf",
    "undo that",
    "open vs code project robin",
    "briefly, what is inflation?",
]


MAIL_COMMANDS = [
    "any new emails?",
    "what's important in my inbox?",
    "who's waiting for a reply?",
    "unread from professors",
    "anything about the end-sem?",
    "did my TA write about the lab report?",
    "draft an email to Prof Placeholder asking for an extension on Friday's assignment",
    "make it shorter",
    "send it",
    "briefly, what is inflation?",
]


def main(model: str | None = None, commands: list[str] = COMMANDS) -> None:
    os.environ["ROBIN_HOME"] = tempfile.mkdtemp(prefix="robin-speed-")
    mail = commands is MAIL_COMMANDS
    mac = commands is MAC_COMMANDS or mail
    if mac:  # the real macOS module, but with fakes inside: no calendar, apps or files are touched
        fake = tempfile.mkdtemp(prefix="robin-speed-mac-")
        os.environ["ROBIN_MACOS_FAKE"] = os.path.join(fake, "state.json")
        os.environ["ROBIN_MACOS_HOME"] = fake
        os.environ["ROBIN_MAIL_FAKE"] = os.path.join(fake, "mail_state.json")  # the FAKE mailbox, never real mail
    from rich.console import Console

    from core import persona
    from core.cli import Chat
    from core.config import Settings
    from core.llm import Brain
    from core.profile import Profile

    settings = Settings()
    if model:
        settings = settings.model_copy(update={"model": model})
    subprocess.run(["ollama", "stop", settings.model], capture_output=True)  # start cold

    console = Console(file=io.StringIO(), width=120)
    registry = None
    if mac:
        from core.db import open_db
        from core.tools.registry import build_registry
        from memory.embed import make_embedder
        from memory.store import MemoryStore

        db = open_db()
        memory = MemoryStore(db, *make_embedder(settings))
        registry = build_registry(db, memory=memory)
        chat = Chat(settings, Profile(full_name="Sam Test", nickname="Sammy",
                                      mail_addresses=["sam.test@example.edu"], mail_college_domains=["example.edu"]),
                    Brain(settings), console, db=db, memory=memory, registry=registry, ask=lambda q: "no")
    else:
        chat = Chat(settings, Profile(full_name="Sam Test", nickname="Sammy"), Brain(settings), console,
                    ask=lambda q: "no")
    first = {}

    def mark(*_a, **_k):
        first.setdefault("t", time.monotonic())

    orig_show, orig_say, orig_print = chat._show_chunk, chat.say, console.print
    chat._show_chunk = lambda c: (mark() if c else None, orig_show(c))[1]
    chat.say = lambda *a, **k: (mark(), orig_say(*a, **k))[1]
    if chat.mail is not None:  # a draft's first word is its first streamed chunk
        orig_draft = chat.mail.drafter.on_text
        chat.mail.drafter.on_text = lambda c: (mark(), orig_draft(c))[1]

    replies = {}

    def timed(cmd: str) -> tuple[float, float]:
        first.clear()
        n = len(chat.history)
        t0 = time.monotonic()
        chat.handle(cmd)
        total = time.monotonic() - t0
        new = chat.history[n:]
        replies[cmd] = (" + ".join(c["function"]["name"] for m in new for c in m.get("tool_calls") or []),
                        next((m["content"] for m in reversed(new) if m["role"] == "assistant"), ""))
        return (first.get("t", t0 + total) - t0), total

    # COLD: model unloaded; Robin starts (warm-up begins in the background) and you immediately ask
    # something that needs the model.
    chat.start_warm_up()
    c_first, c_total = timed("briefly, what is a CPU?")
    rows = [("cold", "briefly, what is a CPU? (right at start)", c_first, c_total)]
    chat._warm.join(timeout=120)
    chat.history.clear()
    # WARM: model loaded, a normal session.
    for cmd in commands:
        f, t = timed(cmd)
        rows.append(("warm", cmd, f, t))

    print(f"model: {settings.model}")
    print(f"{'':5} {'command':34} {'first word':>11} {'total':>8}")
    for kind, cmd, f, t in rows:
        print(f"{kind:5} {cmd:34} {f:10.2f}s {t:7.2f}s")
    print()
    for cmd, (tools, text) in replies.items():
        print(f"{cmd!r}: {('[' + tools + '] ') if tools else ''}{text[:160]!r}")
    if mail:
        print("(Mail module on the FAKE mailbox: these are Robin's own timings; add the Mail app's own time from "
              "bench/mail_speed.py)")
    elif mac:
        print("(macOS module in fake mode: fast-lane and tool timings are Robin's own, not EventKit's)")
    warm = rows[1:]
    print(f"warm average: first word {sum(r[2] for r in warm) / len(warm):.2f}s, total {sum(r[3] for r in warm) / len(warm):.2f}s")


if __name__ == "__main__":
    argv = sys.argv[1:]
    which = (QUESTIONS if "--questions" in argv else MAC_COMMANDS if "--mac" in argv else
             MAIL_COMMANDS if "--mail" in argv else COMMANDS)
    argv = [a for a in argv if not a.startswith("--")]
    main(argv[0] if argv else None, which)
