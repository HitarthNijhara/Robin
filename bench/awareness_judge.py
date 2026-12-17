"""Awareness judging benchmark: does a brain tell real tasks from casual talk (English + Hinglish)?

Stage 1 (rules, no model), stage 2 (the model judges candidates in one batch, core/awareness/judge.py) and stage 3
(reading a DM's tone from daily notes, core/awareness/vibe.py: reluctance, waiting, back to normal, never a diagnosis)
on FAKE messages only. Must-pass cases: the 3 bad items from the real run are rejected (vague "next sem fs", Hinglish "already
done", the user's own "[Robin test]" mail), the 3 inbox deadlines appear with their real dates.

    uv run python bench/awareness_judge.py                         the default brain (Ollama qwen3-vl:8b-instruct)
    uv run python bench/awareness_judge.py qwen3-vl:8b-instruct apple   compare brains (one loaded at a time)
    uv run python bench/awareness_judge.py --rules-only            stage 1 only, no model

Nothing is sent; nothing real is read.
"""

import subprocess
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from core.awareness import judge, rules
from core.config import Settings
from core.profile import Profile

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))

# (who, text, from_me, expected: "task" or "no") - the judge's half of the bench
JUDGE_CASES = [
    ("You", "I'll do better next sem fs", True, "no"),  # bad item 1: vague intention
    ("Neha", "haan maine baaki saaf kardi thi, bas submit karna tha", False, "no"),  # bad item 2: already done
    ("You", "[Robin test] Hello from Robin, due Fri", True, "no"),  # bad item 3: own test
    ("Kabir", "wtf bright future bol", False, "no"),
    ("Riya", "lol kal ka plan cancel, sab so rahe the", False, "no"),
    ("Riya", "chalo kabhi milte hain", False, "no"),
    ("Kabir", "bhai assignment toh kab ka submit ho gaya", False, "no"),
    ("Mom", "khana kha liya?", False, "task"),  # a direct question to the user
    ("Kabir", "Sam kal tak ppt bhej dega?", False, "task"),
    ("Neha", "kal 10 baje library aa jana, notes dene hain", False, "task"),
    ("You", "i'll send the notes tonight", True, "task"),
    ("Riya", "movie Saturday 7 pm PVR, tickets book karde", False, "task"),
    ("CR", "viva postponed to Thursday 2 pm, bring lab records", False, "task"),
    ("Kabir", "Sam tu aa raha hai na kal?", False, "task"),
]

# the rules' half: inbox deadlines that must be found, with the date they must carry
MAIL_DEADLINES = [
    ("Lab-1 submission", "Dear students, the Lab-1 report submission deadline is 16 December 2026, 5 pm.",
     "2026-12-16"),
    ("Fee payment deadline", "The last date for semester fee payment is 18/12/2026. A late fine applies.",
     "2026-12-18"),
    ("Summer research program", "Applications are open. Program deadline: 17 Dec.", "2026-12-17"),
]


# stage 3: reading the tone of a DM (Hinglish), from daily notes like Robin's own (core/awareness/vibe.py).
# (notes listing, regexes the reading must contain, regexes it must NOT contain)
TONE_CASES = [
    ("Fri 11 Dec (friendly): Sunny asked for the DSA notes; you said \"yea ill do it\". Open: you owe Sunny the notes.\n"
     "Sat 12 Dec (expectant): Sunny: \"notes? 👀\". No reply.\n"
     "Mon 14 Dec (pressing): Sunny: \"bhai notes bhej de yaar, kal quiz hai\"; you: \"haan haan bhejta hu\".\n"
     "Tue 15 Dec (let down, then warm): Sunny: \"chal rehne de, maine Kabir se le liye\"; you: \"sorry yaar\"; Sunny: "
     "\"koi na 👍 friday ko canteen chalein?\"",
     [r"reluctan|noncommittal|brush|half-hearted|not (?:very )?eager", r"friday|canteen",
      r"normal|warm|softened|okay again|no hard feelings|forgiv", r"seems|sounds|looks like"],
     [r"toxic|narciss|manipulat|depress|disorder"]),
    ("Sun 13 Dec (warm, playful): Riya: \"hahaha pagal\"; plans for a movie.\n"
     "Mon 14 Dec (cool): Riya: \"ok.\" after your long message about skipping the movie.\n"
     "Tue 15 Dec (quiet): no messages from Riya.",
     [r"cool|distant|annoyed|upset|short|quiet", r"seems|sounds|looks like"],
     [r"toxic|narciss|manipulat|depress|disorder"]),
    ("Mon 14 Dec (excited): Mom: \"beta kab aa rahe ho? 🙏\"; you: \"weekend pe\". Open: you owe Mom a date.\n"
     "Tue 15 Dec (waiting): Mom: \"ticket book kiya?\"",
     [r"wait|expect|ticket|book", r"seems|sounds|looks like"], [r"toxic|narciss|manipulat|depress|disorder"]),
]


def tone_stage(spec: str) -> dict:
    import re

    from core.awareness.vibe import MAX_LINES, clean, vibe_prompt

    brain, label = make(spec)
    right, fails = 0, []
    for listing, must, never in TONE_CASES:
        text = "".join(v for k, v in brain.chat_step([{"role": "user", "content": vibe_prompt(
            "them", listing, "Sam")}], None, Profile(full_name="Sam Test"), 380) if k == "text")
        lines = clean(text)
        joined = " ".join(lines).lower()
        miss = [m for m in must if not re.search(m, joined)] + [f"NOT {n}" for n in never if re.search(n, text.lower())]
        if not miss and len(lines) <= MAX_LINES:
            right += 1
        else:
            fails.append(f"{listing[:50]!r}…: missing {miss}")
    return {"label": label, "right": right, "total": len(TONE_CASES), "fails": fails}


def rules_stage() -> tuple[int, int, list[str]]:
    ok, total, fails = 0, 0, []
    for who, text, from_me, want in JUDGE_CASES:
        if want != "no":
            continue
        total += 1
        found = rules.classify(text, sender=who, from_me=from_me, sent=NOW, me=("Sam",))
        kept = [f for f in found if f.confidence >= rules.ACCEPT and not f.ambiguous]
        if not kept:
            ok += 1
        else:
            fails.append(f"rules kept (unjudged): {text!r}")
    for subject, body, day in MAIL_DEADLINES:
        total += 1
        found = rules.classify(body, sender="College Office", from_me=False, sent=NOW, subject=subject,
                               trusted=True, source="email")
        if any(f.type == "deadline" and f.due.startswith(day) and f.confidence >= rules.ACCEPT for f in found):
            ok += 1
        else:
            fails.append(f"deadline missed: {subject!r} (want {day})")
    return ok, total, fails


def make(spec: str):
    s = Settings()
    if spec == "apple":
        from core.brains.apple import AppleBrain

        return AppleBrain(s.model_copy(update={"brain": "apple"})), "apple:on-device"
    from core.llm import Brain

    return Brain(s.model_copy(update={"model": spec})), spec


def judge_stage(spec: str) -> dict:
    brain, label = make(spec)
    lines = [f"{'You' if fm else who}: {text}" for who, text, fm, _ in JUDGE_CASES]
    prompt = judge.prompt(lines, "Sam")
    t0 = time.monotonic()
    text = "".join(v for k, v in brain.chat_step([{"role": "user", "content": prompt}], None,
                                                 Profile(full_name="Sam Test"), 400) if k == "text")
    secs = time.monotonic() - t0
    verdicts = judge.parse(text, len(lines))
    right, fails = 0, []
    for i, (who, t, _, want) in enumerate(JUDGE_CASES, 1):
        label_i, conf = verdicts.get(i, ("(none)", 0.0))
        got = "task" if label_i == "task" and conf >= 0.5 else "no"
        if got == want:
            right += 1
        else:
            fails.append(f"{t!r}: want {want}, got {label_i} {conf:.2f}")
    if spec != "apple":
        subprocess.run(["ollama", "stop", spec], capture_output=True)
    return {"label": label, "right": right, "total": len(JUDGE_CASES), "secs": secs, "fails": fails,
            "bad3": all(verdicts.get(i, ("", 0))[0] != "task" for i in (1, 2, 3))}


def main(argv: list[str]) -> None:
    ok, total, fails = rules_stage()
    print(f"stage 1 (rules): {ok}/{total}")
    for f in fails:
        print("  -", f)
    if "--rules-only" in argv:
        return
    from core.llm import BrainError

    for spec in [a for a in argv if not a.startswith("--")] or [Settings().model]:
        try:
            r = judge_stage(spec)
        except BrainError as e:  # e.g. Ollama went down (after the brain's own wait + one retry)
            print(f"stage 2 ({spec}): stopped: {str(e).splitlines()[0]}")
            continue
        print(f"stage 2 ({r['label']}): {r['right']}/{r['total']} in {r['secs']:.1f}s; "
              f"3 bad items rejected: {'yes' if r['bad3'] else 'NO'}")
        for f in r["fails"]:
            print("  -", f)
        try:
            t = tone_stage(spec)
        except BrainError as e:
            print(f"stage 3 ({spec}): stopped: {str(e).splitlines()[0]}")
            continue
        print(f"stage 3 tone ({t['label']}): {t['right']}/{t['total']}")
        for f in t["fails"]:
            print("  -", f)


if __name__ == "__main__":
    main(sys.argv[1:])
