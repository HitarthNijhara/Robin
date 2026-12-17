"""The user's profile (full name, nickname, how Robin addresses them), stored as JSON outside the repo.

Also holds the simple rule-based handling for chat lines like "call me X" or "address me as sir".
"""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.paths import secure_write_text

AddressMode = Literal["sir", "nickname", "first_name"]

# Bump when the identity questions change; older profiles get only the missing questions on next start.
IDENTITY_VERSION = 2
MAX_NAME_LEN = 60


class Profile(BaseModel):
    model_config = ConfigDict(extra="ignore")  # old fields (slang, emojis, roast) are dropped on load

    full_name: str = ""  # used to sign emails and formal drafts (Step 5)
    nickname: str = ""  # what friends call the user
    address: AddressMode = "sir"  # how Robin addresses the user
    identity_version: int = IDENTITY_VERSION
    # Setup sections the user has gone through (later steps add their own).
    sections_done: list[str] = Field(default_factory=list)
    # Hosts of services the user connected in setup (Moodle URL, Graph, Google…). Network allowlist.
    connected_hosts: list[str] = Field(default_factory=list)
    # Folders the user approved for Robin's file tools (Step 4+).
    approved_folders: list[str] = Field(default_factory=list)
    # Step 4 (robin setup mac): where calendar/reminder writes go once dry run is off
    mac_calendar: str = ""
    mac_reminder_list: str = ""
    # Alert on every event Robin adds (so a Google calendar notifies the phone too). None = no alert.
    calendar_alert_minutes: int | None = 30
    # Step 5 (robin setup mail): the user's own address(es) (first = test-sends go here), signature, college domains
    mail_addresses: list[str] = Field(default_factory=list)
    mail_signature: str = ""  # default: the full name
    mail_college_domains: list[str] = Field(default_factory=list)
    whatsapp_number: str = ""  # the user's OWN number (Step 6): the only place a WhatsApp test may go
    # Step 7: Moodle + calculators (asked in `robin setup moodle`; the token and calendar link live in the Keychain)
    moodle_url: str = ""  # e.g. https://lms.<college>.edu: the only Moodle host Robin may contact
    grade_scale: dict[str, float] = Field(default_factory=dict)  # letter → grade points, the college's own scale
    grade_cutoffs: dict[str, float] = Field(default_factory=dict)  # letter → minimum overall % (if the user knows)
    course_credits: dict[str, float] = Field(default_factory=dict)  # course code → credits (this semester)
    attendance_target: float = 75.0  # % the college requires
    cgpa_before: float | None = None  # CGPA before this semester (for CGPA maths)
    credits_before: float = 0.0  # credits done before this semester
    quiet_start: str = "01:00"  # Step 8: no notifications between these times (HH:MM, local); held for the
    quiet_end: str = "08:00"  # next briefing instead
    moodle_max_mb: float = 50.0  # Moodle mirror (Step 7.5): files bigger than this are skipped (listed)
    moodle_skip_types: list[str] = Field(default_factory=lambda: ["video", "audio", "archive"])
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    @property
    def first_name(self) -> str:
        return self.full_name.split()[0] if self.full_name.strip() else ""

    @property
    def signature(self) -> str:
        """How formal emails are signed: the signature from setup, else the full name."""
        return self.mail_signature.strip() or self.full_name.strip() or "[Your Name]"

    @property
    def address_as(self) -> str:
        """The word Robin uses for the user: 'sir', the nickname, or the first name."""
        if self.address == "nickname" and self.nickname:
            return self.nickname
        if self.address == "first_name" and self.first_name:
            return self.first_name
        return "sir"

    @property
    def needs_identity_update(self) -> bool:
        return self.identity_version < IDENTITY_VERSION


def load_profile(path: Path) -> Profile | None:
    """Return the saved profile, or None if there isn't one (which means first run)."""
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("profile is not an object")
        raw.setdefault("identity_version", 1)  # profiles from before full name / address existed
        return Profile.model_validate(raw)
    except (json.JSONDecodeError, ValidationError, ValueError, OSError):
        # Broken file: keep a copy so nothing is lost, then treat it as a first run.
        try:
            path.rename(path.with_suffix(".broken.json"))
        except OSError:
            pass
        return None


def save_profile(profile: Profile, path: Path) -> None:
    secure_write_text(path, profile.model_dump_json(indent=2))  # folder 700, file 600


def clean_name(raw: str) -> str:
    """Tidy a typed name ('' if nothing usable)."""
    name = raw.strip().strip("\"'`.!?,").strip()
    return re.sub(r"\s+", " ", name)[:MAX_NAME_LEN].strip()


def parse_address(answer: str, profile: Profile) -> AddressMode | None:
    """Turn an answer like 'sir', 'Sam', 'first name', '2' into an address mode (None if unclear)."""
    a = clean_name(answer).lower()
    if not a:
        return None
    if a in {"sir", "1", "sir please", "sir is fine"}:
        return "sir"
    if a in {"nickname", "my nickname", "2"} or (profile.nickname and a == profile.nickname.lower()):
        return "nickname"
    if a in {"first name", "my first name", "first", "3"} or (profile.first_name and a == profile.first_name.lower()):
        return "first_name"
    return None


# ---------------------------------------------------------------------------
# Rule-based profile updates during chat (simple on purpose; the LLM handles this later).
# ---------------------------------------------------------------------------

_LEAD = r"^(?:(?:hey|ok|okay|robin|please|just|and|so|from now on|actually|kindly)[\s,]+)*"
_TAIL = r"\s*(?:from now on|instead|please|going forward)?[.!\s]*$"
_FIRST_NAME = re.compile(_LEAD + r"(?:use|call me by|address me by) my first name" + _TAIL, re.I)
_NICKNAME = re.compile(_LEAD + r"(?:use|call me by|address me by) my nickname" + _TAIL, re.I)
_CALL_ME = re.compile(_LEAD + r"(?:call me|address me as)\s+(.+?)" + _TAIL, re.I)
_FULL_NAME = re.compile(_LEAD + r"my (?:full |real )?name is\s+(.+?)" + _TAIL, re.I)
# "call me later/tomorrow/back…" is a request, not a name.
_NOT_A_NAME = {"later", "tomorrow", "back", "tonight", "soon", "when", "if", "at", "in", "now", "after", "a", "an"}


def apply_profile_command(text: str, profile: Profile) -> tuple[Profile, str] | None:
    """If `text` changes how Robin addresses the user, return (new_profile, what_changed).

    Returns None when the message is just normal chat.
    """
    t = text.strip()
    if len(t.split()) > 10:
        return None

    if _FIRST_NAME.match(t):
        if not profile.first_name:
            return profile, "need_full_name"
        return profile.model_copy(update={"address": "first_name"}), "address_first_name"

    if _NICKNAME.match(t):
        if not profile.nickname:
            return profile, "need_nickname"
        return profile.model_copy(update={"address": "nickname"}), "address_nickname"

    m = _FULL_NAME.match(t)
    if m:
        name = clean_name(m.group(1))
        if name and len(name.split()) <= 5:
            return profile.model_copy(update={"full_name": name}), "full_name"

    m = _CALL_ME.match(t)
    if m:
        candidate = clean_name(m.group(1))
        words = candidate.split()
        if candidate and words[0].lower() not in _NOT_A_NAME and len(words) <= 3:
            if candidate.lower() == "sir":
                return profile.model_copy(update={"address": "sir"}), "address_sir"
            return profile.model_copy(update={"nickname": candidate, "address": "nickname"}), "address_nickname"

    return None
