"""First-run setup: a small registry of setup sections.

Sections: "identity" (Step 1), "mac" (Step 4: permissions + default calendar/list), "mail" + "style" (Step 5), "whatsapp" (Step 6). Later steps register their own
(macos permissions S4, outlook S5, whatsapp S6, moodle S7, schedule S8, voice S9,
telegram S10, drive/github S11, camera S13) by calling `register(...)`.
"""

from core.setup.registry import SectionResult, SetupIO, SetupSection, register, run_setup, sections

# Import sections so they register themselves.
from core.setup import identity  # noqa: E402,F401
from core.setup import mac  # noqa: E402,F401
from core.setup import mail  # noqa: E402,F401
from core.setup import whatsapp  # noqa: E402,F401
from core.setup import moodle  # noqa: E402,F401

__all__ = ["SectionResult", "SetupIO", "SetupSection", "register", "run_setup", "sections"]
