"""Hinglish eval: which local model reads Hinglish DMs best (meaning AND emotion)?

30 FAKE but realistic DM snippets (bench/hinglish_eval.json): earlier messages as context, then one message to read.
Each model gets Robin's real pass-1 prompt (core/awareness/hinglish.py: glossary + context) and must give the plain
English meaning with the emotion in [brackets]. Scored: meaning (the English matches the expected regexes), emotion
(the bracket contains an accepted word), both. Plus seconds per message. One model loaded at a time (`ollama stop`).

    uv run python bench/hinglish_eval.py                                     the two default models
    uv run python bench/hinglish_eval.py qwen3-vl:8b-instruct gemma4:e4b

Local Ollama only (127.0.0.1); nothing real is read; nothing is sent.
"""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

from core.awareness import hinglish
from core.config import Settings
from core.llm import Brain, BrainError
from core.profile import Profile

CASES = json.loads((Path(__file__).with_name("hinglish_eval.json")).read_text(encoding="utf-8"))["cases"]
DEFAULT_MODELS = ["qwen3-vl:8b-instruct", "gemma4:e4b"]  # qwen3:4b dropped (broken output in the user's run)


def _msg(line: str) -> dict:
    who, _, text = line.partition(": ")
    return {"sender": who, "text": text}


def score(case: dict, english: str, tone: str) -> tuple[bool, bool]:
    meaning = all(re.search(rx, english, re.I) for rx in case["meaning"])
    emotion = any(e.lower() in tone.lower() for e in case["emotion"])
    return meaning, emotion


def run_model(model: str) -> dict:
    brain = Brain(Settings().model_copy(update={"model": model}))
    subprocess.run(["ollama", "stop", model], capture_output=True)  # start cold, one model in RAM
    got: dict[int, tuple[str, str]] = {}
    t0 = time.monotonic()
    try:
        for case in CASES:  # one call per case: each has its own context
            prompt = hinglish.reading_prompt([_msg(case["message"])], [_msg(x) for x in case["context"]],
                                             "a DM", "Sam")
            text = "".join(v for k, v in brain.chat_step([{"role": "user", "content": prompt}], None,
                                                         Profile(full_name="Sam Test"), 120) if k == "text")
            got[case["id"]] = hinglish.parse_reading(text, 1).get(1, ("", ""))
    except BrainError as e:  # Ollama went down (after the brain's own wait + one retry): partial results
        print(f"  stopped: {str(e).splitlines()[0]}")
    secs = time.monotonic() - t0
    subprocess.run(["ollama", "stop", model], capture_output=True)
    rows = []
    for c in CASES:
        if c["id"] not in got:
            continue
        en, tone = got[c["id"]]
        m, e = score(c, en, tone)
        rows.append((c, en, tone, m, e))
    n = max(1, len(rows))
    return {"model": model, "n": len(rows), "meaning": sum(r[3] for r in rows) / n,
            "emotion": sum(r[4] for r in rows) / n, "both": sum(r[3] and r[4] for r in rows) / n,
            "secs": secs / n, "misses": [f"#{c['id']} {c['message']!r} → {en!r} [{tone}]"
                                         for c, en, tone, m, e in rows if not (m and e)]}


def main(argv: list[str]) -> None:
    models = [a for a in argv if not a.startswith("--")] or DEFAULT_MODELS
    results = [run_model(m) for m in models]
    print(f"\n{'model':24} {'n':>3} {'meaning':>8} {'emotion':>8} {'both':>6} {'s/msg':>6}")
    for r in results:
        print(f"{r['model']:24} {r['n']:3} {r['meaning']:8.0%} {r['emotion']:8.0%} {r['both']:6.0%} {r['secs']:6.2f}")
    for r in results:
        print(f"\n--- {r['model']} misses ---", *(r["misses"] or ["none"]), sep="\n  ")


if __name__ == "__main__":
    main(sys.argv[1:])
