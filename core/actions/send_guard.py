"""THE only way Robin sends, deletes, submits or pays. Every external_write/dangerous tool goes through here.

Action levels (core/tools/base.py):
    read            runs freely, logged
    local           Robin's own data (memory), runs at once, logged
    private_write   changes only the user sees (own event/reminder, volume, Focus, open an app): runs at once,
                    one-line confirmation + "Say 'undo that' to reverse it." (core/tools/executor.py). If outside
                    content suggested it, it comes through here instead (preview + strong yes).
    external_write  involves other people (sends, invites): preview + explicit yes, nothing real in dry run
    dangerous       deletes or loses something (delete event, quit app, move files): preview + explicit yes.
                    Files are never deleted. In dry run only sandboxed targets ("Robin Test") are touched.

For every gated action:
1. Exfiltration guard: secret-looking text is always blocked. Private data (memories, profile values,
   file contents/attachments) going to someone the user has never messaged gets a loud warning.
2. Preview: what, to whom, the FULL content, always shown.
3. "Shall I proceed? yes / no": runs only on an explicit yes.
   Actions triggered by outside content (an email, a chat, a page) say where the instruction came from.
4. ROBIN_DRY_RUN=1 (default): even after yes, nothing real happens (status dry_run).
5. Everything is logged to action_log (secrets redacted).
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from core.security.redact import find_secrets, redact

Status = Literal["sent", "dry_run", "declined", "blocked", "error"]
LOG_STATUS = {"sent": "ok", "dry_run": "dry_run", "declined": "denied", "blocked": "blocked", "error": "error"}

_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"\+?\d[\d ()-]{7,}\d")
MIN_PRIVATE_SNIPPET = 12  # ignore tiny overlaps like a first name
DRY_RUN_NOTE = "Dry run: nothing was actually sent."


@dataclass
class OutgoingAction:
    kind: str  # "send", "delete", "submit", "pay", "run"…
    channel: str  # "email", "whatsapp", "fake message"…
    recipient: str
    body: str
    subject: str = ""
    attachments: list[str] = field(default_factory=list)
    # True when the idea came from outside content (an email/chat/page said to do it), not from the user.
    triggered_by_untrusted: bool = False
    source_detail: str = ""  # where the outside instruction came from, e.g. "tool:email_search"
    # The module keeps dev writes inside a sandbox ("Robin Test" calendar/list, a test email to the user's own
    # address): may run in dry run after a yes.
    sandboxed: bool = False
    # Email: flag memories/private data in the text whoever it goes to (not only to new recipients).
    always_check_private: bool = False
    # The user's own addresses (every account in Mail): sending to yourself is never "someone new".
    own_addresses: tuple[str, ...] = ()
    # The channel's OWN history says the user has written to this recipient before (their sent mail, a WhatsApp chat
    # with their messages in it): never "someone new". Same check for email and WhatsApp.
    history_known: bool = False


@dataclass
class GuardResult:
    status: Status
    kind: str = "send"  # the action's kind, for the plain note
    warnings: list[str] = field(default_factory=list)
    blocked_because: list[str] = field(default_factory=list)
    result: Any = None
    error: str = ""

    @property
    def note(self) -> str:
        """Plain, serious line for the user (no wit)."""
        if self.status == "sent" and isinstance(self.result, dict) and self.result.get("user_note"):
            return self.result["user_note"]  # the channel's own honest result ("Sent ✓", "Not sent: …", "Not sure…")
        return {
            "sent": "Done.",
            "dry_run": DRY_RUN_NOTE if self.kind == "send" else "Dry run: nothing was actually changed.",
            "declined": "Cancelled. Nothing was sent." if self.kind == "send" else "Cancelled. Nothing was changed.",
            "blocked": "Blocked: " + "; ".join(self.blocked_because) + ". Nothing was sent.",
            "error": f"That failed: {self.error}. " + ("Nothing was sent." if self.kind == "send" else
                                                        "Nothing was changed."),
        }[self.status]


def exfiltration_check(
    action: OutgoingAction, known_recipients: Iterable[str], private_texts: Iterable[str]
) -> tuple[list[str], list[str]]:
    """Return (blocked_because, warnings)."""
    blocked, warnings = [], []
    text = f"{action.subject}\n{action.body}"
    secret_kinds = find_secrets(text)
    if secret_kinds:
        blocked.append(f"the message contains secret-looking text ({', '.join(secret_kinds)})")

    # Recipient checks only make sense for things that go to someone (not deletes, quits, moves).
    known = {r.strip().lower() for r in known_recipients} | {a.strip().lower() for a in action.own_addresses}
    found = [a.lower() for a in _ADDRESS.findall(action.recipient)]
    phones = ["".join(ch for ch in x if ch.isdigit())[-10:] for x in _PHONE.findall(action.recipient)]
    known_phones = {"".join(ch for ch in k if ch.isdigit())[-10:] for k in known if sum(c.isdigit() for c in k) >= 7}
    if action.history_known:
        is_new = False
    elif found:  # every address must be known or the user's own ("a@x, b@y (cc: c@z)", "me@x (you)")
        is_new = action.kind == "send" and any(a not in known for a in found)
    elif phones:  # a WhatsApp number: the user's own or someone they've messaged before is never "new"
        is_new = action.kind == "send" and any(p not in known_phones for p in phones)
    else:
        is_new = action.kind == "send" and action.recipient.strip() not in ("", "-") and (
            action.recipient.strip().lower() not in known)
    low = text.lower()
    leaked = [p for p in private_texts if len(p) >= MIN_PRIVATE_SNIPPET and p.lower() in low]
    if is_new:
        if leaked:
            warnings.append(f"sends {len(leaked)} piece(s) of your private data (memories/profile) to someone new")
        if action.attachments:
            warnings.append(f"attaches {len(action.attachments)} file(s) to someone new")
        warnings.append("you have never messaged this recipient before")
    elif action.always_check_private and action.kind == "send":
        if leaked:
            warnings.append(f"contains {len(leaked)} piece(s) of your private data (memories/profile)")
        if action.attachments:
            warnings.append(f"attaches {len(action.attachments)} file(s)")
    if action.triggered_by_untrusted:
        where = f" ({action.source_detail})" if action.source_detail else ""
        warnings.append(f"this was suggested by OUTSIDE content{where}, not by you")
    return blocked, warnings


def build_preview(action: OutgoingAction, warnings: list[str], dry_run: bool) -> str:
    lines = [f"{action.kind.upper()} via {action.channel}"]
    if action.kind == "send" or action.recipient.strip() not in ("", "-"):
        lines.append(f"to: {action.recipient}")
    if action.subject:
        lines.append(f"subject: {action.subject}")
    lines += ["", redact(action.body), ""]
    if action.attachments:
        lines.append("attachments: " + ", ".join(action.attachments))
    for w in warnings:
        lines.append(f"WARNING: {w}")
    if action.kind == "send" and dry_run and action.sandboxed:
        lines.append("DRY RUN is on, but this TEST goes only to your own address, so it WILL really be sent.")
    elif action.kind == "send":
        lines.append("DRY RUN is on: nothing will really be sent." if dry_run else "This WILL really be sent.")
    elif dry_run and action.sandboxed:
        lines.append("DRY RUN is on: only the Robin Test calendar/list is touched.")
    elif dry_run:
        lines.append("DRY RUN is on: nothing will really change.")
    else:
        lines.append("This can't be undone.")
    return "\n".join(lines)


def guard_and_send(
    action: OutgoingAction,
    perform: Callable[[], Any],
    confirm: Callable[[str, bool], bool],
    *,
    dry_run: bool,
    db,
    tool: str = "",
    arguments: dict | None = None,
    known_recipients: Iterable[str] | None = None,
    private_texts: Iterable[str] | None = None,
) -> GuardResult:
    """Run every check, ask the user, then perform (or only log, in dry run). Logs one action_log row.

    `confirm(preview, strong)` must show the preview and return True only on the full word yes: every caller uses
    core/actions/confirm.strict_yes (one rule for every send, test-send and delete). `strong=True` = there are
    warnings (shown in the preview).
    """
    known = db.known_recipients() if known_recipients is None else known_recipients
    private = db.memory_texts() if private_texts is None else private_texts
    source = f"outside content: {action.source_detail or 'unknown'}" if action.triggered_by_untrusted else "user"
    tool = tool or f"{action.kind}:{action.channel}"
    args = arguments if arguments is not None else {"to": action.recipient, "body": action.body}

    blocked, warnings = exfiltration_check(action, known, private)
    if blocked:
        result = GuardResult("blocked", kind=action.kind, warnings=warnings, blocked_because=blocked)
        db.log_action(tool, args, result.note, "blocked", needed_confirmation=True, user_confirmed=False, source=source)
        return result

    preview = build_preview(action, warnings, dry_run)
    confirmed = bool(confirm(preview, bool(warnings)))
    if not confirmed:
        result = GuardResult("declined", kind=action.kind, warnings=warnings)
    elif dry_run and not action.sandboxed:
        result = GuardResult("dry_run", kind=action.kind, warnings=warnings)
    else:
        try:
            result = GuardResult("sent", kind=action.kind, warnings=warnings, result=perform())
        except Exception as e:  # report plainly, never fake success
            from core.tools.executor import plain_error

            result = GuardResult("error", kind=action.kind, warnings=warnings, error=plain_error(redact(str(e))) or
                                 "the app didn't finish it")
    db.log_action(
        tool, args, result.note if result.status != "sent" else str(result.result),
        LOG_STATUS[result.status], needed_confirmation=True, user_confirmed=confirmed, source=source,
    )
    return result
