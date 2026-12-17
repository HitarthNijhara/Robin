"""Errors of the WhatsApp module, in plain words (shown to the user; never real message content).

WaError is the MCP SDK's ToolError, so the server passes the message through (other exceptions are hidden as
"Error executing tool X").
"""

try:
    from mcp.server.mcpserver.exceptions import ToolError as _Base
except ImportError:  # pragma: no cover
    _Base = Exception


class WaError(_Base):
    """A failure the user should hear about, with the fix."""


class WaPermission(WaError):
    """Accessibility (to press Send) or Full Disk Access (to read) is off."""
