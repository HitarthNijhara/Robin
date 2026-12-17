"""Robin's Moodle module (Step 7). MCP server, see manifest.toml. READ-ONLY.

Hidden tools only: `moodle_status` (calendar / token state, counts only), `moodle_snapshot` (everything Robin
reads, in one gentle pass) and `moodle_download` (course files into Robin's data folder, a few per call). Robin's core stores the snapshot in its own tables and answers from them.

Environment (set by Robin's core): ROBIN_MOODLE_URL (your Moodle's address, from setup). Secrets come from your
Keychain only (moodle_token, moodle_calendar_url), never from the environment.
Tests / benches: ROBIN_MOODLE_FAKE=1 → the FAKE Moodle in moodle_fake.py (fixtures/moodle), never a real one.
"""

import os
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

import logging

logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs are never logged (no token in URLs anyway)

sys.path.insert(0, str(Path(__file__).parent))


def build():
    from core import paths
    from core.net import guarded_client, host_of
    from moodle_ops import MoodleOps  # noqa: E402

    tz = os.environ.get("ROBIN_TIMEZONE") or "Asia/Kolkata"
    cache = paths.subdir("cache") / "moodle"
    files = paths.subdir("moodle") / "files"  # the mirror: moodle/files/<course>/<section>/<file>
    if os.environ.get("ROBIN_MOODLE_FAKE"):
        from moodle_fake import BASE, CAL_URL, FakeMoodle

        fake = FakeMoodle(tz=tz)
        http = guarded_client([host_of(BASE)], transport=fake.transport())  # the allowlist still applies
        return MoodleOps(BASE, fake.token, CAL_URL, http, cache, pause=0, tz=tz, files_dir=files)
    from core import secrets

    url = os.environ.get("ROBIN_MOODLE_URL", "")
    token = secrets.get_secret("moodle_token") if url else None
    cal = secrets.get_secret("moodle_calendar_url") if url else None
    if cal and host_of(cal) != host_of(url):
        cal = None  # the calendar link must be on your own Moodle
    return MoodleOps(url, token, cal, guarded_client([host_of(url)] if url else []), cache, tz=tz, files_dir=files)


OPS = build()
mcp = MCPServer("moodle")


@mcp.tool()
def moodle_status() -> dict:
    """Is the calendar link / app token working? Counts and states only."""
    return OPS.status()


@mcp.tool()
def moodle_snapshot(budget_s: float = 40) -> dict:
    """The QUICK read-only pass (deadlines + status, grades, quizzes, announcements) within a time budget."""
    return OPS.snapshot(budget_s)


@mcp.tool()
def moodle_courses() -> dict:
    """Just the course list (current and past)."""
    return OPS.courses()


@mcp.tool()
def moodle_contents(courseid: int, budget_s: float = 45) -> dict:
    """The HEAVY read-only part for ONE course: sections, texts, briefs, attendance, teachers, outline, forums."""
    return OPS.contents(courseid, budget_s)


@mcp.tool()
def moodle_download(files: list[dict], max_mb: float = 50, budget_s: float = 60) -> dict:
    """Download course files (read-only) into Robin's data folder. [{"fileurl", "dest"}] → statuses only."""
    return OPS.download(files, max_mb, budget_s)


if __name__ == "__main__":
    mcp.run()
