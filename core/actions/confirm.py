"""THE one confirmation for anything that sends, deletes or can't be undone (emails, test-sends, messages, deletes,
"forget everything", `robin wipe`). Every path asks through `strict_yes`:

    the prompt says "type the full word yes"
    "yes" proceeds
    a near-yes ("y", "ye", "yeah", "ok"…) is asked ONCE more; only "yes" then proceeds
    anything else cancels

The answer keeps exactly what the user typed, so "why?" can quote it ("You typed 'y' and then 'yes'…").
tests/test_confirm_paths.py fails if any send path accepts a plain "y".
"""

from collections.abc import Callable
from dataclasses import dataclass, field

NEAR_YES = ("y", "ye", "yea", "yeah", "yep", "yup", "ya", "ok", "okay", "k", "kk", "sure", "yes please", "go ahead",
            "do it", "yess", "yse", "ues", "yes.", "yah")
NO = ("no", "n", "nope", "cancel", "stop", "don't", "dont", "nah")


def _norm(text: str) -> str:
    return (text or "").strip().lower().rstrip(".!")


@dataclass
class Answer:
    ok: bool
    typed: list[str] = field(default_factory=list)  # exactly as typed (only surrounding spaces removed)

    @property
    def quoted(self) -> str:
        return " and then ".join(f"'{t}'" for t in self.typed) if any(self.typed) else ""

    def explain(self, nothing: str = "Nothing was sent.") -> str:
        """What happened, in plain words, quoting the user exactly."""
        if self.ok:
            return f"You typed {self.quoted}, so it went ahead."
        last = _norm(self.typed[-1]) if self.typed else ""
        if last in NO:
            return f"You typed {self.quoted}, so I cancelled it. {nothing}"
        if not self.quoted:
            return f"You didn't type yes, so I cancelled it. {nothing}"
        return f"You typed {self.quoted}; I need the full word yes to act, so I cancelled it. {nothing}"


def strict_yes(ask: Callable[[str], str], what: str = "send", question: str = "") -> Answer:
    """Ask for the full word yes (one re-ask after a near-yes). `what` completes "type the full word yes to …"."""
    first = (ask(question or f"Shall I proceed? Type the full word yes to {what}, or no to cancel: ") or "").strip()
    if _norm(first) == "yes":
        return Answer(True, [first])
    if _norm(first) not in NEAR_YES:
        return Answer(False, [first])
    second = (ask(f"Type the full word yes to {what}, or no to cancel: ") or "").strip()
    return Answer(_norm(second) == "yes", [first, second])
