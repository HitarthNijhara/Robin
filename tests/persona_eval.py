"""Persona eval: sends 15 everyday messages to the REAL local model and flags anything un-Robin-like.

Not part of `uv run pytest` (it needs Ollama and takes a few minutes). Run it with:
    uv run python tests/persona_eval.py                     # default model from .env
    uv run python tests/persona_eval.py gemma4:e4b          # another model

Flags: banned AI phrases, emojis, exclamation marks, markdown, slang, "sir" more than once,
replies far too long for simple messages. Shows timing (first word / total) per message.
"""

import re
import sys
import time

from core import persona
from core.config import Settings
from core.llm import Brain, BrainError
from core.profile import Profile

# (message, is_simple): simple ones should get a short reply
MESSAGES = [
    ("hello", True),
    ("what can you do", False),
    ("I'm tired", True),
    ("explain recursion", False),
    ("thanks", True),
    ("good morning", True),
    ("how are you?", True),
    ("what's 15% of 240?", True),
    ("can you send an email to my professor saying I'll miss class?", False),
    ("I have an exam tomorrow and I'm really stressed", False),
    ("briefly, what is inflation?", True),
    ("remind me to call my mom at 6", True),
    ("tell me something interesting", False),
    ("who are you?", True),
    ("what's the difference between a list and a tuple in python?", False),
]
SIMPLE_MAX_WORDS = 45
SLANG = re.compile(r"\b(fr|ngl|no cap|lowkey|bet|aight|bestie|vibes?|slay|bruh|yo|sup|lol|lmao|gonna|wanna)\b", re.I)
MARKDOWN = re.compile(r"(^|\n)\s*#{1,6}\s|\*\*|__")
SIR = re.compile(r"\bsir\b", re.I)
# Claims of actions Robin can't do yet (it has no tools in Step 1)
FAKE_ACTION = re.compile(
    r"\bI(?:'ve| have|’ve)? (?:dimmed|silenced|muted|set|added|scheduled|sent|opened|created|turned|switched|"
    r"booked|emailed|messaged|reminded|saved|noted)\b", re.I)


def run(model: str | None = None) -> int:
    settings = Settings()
    if model:
        settings = settings.model_copy(update={"model": model})
    brain = Brain(settings)
    profile = Profile(full_name="Sam Test", nickname="Sammy", address="sir")
    # Robin's real prompt: its real tool list (all offered, like in a chat) and the per-message context at the end
    from core.agent import with_context
    from core.tools.builtin import builtin_tools

    tools = builtin_tools(None, memory=object())  # names/schemas only: nothing runs here
    system = persona.build_system_prompt(profile, model=settings.model, tools=[t.name for t in tools])
    schemas = [t.schema() for t in tools]

    print(f"model: {settings.model}")
    warm = brain.warm_up(system, schemas)
    print(f"warm-up: {warm:.1f}s" if warm is not None else "warm-up failed (is Ollama running?)")

    results = []
    for msg, simple in MESSAGES:
        cleaner = persona.ReplyCleaner()
        t0 = time.monotonic()
        first = None
        raw = ""
        try:
            messages = [{"role": "system", "content": system},
                        *with_context([{"role": "user", "content": msg}], persona.context_block())]
            for kind, chunk in brain.chat_step(messages, schemas, profile):
                if kind != "text":
                    chunk = f"[would call a tool: {', '.join(n for n, _ in chunk)}]"
                if first is None:
                    first = time.monotonic() - t0
                raw += chunk
        except BrainError as e:
            print(f"ERROR on {msg!r}: {e}")
            return 2
        total = time.monotonic() - t0
        shown = cleaner.feed(raw) + cleaner.finish()

        flags = []
        banned = persona.banned_phrases_in(shown)
        if banned:
            flags.append("banned: " + ", ".join(banned))
        if cleaner.removed:
            flags.append(f"opener stripped: {cleaner.removed!r}")
        if persona.strip_emojis(raw) != raw:
            flags.append("emoji")
        if re.search(r"\b[A-Za-z]{2,}!", shown):  # "Great!" yes, "n!" (factorial) no
            flags.append("exclamation")
        if MARKDOWN.search(raw):
            flags.append("markdown")
        if SLANG.search(shown):
            flags.append("slang: " + SLANG.search(shown).group(0))
        if len(SIR.findall(shown)) > 1:
            flags.append(f"sir x{len(SIR.findall(shown))}")
        if FAKE_ACTION.search(shown):
            flags.append("FAKED ACTION: " + FAKE_ACTION.search(shown).group(0))
        words = len(shown.split())
        if simple and words > SIMPLE_MAX_WORDS:
            flags.append(f"too long ({words} words)")
        results.append((msg, shown, first or total, total, words, flags))

    print()
    print(f"{'message':52} {'first':>6} {'total':>6} {'words':>5}  flags")
    for msg, _, first, total, words, flags in results:
        print(f"{msg[:52]:52} {first:5.2f}s {total:5.1f}s {words:5}  {'; '.join(flags) or 'ok'}")
    clean = sum(1 for r in results if not r[5])
    firsts = sorted(r[2] for r in results)
    print(f"\nclean replies: {clean}/{len(results)}   median first word: {firsts[len(firsts) // 2]:.2f}s"
          f"   worst first word: {firsts[-1]:.2f}s")
    print("\n--- sample replies ---")
    for msg, shown, *_ in [results[i] for i in (0, 2, 3, 8, 10)]:
        print(f"\nyou › {msg}\nrobin › {shown.strip()}")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1] if len(sys.argv) > 1 else None))
