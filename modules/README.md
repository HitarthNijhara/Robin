# modules/

One MCP server per integration, each in its own folder with its own README and tests.
Order: macos (Step 4), mail (Step 5, the Mac Mail app; outlook/Graph parked), whatsapp (Step 6), moodle (Step 7), telegram (Step 10), github + drive (Step 11). Figma and others come later.

Every module ships a `manifest.toml` (what it reads, writes, which hosts and secrets it needs, and its tools). The core refuses anything outside it. See `core/security/manifest.py`.
