# modules/whatsapp (Step 6)

Robin reads and sends WhatsApp through the **official WhatsApp Mac app**. No unofficial libraries (they risk a ban).

- **Read:** the app's local database, opened **read-only** (`mode=ro` + `query_only`; a private snapshot copy if the
  file is busy). Tables and columns are looked up, never assumed; an unknown layout gives a counts-only error.
  Media and voice notes are listed by type only, never opened. Needs **Full Disk Access** for the app that runs Robin
  (Terminal.app). Claude Code never has it.
- **Send:** only after the full preview and your typed `yes` (core/actions/confirm.py). A 1:1 chat opens with
  `whatsapp://send?phone=…&text=…` in the background, Robin checks the chat title is the recipient (else it aborts),
  presses the Send button via Accessibility (AXPress), verifies the message in the database and puts your previous app
  back in front. Without Accessibility the chat opens with the text typed in and you press Send. Groups: Robin opens WhatsApp's
  own chat picker with the text filled in, and you pick the group and press Send. Never media.
- **Dry run** (`ROBIN_DRY_RUN=1`, default): only a test to your own number ("Message yourself") really goes out.

Files: `wa_db.py` (read path) · `wa_ops.py` (what the module does, send rules) · `wa_send.py` (the app, or a fake) ·
`wa_fake.py` (a FAKE database from `fixtures/whatsapp/chats.json`, current + older layout) · `server.py` (MCP) ·
`test_wa.py`.

Hidden tools: `wa_status`, `wa_chats`, `wa_messages`, `wa_search`, `wa_sent`, `wa_send`. The model sees the shared
message tools (`core/messaging.py`) with `channel="whatsapp"`.

Real check (you, in Terminal.app): `uv run robin setup whatsapp`, then `uv run robin doctor` (counts only).
