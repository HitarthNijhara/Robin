"""Template MCP server. Copy this folder to modules/<name>/ to start a new integration.

Rules every module follows:
- Read tools return data. Write tools only DO the action: Robin's core shows the preview, asks
  "Shall I proceed?", handles dry run and logs. The core never calls a write tool before the user's yes.
- Declare every tool in manifest.toml. Tools that aren't declared are refused by the core.
- Network: only the hosts in the manifest, through core.net.guarded_client(...).
- Secrets: only the names in the manifest, read with core.secrets.get_secret(...). Never print them.
- Never return secrets; keep results small (they go to the model).
"""

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("template")

FAKE_NOTES = [
    {"from": "Alex Example", "text": "Lab moved to 3pm on Thursday."},
    {"from": "Prof. Placeholder", "text": "Assignment 2 is due Friday at 5pm."},
]


@mcp.tool()
def template_list_notes() -> list[dict]:
    """List recent notes (fake data for the template)."""
    return FAKE_NOTES


@mcp.tool()
def template_send_note(to: str, text: str) -> dict:
    """Send a short note to someone (template: nothing really leaves the Mac)."""
    return {"status": "delivered (template: nothing really sent)", "to": to}


@mcp.tool()
def template_undeclared_tool() -> str:
    """Not in the manifest on purpose: the core must refuse it."""
    return "this should never be reachable"


if __name__ == "__main__":
    mcp.run()
