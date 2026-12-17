"""Robin's Mail module (Step 5): the Mac Mail app, which already syncs the college Microsoft 365 account (and
Gmail, if added) through Internet Accounts. MCP server, see manifest.toml.

All tools here are HIDDEN low-level helpers: the model never sees them. Robin's core wraps them in the email tools
(core/mail/tools.py), which add sender categories, important flags, awaiting-reply, drafting in the user's voice
and the safety gate. Nothing here opens links or attachments, ever.

Environment (set by Robin's core): ROBIN_DRY_RUN, ROBIN_MAIL_SELF (the user's own address(es), from setup).
Tests: ROBIN_MAIL_FAKE=<state.json> (fake mailbox from fixtures/mail, no Mail app).
"""

import os
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

sys.path.insert(0, str(Path(__file__).parent))

from mail_ops import MailOps  # noqa: E402


def _dry_run() -> bool:
    return os.environ.get("ROBIN_DRY_RUN", "1").strip().lower() not in ("0", "false", "no", "off")


def build(fake_state: str | None = None) -> MailOps:
    if fake_state:
        from mail_fakes import FakeMailBackend

        backend = FakeMailBackend(fake_state)
    else:
        from mail_backend import real_backend

        backend = real_backend()
    selves = [a for a in os.environ.get("ROBIN_MAIL_SELF", "").split(",") if a.strip()]
    return MailOps(backend, dry_run=_dry_run(), self_addresses=selves)


OPS = build(os.environ.get("ROBIN_MAIL_FAKE"))
mcp = MCPServer("mail")


@mcp.tool()
def mail_status() -> dict:
    """Mail accounts (names, types, the user's own addresses), recent inbox count, Spotlight availability."""
    return OPS.status()


@mcp.tool()
def mail_headers(box: str = "inbox", days: int = 30, unread_only: bool = False, limit: int = 30,
                 previews: bool = True) -> dict:
    """Recent messages (newest first): sender, subject, date, read/replied flags, short preview."""
    return OPS.headers(box, days, unread_only, limit, previews)


@mcp.tool()
def mail_search(query: str = "", sender: str = "", days: int = 30, limit: int = 15) -> dict:
    """Search recent mail by words (subject, sender, body) and/or sender."""
    return OPS.search(query, sender, days, limit)


@mcp.tool()
def mail_message(id: int, thread: bool = True, images: bool = False) -> dict:
    """One email (new text only, quoted parts removed) + the earlier emails of its thread. images=True: its image
    attachments (≤ 3, base64) for Robin's on-device OCR only."""
    return OPS.message(id, thread, images)


@mcp.tool()
def mail_sent(days: int = 365, limit: int = 200, bodies: bool = False) -> dict:
    """The user's sent mail (for awaiting-reply checks and, with permission, the writing-style profile)."""
    return OPS.sent(days, limit, bodies)


@mcp.tool()
def mail_save_draft(to: list[str], subject: str, body: str, cc: list[str] | None = None, sender: str = "",
                    reply_to: int = 0, forward_of: int = 0, outgoing_id: int = 0, recreate: bool = False) -> dict:
    """Put a draft into Mail (never sends). Returns the outgoing message id for later updates."""
    return OPS.save_draft({"to": to, "cc": cc or [], "subject": subject, "body": body, "sender": sender,
                           "reply_to": reply_to, "forward_of": forward_of, "outgoing_id": outgoing_id,
                           "recreate": recreate})


@mcp.tool()
def mail_send(to: list[str], subject: str, body: str, cc: list[str] | None = None, sender: str = "",
              reply_to: int = 0, forward_of: int = 0, outgoing_id: int = 0, test_to_self: bool = False) -> dict:
    """Send an email (only ever called by Robin after the user's explicit yes in the preview)."""
    return OPS.send({"to": to, "cc": cc or [], "subject": subject, "body": body, "sender": sender,
                     "reply_to": reply_to, "forward_of": forward_of, "outgoing_id": outgoing_id}, test_to_self)


if __name__ == "__main__":
    mcp.run()
