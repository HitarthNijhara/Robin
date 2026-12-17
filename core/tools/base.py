"""One way to define a tool: name, description, JSON parameters, kind (its ACTION LEVEL), and the function.

    kind = "read"            runs freely (list events, search files, battery…)
    kind = "local"           changes only Robin's own data (memory): no confirmation, still logged
    kind = "private_write"   changes only the user sees (own event/reminder, volume, Focus, open an app):
                             runs at once, one-line confirmation + "Say 'undo that' to reverse it."
    kind = "external_write"  involves other people (sends, invites, anything that notifies someone):
                             preview + explicit yes (send_guard), never in dry run
    kind = "dangerous"       deletes or loses something (delete event, quit an app, move/rename files):
                             preview + explicit yes (send_guard). Files are never deleted, at most moved.
("write" is the old name of external_write and still accepted.) Every call goes to action_log.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from core.actions.send_guard import OutgoingAction

ToolKind = Literal["read", "local", "private_write", "external_write", "dangerous"]
KINDS = ("read", "local", "private_write", "external_write", "dangerous")
GATED = ("external_write", "dangerous")


class ToolError(Exception):
    """Raise inside a tool for a failure the user should hear about (message is shown, secrets redacted)."""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict  # JSON Schema object: {"type": "object", "properties": {...}, "required": [...]}
    kind: ToolKind
    func: Callable[[dict], Any]
    source: str = "builtin"  # "builtin" or the MCP module name
    # True if results come from outside (emails, chats, web pages, files): they may contain injected instructions.
    outside_content: bool = False
    # For write/dangerous tools: how to describe the action in the preview box.
    to_action: Callable[[dict], OutgoingAction] | None = None
    tags: list[str] = field(default_factory=list)  # keywords for tool selection
    group: str = "core"  # tool group (core, memory, calendar, reminders, apps, system, files…) for selection
    hidden: bool = False  # runnable by Robin itself (e.g. undo) but never offered to the model
    # Its module keeps dev writes inside a sandbox ("Robin Test" calendar/list, a test email to the user's own
    # address), so after a yes it may run even in dry run.
    sandboxed: bool = False
    # Checked BEFORE any preview: returns a plain message when the action can't go ahead yet (e.g. "the draft still
    # has [date] to fill in"), or None.
    precheck: Callable[[dict], str | None] | None = None

    def __post_init__(self):
        if self.kind == "write":
            self.kind = "external_write"
        if self.kind not in KINDS:
            raise ValueError(f"tool {self.name}: kind must be one of {', '.join(KINDS)}")
        self.parameters = self.parameters or {"type": "object", "properties": {}}

    @property
    def gated(self) -> bool:
        return self.kind in GATED

    def schema(self) -> dict:
        """The format Ollama expects for native tool calling."""
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": self.parameters},
        }

    def action_for(self, args: dict) -> OutgoingAction:
        if self.to_action:
            return self.to_action(args)
        recipient = str(args.get("to") or args.get("recipient") or args.get("target") or "-")
        body = str(args.get("text") or args.get("body") or args.get("message") or args)
        return OutgoingAction(
            kind="delete" if self.kind == "dangerous" else "send", channel=self.name, recipient=recipient, body=body,
            sandboxed=self.sandboxed,
        )


def params(properties: dict[str, dict] | None = None, required: list[str] | None = None) -> dict:
    """Small helper to write JSON parameter schemas."""
    return {"type": "object", "properties": properties or {}, "required": required or []}
