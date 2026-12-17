# Robin

Robin is a personal assistant that lives in your Mac's terminal. It reads your mail, WhatsApp chats, calendar and
college Moodle, answers questions about them, drafts replies in your own writing style, and runs small automations
like a morning briefing. Everything runs on your own machine: the language model is a local Ollama model, your data
stays in a private folder in your home directory, and nothing is sent anywhere unless you type the word "yes".

```text
$ uv run robin
robin › Good morning, sir. Today is Fri 18 Dec.
        Overdue:
        - Principles of Economics: Problem set 4 (overdue since Thu 10 PM)
        Coming up:
        - Mon 21 Dec · CS101: Lab-2: Trees → due Mon 21 Dec 11:59 PM
        Moodle:
        - 3 new files in Principles of Economics: W8, W9, W11
you  › where is nash equilibrium in the econ slides?
robin › "nash equilibrium" comes up in 2 files of your Moodle materials:
        Principles of Economics (EC100): Market Design Part 1.pdf pp.10–12; Midterm review sheet.pdf p.12.
        Say "open Market Design Part 1.pdf" or "summarise Market Design Part 1.pdf".
you  › open 1st
robin › Opened Market Design Part 1.pdf (EC100, Week 6).
```

## Why

Most assistants that can read your inbox do it by sending your inbox to someone else's server. Robin was built for
one student on one 16 GB MacBook, with a simple rule: no cloud AI, ever. The model runs in Ollama on 127.0.0.1, the
data lives in `~/Library/Application Support/Robin`, secrets live in the macOS Keychain, and every outgoing message
goes through one guard that shows you the whole thing first.

It is also an experiment in how far a small local model can go when the code does the boring, exact parts (dates,
follow-ups like "open the 2nd one", counting, grade maths) and the model only does what it is good at.

## What it can do

- Mail (through the Mac Mail app): unread and important mail, "did the professor reply?", search, summaries, drafts
  and replies written in your own style, sent only after a preview and "yes".
- WhatsApp (the official Mac app, read-only database): what you missed in a group, what someone said about a topic,
  who is waiting on a reply, drafts in your chat voice. Hindi and Hinglish messages are understood.
- Calendar and Reminders (EventKit): add, move and check events, free slots, reminders with alerts; "undo that".
- Moodle (official read-only web service): courses, deadlines and submission status, grades with feedback,
  announcements, and a local mirror of your course files with search and page citations.
- Calculators: attendance and safe absences, SGPA/CGPA, what you need in the end-sem. Plain Python, never the model.
- A timeline of deadlines, plans, questions and promises pulled from mail, chats and Moodle, with a morning briefing.
- Skills: scheduled or event-driven automations (briefing, deadline alerts, new Moodle material, grade posted,
  unanswered-mail follow-ups), quiet hours, and simple trackers ("make me an internship tracker"), all set up by chat.
- Mac control: open apps and folders, volume, Focus, find files, system status.
- Memory: facts you tell it ("remember I prefer studying at night"), searchable and deletable.

## Privacy model

- The brain is a local Ollama model (default `qwen3-vl:8b-instruct`) or Apple's on-device model. Hosted LLM SDKs are
  not installed, Ollama cloud models are refused, and `robin doctor` checks both.
- Network access goes through one allowlist (`core/net.py`): localhost plus the hosts you connect in setup, such as
  your Moodle. Everything else is blocked and logged. There is no telemetry.
- Your data stays in `~/Library/Application Support/Robin` (folders 700, files 600). Tokens and passwords are stored
  only in the macOS Keychain. The repository never contains personal data; a pre-commit hook and a test enforce it.
- Text from mail, chats, web pages and files is treated as data. Instructions inside it are flagged and never acted
  on without your confirmation.
- WhatsApp and Mail data are read from the apps' own local stores, read-only. Robin never uses unofficial WhatsApp
  libraries.

See [SECURITY.md](SECURITY.md) for the details and how to report a problem.

## Requirements

- A Mac with Apple Silicon and 16 GB of memory, on a recent macOS. Robin is developed on the current release.
- [Ollama](https://ollama.com) and about 7 GB of disk for the default model.
- [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you).
- Xcode command line tools (`xcode-select --install`) for the small Swift helpers.
- Optional: the Mail app with your accounts, the WhatsApp Mac app, a Moodle site that allows the mobile app.

## Install

```bash
brew install ollama uv git
ollama pull qwen3-vl:8b-instruct
ollama pull nomic-embed-text        # small local model for memory search
git clone <this repository> robin && cd robin
cp .env.example .env                # model, dry run, Ollama address
uv sync
```

## First run

```bash
uv run robin                        # first run asks your name and how to address you
uv run robin doctor                 # local-only checks, permissions, models
```

Then connect what you use, one at a time. Each command explains which macOS permission it needs and why.

```bash
uv run robin setup mac              # Calendars, Reminders, Automation
uv run robin setup mail             # reads Mail's local index (needs Full Disk Access for Terminal)
uv run robin setup whatsapp         # reads the WhatsApp app's database (read-only)
uv run robin setup moodle           # your Moodle's address + a read-only token
uv run robin setup notifications    # builds Robin.app so notifications show as "Robin"
uv run robin skills                 # what runs on its own, and when
```

Inside the chat, `/help` lists commands. Some things to try: "what's due this week?", "any important emails from
professors?", "what did I miss in the class group today?", "add a study session tomorrow at 5", "move my briefing
to 8", "how many classes can I miss in CS101?".

## Safety

Dry run is on by default (`ROBIN_DRY_RUN=1` in `.env`). While it is on, nothing is really sent, and calendar and
reminder writes go only to a calendar and a list called "Robin Test". The one exception is a test email to your own
address, after you confirm.

Anything that sends, deletes, submits or pays shows a full preview (recipient, subject, the whole text, attachments)
and then waits for the full word "yes". "y", "ok" or "sure" get one re-ask and are never taken as consent
(`core/actions/confirm.py`). All sends go through a single guard (`core/actions/send_guard.py`) that also blocks
secret-looking text and warns when private data is going to someone new. Your own changes (an event, a reminder, the
volume) happen at once and "undo that" reverses them. Files are never deleted.

Run Robin in Terminal.app, which needs Full Disk Access to read Mail and WhatsApp. If you use an AI coding tool on
this repo, run it in a different app without Full Disk Access; `robin doctor` checks that split.

## Project layout

```text
core/          the chat loop, agent, tools and safety guards, setup, the timeline, skills, context layer
  actions/     confirmation (strict yes) and the send guard
  awareness/   the timeline: rules, indexer, briefing, nudges
  context/     follow-ups ("open the 2nd", "list them"), typo handling, the situation note
  moodle/      Moodle store, mirror and answers
  skills/      the scheduler, skills and trackers
memory/        long-term memory and the writing-style system
modules/       one MCP server per integration (macos, mail, whatsapp, moodle, ...), each with a fake for tests
skills/        built-in skill definitions (YAML) and their format
apple/         Swift helpers: on-device model bridge, Moodle login catcher, notifier
fixtures/      fake data only (example.com addresses, +91 00000 numbers)
bench/         local benchmarks (tool calling, Hinglish, context); not part of the test run
tests/         pytest suite; runs entirely on fakes
docs/          architecture and the build plan
```

`docs/ARCHITECTURE.md` explains how the pieces fit. `modules/_template` is the starting point for a new integration.

## Roadmap

The full list with what's done is in [docs/ROADMAP.md](docs/ROADMAP.md). Next up:

- Voice: wake phrase, on-device speech to text, a local voice.
- A phone remote through your own WhatsApp "message yourself" chat.
- A study assistant over your course files, plus GitHub and Drive.
- A dashboard window.
- Camera features, on demand only.
- Always-on: a launchd agent so skills run without the terminal open.

## License

MIT. See [LICENSE](LICENSE).
