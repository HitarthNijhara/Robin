"""The setup-section registry and runner."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from core import persona
from core.profile import Profile, save_profile


class SetupIO(Protocol):
    """How setup talks to the user. The CLI uses the terminal; tests use a fake."""

    def say(self, text: str) -> None: ...
    def ask(self, question: str) -> str: ...
    def ask_secret(self, question: str) -> str: ...  # hidden input


def ask_and_store_secret(io: SetupIO, name: str, question: str) -> bool:
    """For setup sections that need a token: hidden input → macOS Keychain. Returns True if saved.

    The value never touches the profile, the repo, logs or the LLM.
    """
    from core import secrets

    value = io.ask_secret(question).strip()
    if not value:
        return False
    secrets.set_secret(name, value)
    io.say(f"Saved {name} to your Keychain. I won't show it again.")
    return True


STATUSES = ("done", "partial", "skipped", "failed")


@dataclass
class SectionResult:
    """What a section really did. A section may also just return a Profile (= "done").

    done     everything worked and was saved          → "Done, sir. Saved."
    partial  some checks failed, the rest was saved  → "Saved what worked…"
    skipped  the user chose later / no               → nothing more is said (the section said "Later, then")
    failed   nothing could be saved                  → "Nothing was saved for this section."
    """

    profile: Profile
    status: str = "done"

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"unknown setup status {self.status}")


@dataclass(frozen=True)
class SetupSection:
    name: str  # used in `robin setup <name>`
    title: str
    step: int  # plan step that added it
    run: Callable[[Profile, SetupIO], "Profile | SectionResult"]


_REGISTRY: dict[str, SetupSection] = {}


def register(section: SetupSection) -> None:
    _REGISTRY[section.name] = section


def sections() -> list[SetupSection]:
    return sorted(_REGISTRY.values(), key=lambda s: s.step)


def run_setup(profile: Profile | None, io: SetupIO, path: Path, only: str | None = None) -> Profile:
    """Run every section (or just `only`), save the profile after each, and return it."""
    profile = profile or Profile()
    if only is not None and only not in _REGISTRY:
        raise KeyError(only)

    todo = [_REGISTRY[only]] if only else sections()
    if not only:
        for line in persona.SETUP_INTRO:
            io.say(line)

    unfinished: list[str] = []
    status = "done"
    for section in todo:
        result = section.run(profile, io)
        if not isinstance(result, SectionResult):
            result = SectionResult(result)
        status = result.status
        if status in ("done", "partial"):  # only a section that really saved something counts as set up
            profile = result.profile
            if section.name not in profile.sections_done:
                profile = profile.model_copy(update={"sections_done": [*profile.sections_done, section.name]})
            save_profile(profile, path)
        if status != "done":
            unfinished.append(f"{section.name} ({'not yet' if status == 'skipped' else status})")

    a = profile.address_as
    if only:
        line = {"done": persona.SETUP_DONE_SECTION, "partial": persona.SETUP_PARTIAL_SECTION,
                "failed": persona.SETUP_FAILED_SECTION, "skipped": ""}[status]
        if line:
            io.say(line.format(a=a, name=only))
    elif unfinished:
        io.say(persona.SETUP_UNFINISHED.format(a=a, todo=", ".join(unfinished)))
    else:
        io.say(persona.SETUP_DONE.format(a=a))
    return profile
