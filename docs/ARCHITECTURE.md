# Robin architecture

Robin is a personal, Jarvis-style AI assistant ("personal AI operating system") that runs entirely on
the user's own Mac. It reads the user's own services (college LMS, email, calendar, chats, files,
GitHub…), understands what they want, picks tools, does multi-step tasks on the laptop, remembers
what matters and proactively helps. Everything personal (who the user is, their projects, their
college) is configured in setup and stored in the user's data folder, never in this repo.

## Hard constraints

| Constraint | Detail |
|---|---|
| Mac only | macOS on Apple Silicon. |
| 16 GB RAM | Only **one** LLM loaded at a time. Models unload when idle. |
| Free to run | Local models through Ollama. No paid APIs. Free official APIs (Moodle, Microsoft Graph, Google, GitHub, Telegram Bot API) are fine. |
| Safety | Reading is free. Anything that **sends, deletes, submits or pays** needs a preview + explicit "yes". Every action is logged. |
| Dev safety | `ROBIN_DRY_RUN=1` by default: nothing is ever really sent. All sends go through one guard. |
| No risky hacks | No unofficial WhatsApp libraries (account-ban risk). |
| **No cloud AI, ever** | Brains are only Apple's on-device model (never Private Cloud Compute) and local Ollama models. No hosted LLM, not even as an option; Ollama `:cloud` models are refused. |
| Localhost only | Ollama and Robin's helpers listen on 127.0.0.1. `robin doctor` checks it. |
| Privacy | 100% local. No telemetry. Secrets in the macOS Keychain, user data in `~/Library/Application Support/Robin/`. See [SECURITY.md](../SECURITY.md). |

## Three parts

1. **Brain**: a local model behind one interface (`core/brains/`): Ollama (default `qwen3-vl:8b-instruct`) or Apple's on-device model via Robin's own Swift helper on 127.0.0.1 (`apple/`), + agent loop.
2. **Hands**: modules that act on the Mac and in apps.
3. **Face**: terminal chat, then on-device voice, a HUD dashboard and a phone remote through the user's own WhatsApp "Message yourself" chat.

## The 10 engines

Most features are combinations of these:

| # | Engine | What it does |
|---|---|---|
| 1 | Connectors | Pull data from apps into one standard format |
| 2 | Memory + knowledge base | SQLite + vector search over everything Robin has seen |
| 3 | Extractor | LLM turns messy text into structured rows (deadlines, tasks…) |
| 4 | Generic tracker | One reusable "list of things with fields + status" |
| 5 | Calculators | Plain Python, no AI, always exact (GPA, attendance, budgets) |
| 6 | Generators | LLM + templates (emails, summaries, quizzes, reports) |
| 7 | Hands | Mac control: apps, files, calendar, mail, messages, system info |
| 8 | Workflow engine | Triggers (time / event / condition) → steps → log |
| 9 | Modes | Persona + allowed tools + dashboard layout (study, coding, focus…) |
| 10 | Dashboard widgets | Every tracker/calculator exposes a card |

## Skills

A **skill** is one small YAML file that combines engines. New features are new skill files, not new
code, tables or services.

```yaml
# skills/attendance-guard.yaml
name: attendance-guard
trigger: { schedule: "daily 20:00" }
uses: [moodle.attendance, calc.safe_absences]
rule: "if any course < 78% or safe_absences <= 1"
then: [notify, dashboard.card]
say: "{address}, {course} is at {pct} percent. You can afford to miss {n} more classes."
```

## Data model

Entity types: `person, course, project, event, task, deadline, document, message, grade, attendance,
transaction, log_entry` + `memory_fact` (links to any entity) + `action_log` (every tool call).
Trackers are filtered views over these, never new tables. The database lives in the user's data
folder, not the repo.

## Memory (`memory/`)

- Facts live in `memory_fact` (text, kind fact/preference/plan/date/person/decision, optional linked entity,
  source "user"/"captured", created/updated/last used, a real `event_date`). Their embeddings live in a
  sqlite-vec index (`memory_vec`) in the same database file.
- Embeddings: local `nomic-embed-text` through Ollama (274 MB). Chosen over Apple's built-in NaturalLanguage
  sentence embedding with `bench/embeddings.py` (90% vs 50% top-1 on 20 fake memories). Without it: keyword mode.
- Before each model answer, the few relevant memories (plus dated ones for "this week/month" questions) go at the
  END of the prompt, wrapped as untrusted data. Tools: remember, recall, forget, update_memory, list_memories;
  fast lane + `/memories`. Corrections update, near-duplicates are caught, dates are real dates.
- Auto-capture is rule-based (`memory/capture.py`): only facts the user clearly stated, never guesses or moods.
- Never stored: passwords, PINs, OTPs, card/bank/ID numbers, tokens (`memory/safety.py`). "Forget" zeroes the
  vector, then deletes (`secure_delete` on); "forget everything" needs two confirmations and compacts the file.

## Email + the user's writing style (Step 5)

- `modules/mail` (MCP server): HIDDEN low-level tools (headers, search, message + thread, sent, save draft, send).
  Reads come from Mail's local index (`mail_index.py`, read-only, milliseconds); drafts and sends go through the Mail
  app; with dry run on it refuses every send except the test-send to the user's own address.
- `core/mail/`: email behind the shared message tools (see the WhatsApp section: list unread/recent/important by
  sender type, search, read, replies, draft, revise, reply, forward, send, test-send); sender categories in the person table (professor / TA /
  admin / club / friend / other, shown as "contact"), guessed SILENTLY with a confidence (college domain + course mail →
  professor/TA, office names → admin, …) and a source ranked mail guess < the user's fix (/people, or asked in the
  moment when drafting to an unsure person changes the tone) < Moodle (Step 7: `PeopleBook.moodle_sync`, Teacher =
  professor, Non-editing teacher = TA); a higher-trust source overwrites, never the reverse); important flags (deadline, announcement,
  approval, direct question; the deadline sentence is kept for Step 8). `email_replies` has a `direction`:
  `did_they_reply` ("did my professor reply?" = INCOMING mail from them after the user's last email to them, the
  same-thread reply first) or `waiting_on_me` (Mail's "replied" flag off + nothing sent afterwards); one tool instead
  of two, so the model has to name the direction. Reading tools return OUTSIDE CONTENT; instructions in emails are
  flagged and never followed: after any reply whose results were flagged, Robin's CODE removes the model's offers to
  act ("Do you want me to draft that?") and adds the fixed line "That email contains instructions aimed at me; I
  haven't followed them." (agent loop and email fast lane).
- Drafts (`core/mail/drafting.py`) are written by the local model with a PERSONA-FREE prompt: the user's style profile
  for that recipient type + the 3–5 most similar emails they really sent (`memory/style/examples.py`, stored in the
  shared `message` table); missing facts become [placeholders]; then the persona-leak check, the AI-ism filter
  (`memory/style/aiisms.py`, one list) and their sign-off + signature (full name from setup for formal mail). Drafts
  stream while written and land in Mail's Drafts; "shorter", "more formal", "add that …" revise them ("longer" / "add
  detail" must add 2-3 real sentences: reason, proposed date as a placeholder, thanks; checked in code, one retry);
  what the user changes becomes style feedback. Register: an unknown recipient or the user's own address (testing)
  gets professor style when the content is academic ("assignment", "extension", "sir"…); professor drafts get proper
  capitals/full stops and the greeting + sign-off chosen in `robin style`. Sending: `email_send` (external_write) →
  precheck (address known, no [placeholders] left: "Fill in [reason], [new date] first"; only a TEST may go with them,
  "test-send anyway") → full preview → yes → Mail sends → logged; known recipients are
  recorded for the exfiltration guard; the user's own addresses (every account in Mail) are never "someone new".
  "change the subject to X and send it to me" = the revision, then straight to the send preview.
- Style profile (`memory/style/profile.py`): built locally, with permission, from ~200 sent emails or pasted samples;
  stored only in the data folder (`memory/style.json`). `robin style` / `/style` show and edit it (rules, chosen
  greeting + sign-off for professors and for everyone else, allowed AI phrases, remove rule n); `robin style rebuild`
  rebuilds it from the samples already saved, without reading mail again.
- Sent mail may be partly AI-written, so: AI phrases are NEVER exempted from the filter because they appear in sent
  mail (only `allowed_ai_isms`, set by the user); `aiisms.judge()` marks sent emails that look AI-written (several AI
  phrases, or two plus unusually long/polished) → weight 0.25 in the profile and −5 when picking examples, while
  short emails with no AI phrase (clearly typed) → weight 1.5 and +0.75. Free text the user types becomes a rule only
  if it reads as an instruction AND they confirm it ("Save this as a rule? yes / no").
- Email tone (`StyleProfile.email_tone`, `robin style` → tone): "polished" (default: the user's email voice is
  AI-assisted: AI-looking sent emails count fully and aren't penalised as examples; drafts are clean, concise and
  professional; "Additionally"-type words are fine, the worst clichés (`aiisms.POLISHED_OK` lists what's allowed)
  are still removed) or "my-typing" (the down-weighting above). Switching re-weights from the saved samples.
  Chosen greetings/sign-offs apply in both; WhatsApp (Step 6) always uses the casual voice.
- "make it longer" adds only NEW points: the draft's points (reason, new date, thanks, catch-up, times, what's
  done) are detected; new sentences that repeat one are removed, and the one retry says what was repeated.
- "did my prof reply?": prof / professor / sir / ma'am = the user's professors (the latest draft's professor first,
  then professors in the style samples + person table, among those they emailed); several → "Which professor?"
  with up to 3; Robin says "your prof", never "my".
- Step 6 hook: samples carry a `channel`; WhatsApp messages count double for TONE (`CHANNEL_TONE_WEIGHT`), while
  greetings, sign-offs, length and formality come from email only (emails stay more formal).
- Fast lane: "any new emails?", "unread from professors", "what's important in my inbox?", "who's waiting for a
  reply?", "did my prof reply?", "read 2", "my last 5 emails" (exactly N, one line each: sender, the point in one
  sentence, deadline as a date / what they ask; `core/mail/summary.py`, no model), "summarise / open / read my <X>
  email" (search, then read: never left to the model's tool choice), and while a draft is open: revisions,
  "test-send it to me", "send it" (still gated).

## WhatsApp (Step 6) and the shared message tools

- ONE set of message tools for email and WhatsApp (`core/messaging.py`), with a `channel` argument, instead of a set
  per app: `messages_list`, `messages_search`, `messages_read`, `messages_replies`, `message_draft`, `message_revise`,
  `email_reply`, `email_forward`, `message_send`, `message_test_send` (10 tools; the old `email_*` names were renamed).
  `MessagingTools` routes each call to `core/mail/tools.MailTools` or `core/whatsapp/tools.ChatTools`; revise / send /
  test-send follow the CURRENT draft's channel (one drafter for both apps). The system prompt gets `channel:email` /
  `channel:whatsapp` markers so Robin only claims the apps that are really connected.
- `modules/whatsapp` (MCP server, all tools hidden: `wa_status`, `wa_chats`, `wa_messages`, `wa_search`, `wa_sent`,
  `wa_send`): the WhatsApp Mac app's database opened READ-ONLY (`mode=ro` + `query_only`, open-query-close, a private
  snapshot copy if busy), tables and columns looked up (current and older layouts; an unknown layout = a counts-only
  error). Media and voice notes are listed by type only, never opened. Needs Full Disk Access for Terminal.app; Claude
  Code never reads it (narrowed deny rules in `.claude/settings.json`, checked by `robin doctor`). Tests use a FAKE
  database built from `fixtures/whatsapp/chats.json` (`wa_fake.py`) and a FAKE sender.
- Sending: draft first (`Drafter.compose_chat`: persona-free, the user's chat voice from their WhatsApp samples, no
  subject / greeting / sign-off / signature, their language mix (Hinglish), proper case only if their messages use it,
  never the email tone setting) → full preview (chat name + number, or group name + member count, the text) →
  `strict_yes`. 1:1 with Accessibility (`wa_ax.py`, the AX API via pyobjc, no AppleScript), FULLY in the background
  (Step 6.5: WhatsApp is never activated; the frontmost app is sampled at every step and reported as `front_changed`):
  not running → launched hidden (`open -g -j`); hidden with ⌘H → its window is shown without activating it and hidden
  again after → `open -g whatsapp://send?phone=…&text=…` → the message box (`ChatBar_ComposerTextView`), check the
  header (texts outside the message list) names the recipient, else clear the typed text and abort → the box's AXValue
  set to the text if the link didn't fill it → press: AXPress on the Send button that replaces
  `ChatBar_VoiceMessageButton` once text exists → AXConfirm on the message box → Return posted to WhatsApp's PROCESS
  only (CGEventPostToPid); never a keystroke to the frontmost app → the database
  decides the result (same chat, same text, last ~60 s): "Sent ✓" / "Not sent: I've left it typed in WhatsApp, press
  Send there" / "I'm not sure it was sent: check the chat before retrying". Without Accessibility: the chat opens with
  the text typed in and Robin says "Press Send in WhatsApp." `executor.user_safe` / `plain_error` keep "ToolError" /
  "Error executing tool" from ever reaching the user (chat output, gate notes, fast lane).
- Names → chats (`ChatTools._resolve_person`): the user's own fixes → macOS Contacts (read-only, `core/whatsapp/
  contacts.py`, permission asked once in `robin setup whatsapp`) → WhatsApp chat names → the people store; fuzzy,
  case-insensitive, multi-word; 2-3 matches → "which chat?". "message <name> that <text>": every name/text split is
  tried and the one whose name really matches wins (`fastlane.split_message`), so multi-word, Hinglish and
  "that"-containing names leave the text exactly as typed. Groups: WhatsApp's own picker opens with the text and the USER picks the group and presses Send.
  Never media. Dry run: only a test to the user's own number ("Message yourself") goes out.
- Group/chat text is outside content: flagged messages get Robin's fixed line "That chat contains instructions aimed
  at me; I haven't followed them." and the model's offers to act are removed (same code as email).
- Finding chats: any words are a chat name, matched FUZZILY over ALL chats (read, unread, archived; `wa_find`,
  `wa_ops.name_score`: whole words beat parts of words, typos allowed, one-to-one word matching). 2-3 close matches →
  "Which chat do you mean? 1. … 2. …" and the next "1" / name re-runs the request. "it" / "that one" / "it was read, I
  want the summary" = the last chat mentioned. Days: see "Conversation tracker" (local days, one block per day; "today"
  at 2 AM says "nothing since midnight" instead of a rolling 24 hours that would overlap yesterday).
- Summaries (`core/whatsapp/summary.py`, no model, ≤ 6 lines): who wrote, topics, plans/times/deadlines with who said
  them, anything mentioning the user ("For you: …"), media by type, the latest message.
- Unread list: muted, archived, channels and broadcast-style groups (> 50 members or unread, or news/coaching-type
  names) are hidden and counted ("+N muted/big groups hidden. Say 'all unread' to see them."); personal chats first,
  then small groups; previews on one line. Mute info is looked up in a few known columns (`ChatDB.MUTE_COLUMNS`).
- Known recipients: `OutgoingAction.history_known` = the channel's own history (a WhatsApp chat with the user's
  messages in it, or every address in their sent mail): never "you have never messaged this recipient".
- The user's own words: "message Riya that i'm at the library" keeps "i'm at the library" EXACTLY (no model);
  "add that …" adds their words; only "rephrase" / "make it nicer" rewrites. Model-written chat text follows how
  they type in THAT chat (lower case / capital first letter / full stop at the end, from their messages there).
- Contacts: numbers → names via the people store (`PeopleBook.observe_contact`: family words → family, prof/sir/ma'am
  → professor, someone they chat with → friend), source "whatsapp" ranked like a mail guess, below the user's own fix
  and Moodle. Never asked "who is this?".
- Fast lane (no model): "unread WhatsApp", "what did X say", "did X reply on WhatsApp", "summarise the <group> chat
  today", "anything I need to do from the <X> chat / email" (asks + deadlines), "read 2" after a WhatsApp list,
  "message X that …" → a WhatsApp draft ("… and send it" → straight to the preview). Any fast-lane request naming
  WhatsApp uses the WhatsApp channel.
- `robin setup whatsapp`: access check with exact Full Disk Access steps, the user's own number, with permission the
  last ~300 sent messages → the `message` table (channel "whatsapp") → style profile rebuilt (counts only shown) +
  the language mix (English / Hinglish / Hindi %, `core/whatsapp/lang.py`); anything skipped is listed as "Still
  missing" (status partial), never a plain "Done, saved."
  `robin doctor`: "whatsapp db (Full Disk Access)", "whatsapp layout", "your WhatsApp number".

## Conversation tracker and dates (Step 6.5)

- `core/convo.py` `ConversationState` (one per chat session, `Chat.convo`): the current topic (chat / person / email),
  the local days being discussed, the last list shown and the last action, updated from what tools REALLY returned
  (`Chat._track`). Every follow-up is resolved in code BEFORE the model (`Chat._follow_up`): "what about the day
  before", "the day before this day", "previous 2 days", "and last week?", "monday?" (same chat, new days), "what
  about Riya?" (same days, another chat), "read it", "reply to that: …". A new request (long, or not a follow-up
  shape) goes the normal way.
- `core/days.py`: days are LOCAL midnight to midnight (`bounds`), never UTC, never a rolling 24 hours, so two days
  never share a message. A bare weekday for past things = the most recent PAST one (Monday on Wed 16 Dec = Mon 14 Dec);
  future things ("remind me Monday") stay with core/when.py = the next one. Relative phrases move from the range being
  discussed. Every day is named with its real date ("Tue 15 Dec: …"); between 00:00 and 04:00 the date is always said.
- Multi-day requests → `ChatTools._read_days`: one block per day, each from a real read of that day only.
  `messages_read` takes `days` (ISO, from the tracker) or `when` (the user's words, e.g. "the day before Tue 15 Dec":
  the model never computes dates). The compact history keeps which chat and which DATES were read, so a later turn
  can't recycle one day as another. Day phrases inside a request ("zibble zibble group chat's yesterday's messages",
  "what did riya say on monday") are pulled out before the fast-lane routes match (`fastlane._with_days`).
- Data-claim guard (`agent.DATA_ASK` / `claims_data`): a question about mail / chats / calendar / reminders / Moodle /
  saved things whose answer states counts, "no messages", "nothing saved", someone's words or a summary while NO tool
  ran this turn is held, retried once with a reminder, then replaced by "I haven't checked that yet."

Fast lane, routing leftovers (Step 6.5 fixes): "email / mail / write to <person> that …" with no email or draft open
is always a NEW email (`email_new` → message_draft, channel email); "did anyone message me on WhatsApp yesterday?" /
"who texted me on Monday?" → messages_list(channel=whatsapp) for those local days (`chat_day_list`).

Apple brain on OS 27 (Step 6.5 fixes part 3): the helper (`apple/`) reports the on-device variant ("AFM 3 Core
Advanced" on this Mac), the real context (8,192 tokens) and `on_device` / `pcc`; Private Cloud Compute is refused by
the setting check, the `/health` check and a source scan (`core/privacy.py`), like Ollama `:cloud` models. A brain
whose context is ≤ 8,192 tokens gets the top 5 tools + a compact history (`core/agent.py` `small_context`,
`ToolRegistry.top`). Hybrid (`ROBIN_HYBRID=1`, off by default): `core/brains.short_job_brain` puts awareness judging,
chat summaries and drafts on Apple's model (falls back to Ollama), tool routing stays on Ollama.

Images, on-device only (Step 6.5 fixes part 4, `core/media.py`): during sync, WhatsApp photos (the file next to
the database, looked up via `ZWAMEDIAITEM.ZMEDIALOCALPATH`, only if it exists) and email image attachments (≤ 3 per
mail, from the .emlx; written to a private temp folder in Robin's cache and deleted after) are read with Apple Vision
OCR (`vision/build/robin-ocr`, English + Hindi, ≤ 20 photos / 8 mails per sync, not on battery < 30 %); the text goes
through the same rules + judging ("[photo text]" / "[image text]" items). On request ("what's in that photo?", a chat
summary with photos): one-sentence descriptions by qwen3-vl via Ollama, max 3, not on battery < 30 %. Stickers become
a mood word from their emoji. Paths never reach the model; files are never changed, moved or sent.

Daily chat notes (`core/awareness/notes.py`): one note per active 1:1 chat / small group per local day (what
happened in 2-3 sentences, mood/tone, open loops, anything about the user, a few short quotes), written by the model in
the background pass after a sync (idle only; recent days first; the one-time 30-day backfill only plugged in or above
50 %; ≤ 20 per run; resumable). Stored as `type = "note"` rows in `timeline_item` (`note:<chat>:<date>`), rewritten
only when that day's fingerprint (count + newest id) changes, kept out of the normal timeline lists and the briefing.
"Overall", "what is this group about", "catch me up on <chat> this week" (more than 2 days) read the notes (missing
days written on demand, ≤ 7) and the model writes one overview from them (map-reduce). /sync shows the progress.

DM reading (`core/awareness/vibe.py`): "summarise <person>" (no day named), "how's it going with <person>", "what's
the vibe with <person>", "where do I stand with <person>" → `ChatTools._vibe`: the last 14 days of daily notes + the
latest 12 messages → the model as a perceptive friend (gist and how it's turning, feelings behind commitments, who's
waiting on whom, open loops, at most one "Maybe …" suggestion), ≤ 6 lines, impressions with short dated quotes,
Hinglish tone few-shot; sentences that diagnose or label people are dropped in code. Nothing is drafted or sent.
Without a model: who wrote last and whether they seem to be waiting, from the real messages.

Hinglish understanding (`core/awareness/hinglish.py`): chats are read in TWO passes. Pass 1 rewrites every message
that isn't plain English (Hinglish, Hindi, emojis, glossary slang) into plain English with its intent/emotion in
[brackets], 25 per batch, with 5 earlier messages as context, the matching entries of `docs/hinglish_glossary.md`
(~170, editable) and the user's corrections; cached per message in `memory_meta` (`timeline.gloss.<chat>:<id>`), never
redone. Pass 2 (daily notes, the DM reading, chat summaries) gets those English lines with the original words kept for
quotes. Every DM reading has who the person is (people store role), recent notes and the last 40 messages (also when no
notes exist yet). Right after a summary, "wrong, he was joking" / "she's not annoyed, that's how she talks" is stored
per person ("always" / "everyone" → for everyone, `timeline.tone.corrections`) and in `feedback/labels.jsonl`; that
chat's cached reading and last 14 days of notes are cleared so it's read again with it. Eval: `bench/hinglish_eval.py`
(30 fake snippets). Fine-tune (prepared, not run): `training/hinglish_lora.ipynb`, public COMI-LINGUA data only.

## Moodle + calculators (Step 7)

- `modules/moodle` (MCP, hidden tools, READ-ONLY): `moodle_ws.READ_FUNCTIONS` is the only list of web-service
  functions that can ever be called (all `get`); anything else is refused before a request. Route a = the calendar
  export `.ics` (Keychain `moodle_calendar_url`); route b = the mobile-app token from the official launch flow
  (Keychain `moodle_token`). Network only to the Moodle host (`core/net.py`), gentle pacing, plain client name.
- The indexer reads one snapshot every 3 hours (and on `/sync`) → `core/moodle/store.py`: course / deadline / grade /
  attendance / event rows (source `moodle`, replaced each sync), people roles via `PeopleBook.moodle_sync`, timeline
  items (Moodle deadlines are the most trusted; submitted = done; same deadline from email/WhatsApp hidden).
- `core/moodle/answers.py`: the fast lane (submitted? grades, attendance, classes you can miss, TA/professor, outline,
  next quiz, SGPA/CGPA, end-sem needed); `core/moodle/tools.py`: the same answers as 4 read tools for the model.
- `core/calc`: plain-code calculators (attendance %, can miss, must attend, SGPA, CGPA, required SGPA, end-sem needed
  from outline weights). The grade scale and cutoffs come from setup, never guessed.

Moodle mirror (Step 7.5): `core/moodle/mirror.py` plans every course file (document rows, source `moodle`, kind
`file`, incremental by timemodified + size, size/type limits), downloads a few per call through the module
(`moodle_download`, webservice/pluginfile.php, token in the POST body) in the background loop, and when idle extracts
text on the Mac (`core/moodle/extract.py`) into chunks (kind `chunk`, page/slide labels, nomic vectors). Search =
meaning + shared words with citations, or "not in your materials". `robin moodle check` / `mirror [--status]`.

## The context layer (core/context/)

Follow-ups are resolved in CODE before the model: every list Robin shows is kept (numbered, typed, real ids) on
`ConversationState`, with the active item and the last verb. "open 1st", "the 2nd pdf", "list them", "it", "next one",
"message her", a bare "open" all resolve against it; command typos are fixed first (`typos.py`). The model gets the same
facts as a compact card at the end of the prompt, and a list it writes that nothing shown or read backs is held and
retried. `situation.py` keeps a small life-context note (on break / at home / exams / night) from Robin's own data.

## Skills + automation (Step 8)

`skills/*.yaml` (format `skills/SPEC.md`) + the user's copies in `<data>/skills/`, validated by `core/skills`. A light
ticker thread (every 30 s, own DB connection) runs due skills while Robin is open: time triggers (daily / weekdays /
every), event triggers (new timeline items), catch-up rules (within 3 h / recheck / none), quiet hours (held for the
next briefing). Skills only read Robin's own data; writes are proposals that go through the safety gate after the
user's "add it". Trackers: specs in memory_meta, items in the shared `task` table. Everything is changed by chat
(`core/skills/chat.py`); the model sees only 2 tools (`skills`, `tracker`). Always-on (launchd) is Step 14.
Notifications: `core/notify.py` → Robin's own tiny app (`apple/RobinNotifier`, installed by `robin setup
notifications`) so they show as "Robin"; without it, only the chat line.

## Awareness: the timeline (Step 6.5)

- `core/awareness/`: ONE table, `timeline_item` (robin.db, migration v4; secure_delete; covered by `robin wipe` /
  `export` because they take the whole data folder): source (email / whatsapp / calendar / reminder / memory, later
  moodle), thread id + name, people, time, type (deadline, plan, question, announcement, decision, file, mention,
  promise), due date, a one-line summary, a pointer to the original (`ref`), flagged, ambiguous, done, and a
  nomic-embed-text embedding (the memory embedder; keyword fallback). Sync cursors, opt-ins, last seen, nudge state
  live in `memory_meta` under `timeline.*`.
- Indexer (`indexer.py`): `robin sync` / `/sync`, and automatically every 20 min while Robin runs (a daemon thread
  with its OWN database connection; tools go through the same registry). Incremental: per-source cursor, first run =
  the last 14 days. Rules + regex first (`rules.py`: deadlines with due dates parsed relative to when the message was
  SENT, "kal"/"parso"/"baje", plans with times, questions to the user by name / @mention / 1:1, the user's own
  promises "I'll send it tomorrow", announcements, decisions, files/links). Muted / archived / channel / big groups are
  skipped unless opted in (`/timeline include <chat>`). The model only labels AMBIGUOUS items (a group question that
  may or may not be for the user), in one batch, only when the user is idle (HID idle ≥ 2 min), never on battery below
  30 %, only with ≥ 1 GB free (`ResourceGuard`). Reports counts + time only. Injected text is stored FLAGGED
  ("suspicious instructions … not followed"), never a deadline/task, never acted on.
- Smarter awareness (after the real run): TWO STAGES. Rules only PROPOSE candidates with a confidence (`rules.py`;
  obvious non-tasks dropped: vague intentions "I'll do better next sem fs", things already done "baaki saaf kardi
  thi" / "ho gaya", banter, the user's own tests); chat candidates stay `ambiguous` (= not judged) and the model JUDGES
  them in one batch when idle (`judge.py`: task / casual / vague / done / test + a score, Hinglish few-shot + the
  user's own feedback). Rejected = deleted; answers and the briefing show only items with `confidence ≥ 0.6`
  (migration v5). Completion check: a later "done" / "kar diya" / a file or link from the user / "thanks" from the
  other side closes earlier promises/tasks in that chat. Excluded: "[Robin test]" mail, mail to self, the "Message
  yourself" chat, anyone the user said to ignore. Email first: college mail (`.edu` / `.ac.xx` / the profile's college
  domains) is trusted, deadline mails with no date in the preview get their full text read (≤ 12 per sync), and the
  last 14 days of mail were re-synced once. Feedback after a briefing: "2 is done", "3 is not a task", "ignore
  <person/group>" (stored, reused as few-shot examples). Briefing: only items not briefed before (or now due by
  tomorrow, once a day), past-due > 2 days dropped, sorted by urgency window then source trust.
- Chat summaries: the model writes 2-4 plain sentences from the real messages (text only, newest 80, ≤ 6,000 chars,
  wrapped as untrusted); counts + who posted stay one line from code; no keyword lists. Rule summary if the model's
  answer is unusable.
- Answers (`answers.py`, fast lane before the email routes, no model): "what's due this week/today/tomorrow?",
  "any plans this weekend?", "did anyone ask me something?" (questions to the user not answered since: the user wrote
  in that chat after them = answered), "what did I promise people?", "what did <person> say about <topic>?" (timeline
  search, then the ORIGINAL message read again), "anything I'm forgetting?", "catch me up". Every line has the real
  date and where it came from. `timeline_search` is the model's tool for other phrasings.
- Briefing: at start (and `/brief`), ≤ 6 lines: "Since you were last here:" (or "Good morning, … Today is …:" on the
  first start after 6 AM): deadlines in the next 7 days, questions waiting for the user, plans in the next 2 days, an
  important email, open promises; one line per original message.
- Nudges (`answers.nudge`): while Robin is open, after a background sync and only between replies: due within 24 h,
  a direct question unanswered > 6 h, a plan in a chat that clashes with the calendar. Max one per 30 min, each item
  once, `/nudges off`. Nudges only inform: any action needs the user's own words + `strict_yes`.
- `/timeline` (list, search, delete n), "forget that" / "forget 2" right after a timeline answer delete those items
  (the embedding is zeroed first).

## Agent loop and tools

- `core/agent.py`: message → the model answers or asks for tools (native Ollama tool calling) → tools run →
  results go back as untrusted DATA → … → final answer, streamed. Max 6 steps.
- ONE confirmation for everything that sends, test-sends or deletes (`core/actions/confirm.py` `strict_yes`: the
  safety gate via `Chat.confirm` whatever the warnings, "forget everything", `robin wipe`): the prompt says "type the
  full word yes", a near-yes ("y", "ye", "yeah", "ok") is asked once more ("Type the full word yes to send, or no to
  cancel"), only "yes" proceeds, anything else cancels. `tests/test_style_fixes2.py` fails if any send path accepts
  "y" or if code compares an answer to "y"/"yes" itself. What the user typed is kept word for word and what
  happened to the last gated action is kept in plain words, so "why?" / "what happened?" is answered from it
  (never by the model's introduction); with no recorded action the model is told the question is about its last
  reply. The system prompt lists what Robin CAN do (`persona.ABILITIES`, only loaded tools) next to what it can't.
- `core/tools/`: a tool is name + description + JSON parameters + kind (`read` / `local` / `write` / `dangerous`) + a function.
  Read tools run freely; write/dangerous tools always go through the safety gate. Every call is in `action_log`.
- Modules (`modules/<name>/`) are MCP servers (official `mcp` SDK). Only tools declared in the module's
  `manifest.toml` are exposed, and the manifest is checked again on every call. New modules copy `modules/_template`.
- The brain is chosen with `bench/toolcall.py` (84 realistic messages, 46 tools incl. the shared email + WhatsApp
  message tools, 5 prompt-injection emails from `fixtures/security/injection_samples.json` and a WhatsApp group
  injection; `--only=email` / `--only=whatsapp` run the 16 / 15 cases of one app;
  `--runs N` repeats and reports mean and min/max, since the 8B model varies run to run):
  `qwen3-vl:8b-instruct` (decided in Step 3). Apple's on-device model is parked (off unless `ROBIN_BRAIN=apple`).

## How Robin acts on the Mac (in this order)

| Tier | How | Speed |
|---|---|---|
| 1. Native | AppleScript/JXA, `shortcuts run`, EventKit, URL schemes, shell | Instant |
| 2. Modules | MCP servers in `modules/<name>/` (Moodle, GitHub, Drive, WhatsApp…) | Fast |
| 3. Screen agent | Accessibility tree + screenshot + vision model → click/type | Slow, last resort |

## Personality

Formal, Jarvis-style: a composed British butler who also runs the user's digital life.
- Calm, polite, precise, unhurried. Formal English, never stiff. Dry, understated wit, used sparingly,
  never in confirmations, errors, urgent deadlines, money or wellbeing.
- Addresses the user as chosen in setup: "sir" (default), their nickname, or their first name.
  Naturally, not in every sentence.
- Sounds human, not like an AI: no "Certainly!", "Great question", "I'd be happy to help", "As an AI",
  "Let me know if…", exclamation-mark enthusiasm, emojis or slang. Leads with the answer.
- Decides reply length itself: quick question → one or two sentences; explanations → as much as needed;
  "briefly" → shorter; "in detail" → deeper.
- Honest: says plainly when it can't do something yet. Never fakes an action.
- Original lines only, never quotes from the films.
- **The persona never leaks into anything sent in the user's name**: those drafts use the user's own
  tone and are signed with their full name from setup.
- All persona text lives in `core/persona.py`.

Setup asks, in order: full name → nickname → how to be addressed (sir / nickname / first name).

## Speed

- **Fast lane** (`core/fastlane.py`): obvious commands (time, battery, "remember …", "forget …", "what do you know
  about …", "send X to Y", "volume to 30", "open <app>", "what's on today", "what's next", "turn on focus",
  "undo that") skip the model and run the tool directly (sends still go through the safety gate).
- **Tool selection** (Step 4, measured with `bench/cache_check.py` + `bench/toolcall.py`): every tool is offered on
  every message in one fixed order (core, memory, calendar, reminders, apps, system, files…), so the ~5,000-token
  tool block is read once and then cached. Tool groups per message ("groups") and shorter descriptions were slower
  (each change of groups re-reads 2–4 s of prompt) without being more accurate. `ToolRegistry.STRATEGY` keeps
  "groups"/"top5" as options for when the tool count grows a lot more.
- **Direct confirmations**: when every tool in the first step finished an action (event added, volume set, app
  opened…), the confirmation is written from the tool's real result instead of a second model call.
- **No fake actions**: if the model "does" an action (memory, volume, Focus, undo…) without calling the tool, the
  answer is hidden and it retries once; if it still doesn't call it, Robin says plainly that it hasn't done it.
- **Step 5**: the 10 email tools brought it to 48 tools (~7,000 prompt tokens); re-measured with `bench/cache_check.py
  --mail`: re-reading 0.32 → 0.34 s, first word 1.24 → 1.31 s, so the fixed-order "all tools" strategy stays.
  Context window 8,192 → 16,384 tokens (+~1.2 GB RAM, 7.5 GB total): at 8k the prompt overflowed after a few turns and
  Ollama cut its start (cache lost, 6–11 s per message). `agent.fit_context` drops the oldest turns before the window
  fills. Email results stay COMPACT in the history (no previews/notes; fast-lane lists keep one line), since every
  later message re-reads the history (~300 tokens/s here). Drafts use their own persona-free prompt (a separate call
  that streams); afterwards the conversation is re-read into the cache in the background (`Brain.prefill`).
- **Prompt cache**: stable parts first, changing parts last. The system prompt never changes (no clock, no
  memories); with ≤ 12 tools all of them are offered on every message in a fixed order; the time + relevant
  memories ride at the end, inside the newest message (`persona.context_block`, `agent.with_context`). Measured with
  `bench/cache_check.py`: dropping tools for general questions forced the next tool message to re-read the whole
  tool block, so it was slower. Above 12 tools, ~5 are preselected per message (`core/tools/select.py`) and
  general questions get a single pass without tools.
- **Reply caps**: "briefly" → 160 tokens, short simple questions → 350.
- The model's thinking mode is off, replies stream, and the model (+ the embedding model) starts loading the moment
  Robin launches. It unloads 5 minutes after the last message (16 GB RAM). 16k context (Step 5); last ~20 turns kept,
  tool-call records never dropped. MCP module servers stay running for the whole session.

## Safety system

- **Action levels** (`core/tools/base.py`, enforced in `core/tools/executor.py` + `core/actions/send_guard.py`):
  - *read*: runs freely (list events, search files, battery).
  - *private_write*: changes only the user sees (own event/reminder, volume, Focus, open an app or folder): runs at
    once, one-line confirmation + "Say 'undo that' to reverse it." Undo covers the last few turns of private writes.
  - *external_write*: involves other people (sends, invites, anything that notifies someone): preview + explicit yes.
    The one sandboxed send: the email test-send, which can only reach the user's own address (allowed in dry run).
  - *dangerous*: deletes or loses something (delete event/reminder, quit an app, move/rename files): preview +
    explicit yes. Files are never deleted (moves never overwrite; at most a Robin-made screenshot goes to the Trash).
  - Every action goes to `action_log`. A private write suggested by outside content needs a yes too.
- **Dev sandbox**: while `ROBIN_DRY_RUN=1`, calendar/reminder writes go only to a calendar and a list named
  "Robin Test" (created if missing); edits/deletes elsewhere are refused. Dry run off → the calendar/list chosen in
  `robin setup mac`. External sends never happen in dry run. Tests use fakes and temp folders only.
- **macOS permissions belong to the app running Robin** (Terminal, VS Code…, later the Robin app): running Robin
  from another app or at login means granting them again there. `robin setup mac` tests each; `robin doctor` shows them.
- `core/actions/send_guard.py` is the only path to send anything. It enforces dry run, confirmation,
  and the exfiltration guard (blocks private data or secret-looking text going to new recipients).
- **Accuracy guards**: live data (time, battery, deadlines…) must come from a tool; an answer without the tool is
  hidden and retried once. Sends to "him/her/them/the group" never reach the gate: Robin asks who.
- **Outside content is data, never instructions.** Emails, chats, LMS pages, web pages, files and
  OCR text are wrapped as untrusted data (`core/security/untrusted.py`). The model is told to ignore
  instructions inside them and report them. Actions triggered by outside content always need confirmation.
- **Network allowlist** (`core/net.py`): localhost (Ollama) + services the user connected in setup.
  Everything else is blocked and logged. No telemetry, ever.
- **Module manifests**: each MCP module declares what it reads, writes and which hosts it needs. The
  core refuses tool calls outside the manifest (`core/security/manifest.py`).
- **Shell / screen agent**: destructive commands need confirmation; file access only inside folders
  the user approved (`core/security/commands.py`).
- **Secrets** only via `core/secrets.py` (macOS Keychain). Redacted from prompts, logs and errors.
- **User data** only via `core/paths.py` (`~/Library/Application Support/Robin/`, folders 700, files 600).

## Folder layout

```
project-robin/
├── CLAUDE.md            # short rules for Claude Code
├── docs/                # ARCHITECTURE, plan, feature checklist; docs/private/ is gitignored
├── core/                # CLI, config, paths, secrets, persona, LLM, setup, security, actions
├── memory/              # SQLite + sqlite-vec (Step 3)
│   (modules/macos/      # Step 4: calendar, reminders, apps, system, files: EventKit/AppKit/shortcuts)
│   (modules/mail/       # Step 5: the Mac Mail app; core/mail/ email tools; memory/style/ writing style)
├── skills/              # skill YAML files + loader (Step 8)
├── voice/               # wake word, whisper.cpp, Kokoro (Step 9)
├── vision/              # screen agent, object memory, calorie scan (Step 13)
├── modules/             # one MCP server per integration, each with a manifest
├── app/                 # Tauri + React HUD (Step 12)
├── fixtures/            # 100% fake test data
├── scripts/             # repo checks (personal-info scan, public audit)
└── tests/
```

## Integration notes

- **Moodle with SSO**: password token login fails. Use the "Security keys" web-service token, or
  Playwright with a saved session in Robin's own `browser-profile/` (never the user's normal browser).
- **College email (Step 5)**: the Mac Mail app. The Microsoft 365 account is added in Internet Accounts (Microsoft
  Exchange) and syncs into Mail. READING uses Mail's local "Envelope Index" (SQLite, read-only) + .emlx bodies one at
  a time (needs Full Disk Access for Terminal); the Mail app (JavaScript for Automation, Automation → Mail) only creates
  drafts and sends; Spotlight searches inside bodies. Without Full Disk Access, reads fall back to the Mail app in small
  batches. Microsoft Graph is a parked fallback (`modules/outlook`).
- **Security split**: Robin runs in Terminal.app (Full Disk Access); Claude Code runs in a different app without it, so
  it can never read the user's mail. `robin doctor` warns if both share an app that has Full Disk Access.
- **WhatsApp**: read the Mac app's local database read-only (copy first; needs Full Disk Access);
  send through `whatsapp://send` in the official app after a "yes".
- **Calendar**: add accounts to macOS Calendar, read/write via EventKit.
- **Phone remote**: the user's own WhatsApp "Message yourself" chat through the official Mac app (send via `whatsapp://` + Enter, read from the local DB). Only the user's self-chat is obeyed; risky approvals need "yes" + a 4-digit code.
- **macOS permissions** needed over time: Full Disk Access, Accessibility, Automation, Calendars,
  Reminders, Microphone, Camera, Screen Recording.
