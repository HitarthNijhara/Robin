"""Errors with plain messages for the user (the core shows them as "I couldn't …: <message>").

OpsError is the MCP SDK's ToolError, so the server passes the message through (other exceptions are hidden as
"Error executing tool X").
"""

try:
    from mcp.server.mcpserver.exceptions import ToolError as _Base
except ImportError:  # pragma: no cover
    _Base = Exception


class OpsError(_Base):
    pass


class BackendError(OpsError):
    pass
