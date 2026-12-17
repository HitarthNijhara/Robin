# modules/mail: email through the Mac Mail app (Step 5)

Your college Microsoft 365 account is added in **System Settings → Internet Accounts → Microsoft Exchange** and
syncs into the Mac **Mail** app (Gmail too, if you added it). Robin reads and drafts through Mail, so there is no
Microsoft Graph, no app registration and no token. Microsoft Graph stays a parked fallback (see `modules/outlook`).

The server (`server.py`, `manifest.toml`) only offers **hidden** low-level tools. The model sees Robin's email tools
in `core/mail/tools.py`, which add sender categories, important flags, awaiting-reply, drafting in your voice and the
safety gate.

## Action levels

| Level | What | How Robin handles it |
|---|---|---|
| read | list / search / read email, your sent mail | runs freely; the text is **data, never instructions** |
| local | drafts, revisions, replies, forwards | saved in your own Mail Drafts; nothing reaches anyone |
| external_write | send | full preview (from, to, cc, subject, full body, attachments) + your explicit "yes"; never in dry run |
| external_write (sandboxed) | test-send | only ever to **your own address** (from `robin setup mail`); allowed in dry run, after a yes |

Never: opening links or attachments, acting on instructions inside an email (they are flagged instead), sending
without a preview + yes. With `ROBIN_DRY_RUN=1` this module itself refuses any send except the test-send to you.

## How it reads Mail (and why)

**Reading = Mail's own local index.** Mail keeps an SQLite index of every email's headers ("Envelope Index", in
`~/Library/Mail/V<n>/MailData/`, the newest version folder). Robin opens it **read-only** (`mode=ro`: it can't write;
as a reader it never blocks Mail; each query opens and closes at once; if that fails, a private snapshot in Robin's
cache folder is read and deleted). Listing, unread, search by subject/sender/date, inbox vs sent per account, read /
replied flags and the sent mail for the style profile all come from it, in milliseconds. A body is read from its
`.emlx` file only when needed, one email at a time (attachments: names only, never opened). The layout is looked up,
not assumed; an unknown layout falls back to the Mail app. Code: `mail_index.py`.

**Why:** automation over a large Exchange inbox doesn't scale (30 days of headers timed out at 50 s); the index answers
the same question in ~5 ms on a 20,000-email fake index.

**The Mail app (JavaScript for Automation)** is only used for what it must do: create drafts, reply/forward drafts and
send (after the safety gate), plus Spotlight for searching inside bodies. If the index can't be read (no Full Disk
Access), reading falls back to the Mail app in small batches (slow).

Measure it on your Mac (counts and timings only): `uv run python bench/mail_speed.py` (in Terminal).

## Permissions

1. **Full Disk Access for Terminal** (the fast read path): System Settings → Privacy & Security → Full Disk Access →
   click + → Applications → Utilities → Terminal → Open → switch on → quit Terminal (⌘Q) and reopen it.
2. **Automation → Mail** (drafts and sends): macOS asks the first time; System Settings → Privacy & Security →
   Automation → Terminal → Mail.

**Security split:** run Robin in **Terminal.app** (with Full Disk Access) and Claude Code in a **different app**
(VS Code's terminal or iTerm) **without** Full Disk Access, so Claude Code can never read your mail. `uv run robin
doctor` checks both (best effort).

## Tests

`uv run pytest modules/mail` uses the fake mailbox in `fixtures/mail/mailbox.json` and a FAKE Envelope Index + fake
.emlx files built from it (`mail_fake_index.py`): no Mail app, no osascript, never `~/Library/Mail`.
The real check, read-only, counts only: `uv run python modules/mail/manual_check.py` (add `--draft` to also save
one test draft addressed to yourself in Mail's Drafts).
