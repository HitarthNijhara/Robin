# modules/macos: Robin's Mac hands

Calendar, reminders, apps, system controls and files, as an MCP server (`server.py`, `manifest.toml`).
Nothing goes over the network.

## Action levels (see `manifest.toml`)

| Level | What | How Robin handles it |
|---|---|---|
| read | list events/reminders, free slots, running apps, Wi-Fi, file search | runs freely |
| private_write | create/edit your own event or reminder, tick off a reminder, volume, Focus, dark mode, open an app/folder/VS Code project, screenshot | runs at once, one-line confirmation + "Say 'undo that' to reverse it." |
| dangerous | delete an event or reminder, quit an app, move/rename a file | preview + your explicit "yes" first |

Files are **never deleted**. Move/rename never overwrites. Search never looks in `~/Library` or hidden folders.

## Dev sandbox

While dry run is on (`ROBIN_DRY_RUN=1`, the default), calendar and reminder **writes go only to a calendar and a
reminders list named "Robin Test"** (created if missing, in the same account as your default calendar). Your real
calendars and lists are only read; edits and deletes outside "Robin Test" are refused. Once dry run is off, writes go
to the calendar and list you chose in `uv run robin setup mac`.

## Permissions (System Settings → Privacy & Security)

macOS gives permissions to the **app that runs Robin** (Terminal, VS Code, iTerm…), not to Robin. If you start Robin
from a different app, or at login later (Step 14), grant them again for that app.

| Permission | Where | Needed for |
|---|---|---|
| Calendars → Full Access | Privacy & Security → Calendars | events |
| Reminders → Full Access | Privacy & Security → Reminders | reminders |
| Automation → System Events | Privacy & Security → Automation → your terminal app | dark mode |
| Screen & System Audio Recording | Privacy & Security → Screen & System Audio Recording | screenshots |
| Accessibility | not needed yet | (Robin doesn't click or type for you) |

`uv run robin setup mac` asks for each one, tests it and shows ✅/❌. `uv run robin doctor` shows the status any time.
Volume, opening/quitting apps, Wi-Fi status and Spotlight search need no permission.

## Focus: two ready-made shortcuts (2 minutes, once)

macOS has no command for Focus, so Robin runs two shortcuts you create once:

1. Open the **Shortcuts** app → **File → New Shortcut**.
2. Search the actions for **Set Focus**, add it, and set it to **Turn Do Not Disturb On** ("Until Turned Off").
3. Name the shortcut exactly **Robin Focus On**.
4. Make a second shortcut the same way with **Turn Do Not Disturb Off**, named exactly **Robin Focus Off**.

Test it: `shortcuts run "Robin Focus On"`, then `shortcuts run "Robin Focus Off"`.

## Times

Robin passes times exactly as you said them ("tomorrow at 5", "next Monday morning", "in 2 hours", "this Friday
evening") and `core/when.py` works out the date in your Mac's time zone (or `ROBIN_TIMEZONE`). An ambiguous hour gets
the sensible reading (a study session "at 5" is 5 PM) and Robin says which one it used.

## Tests

`uv run pytest modules/macos` uses fakes only (no calendar, no apps, no files touched). The real check, which writes
only to "Robin Test" and prints counts only:

```bash
uv run python modules/macos/manual_check.py
```
