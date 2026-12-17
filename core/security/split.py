"""The security split (Step 5): Robin runs in Terminal.app, which has Full Disk Access (needed to read Mail's local
index). Claude Code must run in a DIFFERENT app (VS Code's terminal, iTerm…) WITHOUT Full Disk Access, so it can
never read the user's mail. `robin doctor` checks this, best effort: it finds which app each process runs in by
walking up its parent processes to the first ".app".
"""

import os
import re

import psutil

_APP = re.compile(r"/([^/]+)\.app/")


def app_of(pid: int | None = None) -> str:
    """The macOS app a process runs inside ('Terminal', 'iTerm', 'Visual Studio Code'…), '' if unknown."""
    try:
        p = psutil.Process(pid or os.getpid())
        while p is not None:
            try:
                exe = p.exe()
            except (psutil.Error, OSError):
                exe = ""
            m = _APP.search(exe or "")
            if m:
                return m.group(1)
            p = p.parent()
    except psutil.Error:
        pass
    return ""


def in_claude_code() -> bool:
    """Is THIS process started from a Claude Code session? (Claude Code sets these in its shells.)"""
    return any(os.environ.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT"))


def claude_code_apps() -> set[str]:
    """Apps that have a Claude Code process running in them right now (best effort)."""
    apps = set()
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            name = (p.info.get("name") or "").lower()
            cmd = " ".join(p.info.get("cmdline") or []).lower()
        except (psutil.Error, OSError):
            continue
        if name == "claude" or re.search(r"(^|/)claude(\s|$)|@anthropic-ai/claude-code", cmd):
            app = app_of(p.pid)
            if app:
                apps.add(app)
    return apps


def check(full_disk_access: str) -> tuple[str, str]:
    """('ok' | 'warn' | 'bad', plain explanation). full_disk_access: the Mail index status for THIS app."""
    me = app_of() or "this terminal app"
    if full_disk_access != "granted":
        return "ok", f"{me} has no Full Disk Access, so nothing running here can read your mail"
    if in_claude_code() or me in claude_code_apps():
        return "bad", (f"Claude Code runs in {me}, which has Full Disk Access, so it could read your mail. Run Claude "
                       "Code in a different app (VS Code's terminal or iTerm) WITHOUT Full Disk Access, and Robin in "
                       "Terminal.")
    return "ok", f"Robin's app ({me}) has Full Disk Access; Claude Code isn't running in it"
