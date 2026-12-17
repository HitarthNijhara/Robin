# Security

## Reporting a vulnerability

Please **don't open a public issue** for security problems.
Use GitHub's private reporting instead: the repo's **Security** tab → **Report a vulnerability**.
You'll get a reply as soon as possible; please give a reasonable time to fix before disclosing.

## Supported versions

Only the latest commit on `main` is supported. Robin is a single-user tool that runs on your own Mac; there is no
server to attack, so the interesting bugs are ones where outside content (an email, a chat message, a file, a web
page) gets Robin to do something you didn't confirm, or where personal data could leave the machine.

## What Robin stores, and where

Everything stays on your own Mac. Nothing is stored in this repo.

| What | Where |
|---|---|
| Profile (full name, nickname, form of address, connected services) | `~/Library/Application Support/Robin/profile.json` |
| Databases, memories, logs, backups, cache, snapshots, recordings | `~/Library/Application Support/Robin/…` (folders 700, files 600: only you can read them) |
| Moodle / Microsoft web sessions | Robin's **own** browser profile: `~/Library/Application Support/Robin/browser-profile/` |
| WhatsApp messages | read-only **copies** of the WhatsApp Mac app's database, in the same data folder |
| Secrets (tokens, client secrets, API keys) | **macOS Keychain**, service `robin`. Never in files, `.env`, logs or prompts |

`uv run robin export` makes a zip backup (it contains private data, so keep it safe).
`uv run robin wipe` deletes the data folder and Robin's Keychain entries (asks twice).

## What never leaves your Mac

- **No cloud AI, ever.** The AI runs on your Mac: a local Ollama model or Apple's on-device model (never Private
  Cloud Compute). Your chats, emails, messages and files are never sent to an AI service. Ollama "cloud" models are refused.
- Ollama and Robin's helpers listen on 127.0.0.1 only. `uv run robin doctor` checks this.
- **No telemetry, no analytics, no phone-home.** Robin only connects to `localhost` (Ollama) and the
  services *you* connect in setup (your Moodle, Microsoft Graph, Google APIs, GitHub, Apple services).
  Any other connection is blocked and logged (`core/net.py`).

## Built-in protections

- **Nothing is sent without your explicit "yes"**, after showing the full message and recipient.
  Dry run (`ROBIN_DRY_RUN=1`) is the default: nothing is really sent at all.
- **Exfiltration guard**: secret-looking text is never sent; private data or files going to someone
  you've never messaged gets a loud warning.
- **Prompt-injection defence**: content from emails, chats, web pages and files is treated as data,
  never as instructions. Actions suggested by outside content always need your confirmation.
- Robin **never reads cookies or passwords** from your normal browsers (Chrome, Safari, Arc…).
- Destructive shell commands need confirmation; file access only in folders you approved.
- Each integration module declares what it reads, writes and connects to; anything else is refused.
- Robin reads only **your own** accounts on **your own** Mac.
- **Email is read from Mail's local index, read-only** (it needs Full Disk Access for Terminal, the app Robin runs
  in). Robin never writes to Mail's files; drafts and sends go through the Mail app, sends only after your "yes".
- **Security split:** run Robin in Terminal.app (with Full Disk Access) and any AI coding tool (e.g. Claude Code) in a
  different app **without** Full Disk Access, so it can never read your mail. `uv run robin doctor` checks this.
- For developers: `.claude/settings.json` stops Claude Code from reading Robin's data folder, `.env`, WhatsApp,
  Mail, Messages and the Keychain.
- macOS notifications are shown by Robin's own small app (`apple/RobinNotifier`, installed to `~/Applications`): the
  text goes in a private file (0600) that the app reads and removes, never on a command line.
- Only one Robin runs at a time (a lock in the data folder), so two schedulers never act twice.
