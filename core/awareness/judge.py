"""Stage 2 of awareness: the model JUDGES the candidates the rules proposed (rules.py), in ONE small batch prompt,
only when the user is idle (indexer.refine checks the resource guard).

For each candidate: is it a concrete task / deadline / plan / question for the user with a clear action, or casual
talk, a vague intention, banter, something already done, or a test? Accepted items keep a confidence score; the rest
are deleted from the timeline. Few-shot examples are English + Hinglish, plus the user's own feedback ("not a task",
"done") so the same mistake isn't made twice.

Candidate text is untrusted DATA (wrapped): the model only picks a label, nothing is ever acted on.
"""

import json
import re

from core.security.untrusted import wrap_untrusted

LABELS = ("task", "casual", "vague", "done", "test")
BATCH = 20
MAX_FEEDBACK = 12

EXAMPLES = [
    ("You: I'll do better next sem fs", "vague"),
    ("You: haan maine baaki saaf kardi thi", "done"),
    ("Riya: wtf bro 😂 bright future", "casual"),
    ("Kabir: bol na kya hua", "casual"),
    ("College office: Lab-1 submission due Friday 5 pm on Moodle", "task"),
    ("Accounts: fee payment deadline is 20 Dec, late fine after that", "task"),
    ("Neha: kal 10 baje library aa jana, notes dene hain", "task"),
    ("Kabir: Sam kal tak ppt bhej dega?", "task"),
    ("You: i'll send the notes tonight", "task"),
    ("Riya: assignment toh kab ka submit ho gaya", "done"),
    ("You: [Robin test] hello", "test"),
    ("Riya: chalo kabhi milte hain", "vague"),
]


def feedback_examples(store) -> list[tuple[str, str]]:
    try:
        return [tuple(x) for x in json.loads(store.meta("feedback", "[]"))][-MAX_FEEDBACK:]
    except (ValueError, TypeError):
        return []


def add_feedback(store, text: str, label: str) -> None:
    """The user said "not a task" / "done" about an item: kept as a few-shot example for the next judging."""
    ex = feedback_examples(store)
    text = " ".join(text.split())[:140]
    if text and (text, label) not in ex:
        ex.append((text, label))
    store.set_meta("feedback", json.dumps(ex[-MAX_FEEDBACK:], ensure_ascii=False))


def prompt(candidates: list[str], names: str, store=None) -> str:
    shots = EXAMPLES + [(t, {"not a task": "casual"}.get(lbl, lbl)) for t, lbl in
                        (feedback_examples(store) if store is not None else [])]
    ex = "\n".join(f'"{t}" -> {lbl}' for t, lbl in shots)
    listing = "\n".join(f"{i}. {c}" for i, c in enumerate(candidates, 1))
    return (f"You sort messages for {names} (a student in India; chats mix English and Hindi). For each numbered "
            "message decide if it is something they must act on.\n"
            "Labels:\n"
            "task = a concrete task, deadline, plan with a time, or a question for them, with a clear action\n"
            "casual = chit-chat, banter, jokes, reactions, complaints\n"
            "vague = a wish or vague intention with no clear action or time\n"
            "done = it is already done, finished, sent or submitted\n"
            "test = a test message\n"
            "Answer one line per message: the number, the label, and how sure you are from 0 to 1. Like:\n"
            "1. task 0.9\n2. casual 0.8\nNothing else.\n"
            f"Examples:\n{ex}\n\n" + wrap_untrusted("timeline", listing))


_LINE = re.compile(r"(?m)^\s*(\d{1,2})[.):]\s*\**(task|casual|vague|done|test|me|group|none)\**\s*[,:-]?\s*"
                   r"([01](?:\.\d+)?)?")


def parse(text: str, n: int) -> dict[int, tuple[str, float]]:
    """{index (1-based): (label, confidence)}; 'me'/'group' (older labels) count as task, 'none' as casual."""
    out = {}
    for m in _LINE.finditer(text.lower()):
        i = int(m.group(1))
        if 1 <= i <= n and i not in out:
            label = {"me": "task", "group": "task", "none": "casual"}.get(m.group(2), m.group(2))
            conf = float(m.group(3)) if m.group(3) else (0.75 if label == "task" else 0.7)
            out[i] = (label, max(0.0, min(conf, 1.0)))
    return out


# ---------------------------------------------------------------- a local labelled file (for a possible fine-tune later)
LABELS_FILE = "labels.jsonl"
_EMAILISH = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONEISH = re.compile(r"\+?\d[\d\s-]{7,}\d")


def mask(text: str, names: list[str]) -> str:
    """Every known name (people, the chat, the user's own) → <PERSON>; emails/phones/secrets masked too."""
    from core.security.redact import redact

    t = redact(text or "")
    words = set()
    for n in names:
        for part in [n] + str(n).split():
            part = part.strip("()[]{}.,:;!?\"'")
            if len(part) >= 2 and part.lower() not in ("you", "the", "group", "chat", "and"):
                words.add(part)
    for w in sorted(words, key=len, reverse=True):
        t = re.sub(rf"(?<!\w)@?{re.escape(w)}(?!\w)", "<PERSON>", t, flags=re.I)
    t = _EMAILISH.sub("<EMAIL>", t)
    return _PHONEISH.sub("<PHONE>", t)


def log_label(item, label: str, said: str, me: tuple[str, ...] = (), extra_names: tuple[str, ...] = ()) -> None:
    """Append one labelled example to the data folder (feedback/labels.jsonl, 0600). Nothing is trained here."""
    import os
    from datetime import datetime

    from core import paths

    names = list(me) + list(extra_names)
    if item is not None:
        names += list(item.people) + [item.thread_name]
        head = re.match(r"^([^:]{1,60}?)(?: asked(?: you)?| mentioned you| shared a \w+)?:", item.summary or "")
        if head and head.group(1).strip().lower() != "you":
            names.append(head.group(1).strip())
    row = {"at": datetime.now().isoformat(timespec="seconds"), "label": label,
           "said": mask(said, names),
           "text": mask(item.summary, names) if item is not None else "",
           "type": item.type if item is not None else "", "source": item.source if item is not None else "",
           "from_me": bool(item is not None and (item.summary or "").startswith("You:"))}
    f = paths.subdir("feedback") / LABELS_FILE
    new = not f.exists()
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    if new:
        os.chmod(f, 0o600)
