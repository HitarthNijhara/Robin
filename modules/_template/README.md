# modules/_template

A minimal MCP server that every integration copies (`cp -R modules/_template modules/<name>`).

| File | What it is |
|---|---|
| `server.py` | The MCP server (official `mcp` SDK): one read tool, one write tool |
| `manifest.toml` | What the module reads, writes, which hosts and secrets it needs, and its tools |
| `test_template.py` | Tests: loads, manifest enforced, write tool goes through the safety gate |

How a new module works:
1. Rename the tools (prefix them with the module name, e.g. `moodle_assignments`).
2. Declare every tool in `manifest.toml` with `kind = "read" | "write" | "dangerous"`.
   Write/dangerous tools also say which argument is the recipient and which is the content,
   so the preview box can show them.
3. Set `enabled = true`.
4. Keep the tests passing, with **fake data only** (see `fixtures/`).

Robin's core starts the server, only exposes tools declared in the manifest, checks the manifest on
every call, and calls write tools only after the user's explicit "yes" (never in dry run).
