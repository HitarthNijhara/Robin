# Roadmap

Robin is built in small steps; each one ends with tests passing on fake data. Feature-by-feature status is in
[features.md](features.md); how the pieces fit is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Done

- Step 0: Setup. Repo layout, private data folder, Keychain-only secrets, pre-commit checks for secrets and personal data.
- Step 1: Skeleton and typed chat. Terminal chat, first-run setup, the persona.
- Step 2: Brain with tools and safety. Local Ollama model, tool calling, action levels, dry run, strict yes, the
  single send guard, network allowlist, `robin doctor`.
- Step 3: Memory. Local embeddings in SQLite, corrections, duplicates, careful auto-capture, no secrets stored.
- Step 4: Mac hands. Calendar, reminders, apps, files, system status, Focus; instant private writes with undo.
- Step 5: Email through the Mac Mail app. Read from Mail's local index, drafts in the user's own writing style,
  test-send to yourself, sends only after a full preview and yes.
- Step 6: WhatsApp. Read-only access to the official Mac app's database, chat-voice drafts, sends after a yes,
  group sends through WhatsApp's own picker.
- Step 6.5: Awareness. Follow-ups and dates resolved in code, one timeline of deadlines, plans, questions and
  promises from mail and chats, the briefing and gentle nudges, on-device OCR for images, Hinglish understanding.
- Step 7: Moodle and calculators. Read-only official web service, deadlines, grades, announcements; attendance,
  safe absences and GPA maths in plain Python.
- Step 7.5: Moodle mirror. Course files downloaded and read locally, search with page citations, summaries.
- Step 8: Skills and automation. A built-in scheduler, quiet hours, catch-up rules, seven built-in skills, generic
  trackers, everything changed by chat.
- The context layer. Numbered lists with real ids ("open the 2nd", "list them"), bare verbs that follow the topic,
  typo tolerance, a context card for the model and a guard against invented lists.

## Next

- Step 9: Voice. Wake phrase, on-device speech to text, a local voice, push-to-talk.
- Step 10: Phone remote through your own WhatsApp "message yourself" chat, with confirmations for anything risky.
- Step 11: Study assistant over your course files, plus GitHub and Drive.
- Step 12: A dashboard window and gestures.
- Step 13: Vision: camera and screen features, only when asked.
- Step 14: Skill factory and always-on: new skills from a description, a launchd agent so skills run without the
  terminal open, backups.

## Later (v2)

A real-time computer companion: live screen awareness, an on-screen overlay that points and explains, visual
control of apps without APIs, workflow recording and replay, and collaboration where you can interrupt, correct or
take over at any point. The full list is in [robin-v2-features.md](robin-v2-features.md).
