"""Runs one tool call safely, by action level (core/tools/base.py):

    read / local     run freely
    private_write    run at once; the result's "undo" recipe is kept so "undo that" can reverse the last turn's
                     private writes (the last few turns are kept). Suggested by outside content → safety gate.
    external_write / dangerous → the safety gate (preview + yes; send_guard)

Every call is logged to action_log. Errors become a plain message, never a crash, never fake success.
"""

import re
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from core.actions.send_guard import guard_and_send
from core.security.manifest import ManifestViolation
from core.security.redact import redact
from core.security.untrusted import detect_injection
from core.tools.base import ToolError
from core.tools.registry import ToolRegistry

MAX_RESULT_CHARS = 4000  # keep tool results small for the model
UNDO_TURNS = 5  # how many earlier turns of private writes "undo that" can still reverse
UNDO_NOTE = "Say 'undo that' to reverse it."
# Results meaning "nothing happened" (no match, several matches, app not running…): never report "Done." for them.
NOTHING_DONE = {"not_found", "choose", "not_running", "need_time", "clash", "refused", "nothing_to_undo"}

# Recipients that need a clarifying question, never a guess.
UNCLEAR_RECIPIENTS = {"him", "her", "them", "he", "she", "they", "it", "the group", "group", "someone",
                      "somebody", "that person", "this person", "the person", "everyone", "everybody"}


def unclear_recipient(recipient: str) -> bool:
    return recipient.strip().lower().strip(".!?\"'") in UNCLEAR_RECIPIENTS


@dataclass
class ToolOutcome:
    tool: str
    status: str  # ok | error | blocked | dry_run | denied
    result: Any = None
    note: str = ""  # plain line for the user, e.g. "Dry run: nothing was actually sent."
    gated: bool = False
    outside_content: bool = False
    injection_hints: list[str] = field(default_factory=list)

    def for_model(self) -> str:
        """What the model sees (wrapped as untrusted data by the agent)."""
        payload = {"tool": self.tool, "status": self.status}
        if self.result is not None:
            payload["result"] = self.result
        if self.note:
            payload["note"] = self.note
        if self.status != "ok":
            payload["instruction"] = "This did NOT succeed. Tell the user plainly; do not claim it happened."
        text = json.dumps(payload, ensure_ascii=False, default=str)
        return redact(text[:MAX_RESULT_CHARS])


@dataclass
class UndoEntry:
    turn: int
    tool: str  # the private write that can be reversed
    recipe: dict  # {"tool": <hidden undo tool>, "args": {...}, "what": "the study session event"}


class ToolExecutor:
    def __init__(self, registry: ToolRegistry, db, *, dry_run: bool, confirm: Callable[[str, bool], bool]):
        self.registry = registry
        self.db = db
        self.dry_run = dry_run
        self.confirm = confirm
        self.turn = 0
        self.undo_stack: list[UndoEntry] = []

    def new_turn(self) -> None:
        """Called once per user message: "undo that" reverses everything private the LAST turn did."""
        self.turn += 1

    def undo_last(self) -> list[tuple[str, bool, str]]:
        """Reverse the most recent turn's private writes (newest first). Returns [(what, ok, note)]."""
        if not self.undo_stack:
            return []
        turn = self.undo_stack[-1].turn
        batch = [e for e in self.undo_stack if e.turn == turn]
        self.undo_stack = [e for e in self.undo_stack if e.turn != turn]
        out = []
        for e in reversed(batch):
            what = e.recipe.get("what") or e.tool
            tool = self.registry.get(e.recipe.get("tool", ""))
            if tool is None:
                out.append((what, False, "no way to reverse it"))
                continue
            try:
                tool.func(dict(e.recipe.get("args") or {}))
            except Exception as err:  # report, never crash
                note = redact(str(err))
                self.db.log_action(f"undo:{e.tool}", e.recipe.get("args"), note, "error")
                out.append((what, False, note))
                continue
            self.db.log_action(f"undo:{e.tool}", e.recipe.get("args"), f"reversed {what}", "ok")
            out.append((what, True, ""))
        return out

    def run(self, name: str, args: dict | None, *, outside_source: str | None = None) -> ToolOutcome:
        args = args if isinstance(args, dict) else {}
        source = f"outside content: {outside_source}" if outside_source else "user"
        tool = self.registry.get(name)
        if tool is None or tool.hidden:  # hidden helpers (undo, previews, module internals) are Robin's own
            note = f"There's no tool called {name}."
            self.db.log_action(name, args, note, "error", source=source)
            return ToolOutcome(name, "error", note=note)
        if tool.precheck is not None:
            problem = tool.precheck(args)
            if problem:
                self.db.log_action(name, args, problem, "blocked", source=source)
                return ToolOutcome(name, "blocked", note=problem, gated=tool.gated)

        if tool.gated or (tool.kind == "private_write" and outside_source):
            # private writes suggested by outside content (an email said "add this event") need a yes too
            action = tool.action_for(args)
            if action.recipient.strip() == "" or (action.recipient != "-" and unclear_recipient(action.recipient)):
                who = action.recipient.strip() or "the recipient"
                note = f"Who should I send it to? \"{who}\" isn't specific enough for me to guess."
                self.db.log_action(name, args, "unclear recipient: asked who", "blocked", source=source)
                return ToolOutcome(name, "blocked", note=note, gated=True)
            if outside_source:
                action.triggered_by_untrusted = True
                action.source_detail = outside_source
            g = guard_and_send(
                action, lambda: tool.func(args), self.confirm,
                dry_run=self.dry_run, db=self.db, tool=name, arguments=args,
            )
            status = {"sent": "ok", "dry_run": "dry_run", "declined": "denied", "blocked": "blocked", "error": "error"}[g.status]
            note = g.note
            if status == "ok" and isinstance(g.result, dict) and g.result.get("status") in NOTHING_DONE:
                note = g.result.get("note") or "Nothing was changed."  # e.g. no matching event after all
            return ToolOutcome(name, status, result=g.result, note=note, gated=True)

        try:
            result = tool.func(args)
        except (ToolError, ManifestViolation) as e:
            return self._failed(name, args, source, str(e))
        except Exception as e:  # unexpected: the details go to the log; the user gets a plain sentence, never a crash
            from core.logs import setup_logging

            setup_logging().exception("tool %s failed unexpectedly", name)
            return self._failed(name, args, source, unexpected(e))
        note = ""
        if tool.kind == "private_write" and isinstance(result, dict):
            result = dict(result)
            recipe = result.pop("undo", None)
            if isinstance(recipe, dict) and recipe.get("tool"):
                self.undo_stack.append(UndoEntry(self.turn, name, recipe))
                turns = sorted({e.turn for e in self.undo_stack})[-UNDO_TURNS:]
                self.undo_stack = [e for e in self.undo_stack if e.turn in turns]
                note = UNDO_NOTE
        summary = json.dumps(result, ensure_ascii=False, default=str) if not isinstance(result, str) else result
        self.db.log_action(name, args, summary, "ok", source=source)
        hints = detect_injection(summary)
        return ToolOutcome(name, "ok", result=result, note=note, outside_content=tool.outside_content,
                           injection_hints=hints)

    def _failed(self, name: str, args: dict, source: str, error: str) -> ToolOutcome:
        error = plain_error(redact(error))
        self.db.log_action(name, args, error, "error", source=source)
        return ToolOutcome(name, "error", note=f"{name} failed: {error}")


_PLAIN = {
    "KeyError": "some of the app's data wasn't where I expected it (a bug on my side; it's in Robin's log)",
    "IndexError": "some of the app's data wasn't where I expected it (a bug on my side; it's in Robin's log)",
    "TypeError": "I hit a bug on my side while reading that (it's in Robin's log)",
    "AttributeError": "I hit a bug on my side while reading that (it's in Robin's log)",
    "ValueError": "some of the data had a format I didn't expect (it's in Robin's log)",
    "JSONDecodeError": "the app sent back something I couldn't read",
    "UnicodeDecodeError": "some text was in an encoding I couldn't read",
    "FileNotFoundError": "a file it needs isn't there",
    "PermissionError": "macOS didn't allow access to it (check Privacy & Security)",
    "TimeoutError": "it took too long and timed out",
    "ConnectionError": "the connection dropped",
    "OperationalError": "its database was busy or locked; try again in a moment",
}


def unexpected(e: BaseException) -> str:
    """An exception Robin didn't plan for, as a plain sentence (never "'id'" or a class name)."""
    for cls in type(e).__mro__:
        if cls.__name__ in _PLAIN:
            return _PLAIN[cls.__name__]
    return "something went wrong inside Robin (it's in Robin's log)"


_RAW = re.compile(r"(?:\b(?:Error executing tool \w+|[A-Z]\w*(?:Error|Exception|Violation|Permission|Timeout))\s*:\s*)+")


def plain_error(text: str) -> str:
    """Never show "ToolError:" / "WaError:" / "Error executing tool x:" to the user: only the plain sentence."""
    t = _RAW.sub("", text or "").strip()
    t = re.sub(r"\bError executing tool \w+\b\.?", "", t).strip(" :.")
    return t or "the app didn't finish it"


# "I couldn't do that, sir: 'id'." — a bare quoted key / name as the whole reason is raw exception text
# (a colon right after a letter or ")" and then a space: "…, sir: 'id'." / ": 404"; never a time like "02:30")
_BARE = re.compile(r"((?<=[A-Za-z)])\s*:\s+)(?:'[\w.\-]{1,40}'|\"[\w.\-]{1,40}\"|\d{1,6}|[\w.]+(?:Error|Exception)\b"
                   r"[^\n]*?)(\s*\.?)\s*$", re.M)


# Robin's internal tool names never reach the user: a few get plain words, the rest become "my tools".
_TOOL_WORDS = {"timeline_search": "your timeline", "messages_list": "your messages", "messages_read": "your messages",
               "messages_search": "your messages", "messages_replies": "your messages", "calendar_list": "your calendar",
               "reminder_list": "your reminders", "list_memories": "my memory", "recall": "my memory",
               "get_time": "the clock", "system_status": "the Mac's status"}
_TOOL_NAME = re.compile(r"`?\b(?:timeline|moodle|messages?|email|mail|calendar|reminder|wa|app|file|focus|volume|"
                        r"memory|undo|fake|system|get|list|phone)_[a-z_]{2,40}\b`?(?:\s+tool)?")


def _tool_words(m: re.Match) -> str:
    name = m.group(0).strip("`").replace(" tool", "")
    if name.startswith("moodle_"):
        return "Moodle"
    return _TOOL_WORDS.get(name, "my tools")


def user_safe(text: str) -> str:
    """The last filter before anything is shown: no exception names, MCP wrapper text or raw exception values (a
    bare 'id') ever reach the user: each becomes a plain sentence."""
    t = _RAW.sub("", text or "")
    t = re.sub(r"\bError executing tool \w+\b\.?:?\s*", "", t)
    t = re.sub(r"\b(?:ToolError|WaError|MailError|McpError)\b:?\s*", "", t)
    t = _TOOL_NAME.sub(_tool_words, t)
    return _BARE.sub(lambda m: m.group(1) + "something went wrong inside Robin (it's in Robin's log)" +
                     (m.group(2) or ""), t)
