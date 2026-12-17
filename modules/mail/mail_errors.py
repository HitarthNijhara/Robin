"""Errors the Mail module reports to Robin as plain messages (never email text, never secrets).

MailError is the MCP SDK's ToolError, so the server passes the message through (other exceptions are hidden as
"Error executing tool X"). The subclasses name the real cause, so setup can say the real fix.
"""

try:
    from mcp.server.mcpserver.exceptions import ToolError as _Base
except ImportError:  # pragma: no cover
    _Base = Exception


class MailError(_Base):
    """A failure the user should hear about, with the fix."""


class MailTimeout(MailError):
    """Mail didn't answer in time: almost always still syncing / downloading an account."""


class MailPermission(MailError):
    """macOS doesn't let the app running Robin control Mail (Automation is off)."""


class MailNotRunning(MailError):
    """Mail isn't open and couldn't be started."""
