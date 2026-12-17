# modules/moodle (Step 7)

Robin reads your Moodle. **READ-ONLY**: it never submits, uploads, posts, marks or changes anything (even "viewed"
events are never sent). Every web-service function it may call is in `READ_FUNCTIONS` (`moodle_ws.py`), all of
them `get` functions; anything else is refused before a request is made.

Two routes:

- **a. Calendar export** (always on once set up): the `.ics` link from Moodle → Calendar → Import or export
  calendars → Export calendar. Gives every assignment / quiz / event deadline. The link is a secret (it carries a key):
  it lives only in your Keychain (`moodle_calendar_url`).
- **b. Mobile web-service token** (more detail): captured through the official Moodle app login flow
  (`admin/tool/mobile/launch.php?service=moodle_mobile_app`), signed in with Microsoft in your own browser. Your
  password never touches Robin. Stored only in your Keychain (`moodle_token`). Gives courses, assignments + your
  submission status, quizzes, grades, attendance (only if the attendance plugin is open to students), announcements,
  teachers / TAs and course outline PDFs (downloaded to Robin's private cache, read on the Mac with PDFKit).

  If your Moodle only hands out the token right after a fresh sign-in (it redirects to `moodlemobile://token=…`, which a
  browser can't open), use `uv run robin setup moodle --catch`: Robin's tiny catcher app (`apple/MoodleCatcher`)
  receives that address and hands it to the waiting Robin over a private socket; Robin checks it and is the only one
  that writes your Keychain. If anything is off, `uv run robin moodle check` (first line) says exactly what.

If neither works, Robin says so and Moodle answers are off.

Gentle: synced every 3 hours while Robin runs and on `/sync`, one request at a time with a pause, a plain client name
(`Robin-Moodle-Reader/1.0`), only your Moodle's host (`core/net.py`).

Files: `moodle_ws.py` (REST client + .ics parser) · `moodle_ops.py` (the snapshot) · `moodle_fake.py` (a FAKE Moodle
from `fixtures/moodle/`, for tests) · `server.py` (MCP) · `test_moodle.py`.
Set it up: `uv run robin setup moodle`. Check it: `uv run robin doctor`.
