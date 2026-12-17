"""Guards for the shell and the screen agent (used from Step 4 / Step 13).

- Destructive commands are never run without the user's confirmation; a few are blocked outright.
- File access only inside folders the user approved, and never inside the user's browsers/keychains.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from core.paths import UnsafePathError, assert_not_forbidden

# Never allowed, even with confirmation.
_BLOCK = [
    (r"\brm\s+(-[a-zA-Z]*\s+)*(/|~|\$HOME)(\s|$|/\*)", "deletes your whole disk or home folder"),
    (r"\bmkfs\b|\bnewfs", "formats a disk"),
    (r"\bdd\b.*\bof=/dev/", "writes raw to a disk"),
    (r"\bdiskutil\s+(erase|zero|secureErase|partitionDisk|reformat)", "erases a disk"),
    (r"\bcsrutil\b", "changes System Integrity Protection"),
    (r":\(\)\s*\{\s*:\|:&\s*\};:", "fork bomb"),
    (r">\s*/dev/(disk|rdisk)", "writes raw to a disk"),
]
# Allowed only after an explicit "yes".
_CONFIRM = [
    (r"\brm\b|\brmdir\b|\bsrm\b|\bunlink\b|\btrash\b", "deletes files"),
    (r"\bfind\b.*\s-delete\b", "deletes files"),
    (r"\bsudo\b|\bsu\s", "runs as admin"),
    (r"\bdiskutil\b|\bhdiutil\b|\bfdisk\b|\bgpt\b", "disk tool"),
    (r"\bkill(all)?\b|\bpkill\b", "kills processes"),
    (r"\blaunchctl\b", "changes system services"),
    (r"\bshutdown\b|\breboot\b|\bhalt\b", "shuts down the Mac"),
    (r"\bchmod\b|\bchown\b|\bchflags\b", "changes permissions"),
    (r"\bmv\b.*\s/dev/null\b|>\s*/dev/null\s*<", "discards data"),
    (r"\bgit\s+(push\s+.*--force|push\s+-f|reset\s+--hard|clean\s+-[a-z]*f)", "rewrites or deletes git work"),
    (r"\bdefaults\s+(write|delete)\b", "changes system settings"),
    (r"\bnetworksetup\b|\bscutil\b|\bpfctl\b", "changes network settings"),
    (r"\bcurl\b|\bwget\b|\bnc\b|\bscp\b|\brsync\b|\bssh\b", "talks to the network"),
    (r"\bosascript\b.*\b(delete|empty trash|quit)\b", "AppleScript that deletes/quits"),
    (r"(^|[^>])>\s*[~/\w]", "overwrites a file"),
    (r"\btruncate\b|\bshred\b", "destroys file contents"),
]


@dataclass
class CommandVerdict:
    level: Literal["ok", "confirm", "block"]
    reasons: list[str] = field(default_factory=list)


def check_command(cmd: str) -> CommandVerdict:
    block = [why for pat, why in _BLOCK if re.search(pat, cmd)]
    if block:
        return CommandVerdict("block", block)
    confirm = sorted({why for pat, why in _CONFIRM if re.search(pat, cmd)})
    return CommandVerdict("confirm", confirm) if confirm else CommandVerdict("ok")


def check_path(path: str | Path, approved_folders: list[Path]) -> Path:
    """Return the resolved path if it's inside an approved folder; raise UnsafePathError otherwise."""
    p = assert_not_forbidden(Path(path))
    for folder in approved_folders:
        f = Path(folder).expanduser().resolve()
        if p == f or f in p.parents:
            return p
    raise UnsafePathError(f"{p} is outside the folders you approved for Robin.")
