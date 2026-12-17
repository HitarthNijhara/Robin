"""Bench: the context layer, multi-turn ("talk to Robin like a person"). NOT run in tests or CI.

Every case is a short conversation on FAKE data only (the fake Moodle mirror, fake trackers, a temp data folder and an
in-memory keychain: nothing real is read, opened or stored). The local model (Ollama, 127.0.0.1) answers only the
turns the code doesn't; each turn is checked for words that must / mustn't appear and, where marked, that the model
wasn't needed at all.

    uv run python bench/context_eval.py            # every case
    uv run python bench/context_eval.py relist     # cases whose name contains "relist"
"""

import sys
from dataclasses import dataclass, field


@dataclass
class Turn:
    say: str
    has: list[str] = field(default_factory=list)  # all must appear (case-insensitive)
    lacks: list[str] = field(default_factory=list)  # none may appear
    no_model: bool = False  # answered in code (the context layer / a fast lane)


@dataclass
class Seq:
    name: str
    turns: list[Turn]
    setup: str = "mirror"  # mirror (fake Moodle, files downloaded + read) / trackers


SEARCH = Turn("where is recursion in the CS101 notes?", ["comes up in"], no_model=True)
CASES = [
    Seq("relist: list them re-shows the stored list, never invents Parts", [
        SEARCH, Turn("list them", ["notes.docx", "Lecture 3.pdf"], ["Part 4", "Part 5", "Part 6", "Part 7"], True)]),
    Seq("relist: typo 'lsit the,'", [SEARCH, Turn("lsit the,", ["notes.docx"], ["message incomplete", "unclear"],
                                                  True)]),
    Seq("ordinal: open 1st / 2nd is a file, never an email", [
        SEARCH, Turn("open 2nd", ["Opened notes.docx"], ["email"], True),
        Turn("open 1st pdf", ["Opened Lecture 3.pdf"], ["email"], True)]),
    Seq("ordinal: keyboard slip 'opopen 2nd'", [SEARCH, Turn("opopen 2nd", ["Opened notes.docx"], [], True)]),
    Seq("long form still works", [SEARCH, Turn("of the things you listed open the first pdf",
                                               ["Opened Lecture 3.pdf"], [], True)]),
    Seq("bare verb inherits the active file", [
        SEARCH, Turn("open 2nd", ["Opened notes.docx"], [], True),
        Turn("open", ["Opened notes.docx"], ["An app, a file, or a folder"], True),
        Turn("summarise it", ["notes.docx"], ["which file"])]),
    Seq("next one", [SEARCH, Turn("open 2nd", ["notes.docx"], [], True), Turn("next one", ["Opened demo.ipynb"], [],
                                                                              True)]),
    Seq("equally likely: numbered options, then a number", [
        SEARCH, Turn("open it", ["Which one?", "1. ", "2. "], [], True), Turn("3", ["Opened demo.ipynb"], [], True)]),
    Seq("search typo is fixed and said", [
        Turn("where is recusrion in the CS101 notes?", ["searched \"recursion\""], ["isn't in your Moodle"], True)]),
    Seq("a name from the list", [SEARCH, Turn("lecture 3 pdf", ["Lecture 3.pdf"], ["comes up in"], True)]),
    Seq("course follow-up: and grades?", [
        Turn("who teaches CS101?", ["CS101"], [], True), Turn("and grades?", ["CS101"], ["which course"], True)]),
    Seq("model answers from the card, not inventions", [
        SEARCH, Turn("which of those are pdfs?", ["Lecture 3.pdf"], ["Part 4", "Part 7"])]),
    Seq("tracker: no silent duplicate", [
        Turn("make me an internship tracker (company, role, deadline)", ["Made your internship tracker"], [], True),
        Turn("add Google SWE intern, deadline 20 Jan to my internship tracker", ["Added Google SWE intern"], [], True),
        Turn("dd Google SWE intern to my intership tracker", ["already in your internship tracker", "20 Jan"], [],
             True),
        Turn("update it", ["Updated Google SWE intern"], [], True),
        Turn("show my internship tracker", ["Google SWE intern"], [], True)], setup="trackers"),
]


def _chat(setup: str):
    """A Chat on fake data with the REAL local brain (temp data folder + in-memory keychain)."""
    import os
    import tempfile
    from pathlib import Path

    home = Path(tempfile.mkdtemp(prefix="robin-bench-"))
    os.environ.update(ROBIN_HOME=str(home), ROBIN_MOODLE_FAKE="1", ROBIN_NO_NOTIFY="1", ROBIN_DRY_RUN="1")
    import keyring

    from conftest import MemoryKeyring  # the tests' fake keychain: the real one is never touched

    keyring.set_keyring(MemoryKeyring())
    from rich.console import Console

    from core.config import Settings
    from core.db import DB
    from core.llm import Brain
    import io

    from tests import test_moodle as tm
    from tests.test_moodle_mirror import full_mirror

    settings, db = Settings(_env_file=None), DB()
    buf = io.StringIO()
    console = (Console(file=buf, force_terminal=False, width=120, color_system=None), buf)
    chat, buf, client, fake = tm.moodle_chat(settings, db, console, home, files=setup == "mirror")
    real = Brain(settings)  # the local model (Ollama on 127.0.0.1)
    chat.brain = chat.short_brain = chat.agent.brain = real
    if setup == "mirror":
        full_mirror(chat)
    used: list[str] = []
    model_reply = chat._reply
    chat._reply = lambda line, note="": (used.append(line), model_reply(line, note))[1]  # the model's path
    return chat, buf, used


def run(names: list[str]) -> int:
    failed = 0
    for case in CASES:
        if names and not any(n in case.name for n in names):
            continue
        chat, buf, used = _chat(case.setup)
        problems = []
        for t in case.turns:
            n0, model_turns = len(buf.getvalue()), len(used)
            chat.handle(t.say)
            out = " ".join(buf.getvalue()[n0:].split())
            low = out.lower()
            problems += [f"{t.say!r}: missing {h!r}" for h in t.has if h.lower() not in low]
            problems += [f"{t.say!r}: has {x!r}" for x in t.lacks if x.lower() in low]
            if t.no_model and len(used) > model_turns:
                problems.append(f"{t.say!r}: went to the model")
        failed += bool(problems)
        print(("PASS " if not problems else "FAIL ") + case.name + "".join(f"\n     {p}" for p in problems))
    print(f"{len(CASES) - failed}/{len(CASES)} passed" if not names else "done")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
