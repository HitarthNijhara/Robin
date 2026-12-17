"""Setup section "identity": full name → nickname → how Robin addresses the user. Every question is skippable.

Older profiles (from before full name / address existed) are asked only what's missing.
"""

from core import persona
from core.profile import IDENTITY_VERSION, Profile, clean_name, parse_address
from core.setup.registry import SetupIO, SetupSection, register


def run_identity(profile: Profile, io: SetupIO, only_missing: bool = False) -> Profile:
    full_name, nickname = profile.full_name, profile.nickname

    if not (only_missing and full_name):
        answer = clean_name(io.ask(persona.ASK_FULL_NAME))
        if answer:
            full_name = answer
        elif not full_name:
            io.say(persona.FULL_NAME_SKIPPED)

    if not (only_missing and nickname):
        answer = clean_name(io.ask(persona.ASK_NICKNAME))
        if answer:
            nickname = answer
        elif not nickname:
            io.say(persona.NICKNAME_SKIPPED)

    p = profile.model_copy(update={"full_name": full_name, "nickname": nickname})
    raw = io.ask(persona.ask_address(p))
    address = parse_address(raw, p)
    if address is None:
        if raw.strip():
            io.say(persona.ADDRESS_UNCLEAR)
        address = "sir"

    return p.model_copy(update={"address": address, "identity_version": IDENTITY_VERSION})


def run_missing_identity(profile: Profile, io: SetupIO) -> Profile:
    """For profiles saved by an older Robin: ask only for what's missing (full name, address)."""
    return run_identity(profile, io, only_missing=True)


register(SetupSection(name="identity", title="Full name, nickname, form of address", step=1, run=run_identity))
