"""Robin's WhatsApp module (Step 6): the official WhatsApp Mac app. MCP server, see manifest.toml.

All tools here are HIDDEN low-level helpers: the model never sees them. Robin's core wraps them in the shared message
tools (core/messaging.py: messages_list / messages_read / … with channel="whatsapp"), which add contact names, the
injection guard, drafting in the user's casual voice and the safety gate.

Environment (set by Robin's core): ROBIN_DRY_RUN, ROBIN_WA_SELF (the user's own number, from setup).
Tests: ROBIN_WA_DB=<fake database> (built by wa_fake.py) and ROBIN_WA_FAKE=<state.json> (sends recorded, not made).
"""

import os
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

sys.path.insert(0, str(Path(__file__).parent))

from wa_db import ChatDB  # noqa: E402
from wa_ops import WaOps  # noqa: E402


def _dry_run() -> bool:
    return os.environ.get("ROBIN_DRY_RUN", "1").strip().lower() not in ("0", "false", "no", "off")


def build() -> WaOps:
    fake = os.environ.get("ROBIN_WA_FAKE")
    if fake:
        from wa_send import FakeSender

        sender = FakeSender(fake)
    else:
        from wa_send import RealSender

        sender = RealSender()
    selves = [p for p in os.environ.get("ROBIN_WA_SELF", "").split(",") if p.strip()]
    return WaOps(ChatDB(), sender, dry_run=_dry_run(), self_phones=selves)


OPS = build()
mcp = MCPServer("whatsapp")


@mcp.tool()
def wa_status() -> dict:
    """Can Robin read WhatsApp's database? Layout, counts of chats/messages (never content)."""
    return OPS.status()


@mcp.tool()
def wa_chats(unread_only: bool = False, limit: int = 20) -> dict:
    """Chats, newest first: name, group or not, unread count, member count for groups."""
    return OPS.chats(unread_only, limit)


@mcp.tool()
def wa_find(chat: str) -> dict:
    """Which chats match a name (fuzzy, over ALL chats incl. read and archived)? Up to 3 when it's unclear."""
    return OPS.find(chat)


@mcp.tool()
def wa_messages(chat: str, limit: int = 30, since_hours: float = 0, since: str = "", until: str = "") -> dict:
    """The newest messages of one chat (by name, number or id), optionally between two ISO times. Media by type."""
    return OPS.messages(chat, limit, since_hours, since, until)


@mcp.tool()
def wa_search(text: str = "", sender_phone: str = "", days: int = 30, limit: int = 20) -> dict:
    """Messages containing some words and/or from one person, newest first."""
    return OPS.search(text, sender_phone, days, limit)


@mcp.tool()
def wa_sent(limit: int = 300) -> dict:
    """The user's own text messages (with permission, for the writing-style profile)."""
    return OPS.sent(limit)


@mcp.tool()
def wa_send(text: str, phone: str = "", group: str = "", test_to_self: bool = False) -> dict:
    """Send text (only after the user's yes in Robin's preview). Groups: opens WhatsApp's picker, the user sends."""
    return OPS.send(text, phone, group, test_to_self)


if __name__ == "__main__":
    mcp.run()
