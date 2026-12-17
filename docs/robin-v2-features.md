# Robin v2 — Jarvis 2.0 feature additions
Status: planned for Robin v2, after Steps 7-14 are finished. Goal: a free, local, private replacement for OpenAI Skydive: a persistent, real-time computer companion that can see, understand, teach, collaborate and operate alongside me.

1. Live screen awareness: active app/window/tab, what I'm working on, screen changes, pop-ups/errors, context across apps, task progress, screen Q&A without manual screenshots.
2. Advanced visual computer interaction: find buttons/menus/fields, apps without APIs, adapt to layout changes, verify clicks worked, blocked elements, nested menus, multi-window, cursor awareness, visual verification.
3. Live Jarvis overlay: floating always-available overlay, cursor/element highlighting, circles/arrows, annotations, on-screen instructions, task progress, error pointers, "where to click", interactive tutorials, action previews, transparent/customisable, hints per app.
4. Real-time human-AI collaboration: my actions always take priority, interrupt anytime, change instructions mid-run, ask questions while it works, switch manual/autonomous, pause/resume, hand over control, resume from last step, explain actions live, show done/active/pending, accept corrections, ask when unsure.
5. Advanced action management: preview planned actions, confirm consequential ones, undo/rollback, checkpoints, resume after crashes, verify every important step, detect duplicate/incomplete actions, recover from unexpected states, execution timeline + detailed history.
6. Intelligent task execution: natural language → actions, break into visual steps, choose API vs screen method automatically, adapt when buttons move, recover when elements are missing, re-plan on failure, correct ordering, monitor long runs, detect when a human is needed, verify the outcome, completion report with evidence.
7. Real-time teaching and guidance: watch my workflow, explain unfamiliar UIs, live demos, highlight where to click, shortcuts in context, catch coding mistakes, explain terminal output live, teach spreadsheets and Figma interactively, let me act while it guides, adapt difficulty, demo vs guided practice.
8. Workflow recording and replay: record my workflows → reusable automations, replay, edit, conditional steps, detect and auto-fix breakage when UIs change, app-specific workflows, shareable templates, compare methods.
9. Live audio-visual context: voice + screen together, "click that", "move this", "open the previous one", link speech to visible elements, voice explanations of on-screen activity, act while I talk, spoken corrections.
10. Persistent session intelligence: remember where I left off, restore context after restart, reconstruct interrupted workflows, unfinished tasks, per-app context, last state of projects, notice when I return to a task, continuity across sessions.
11. Computer observability: crashes, frozen/slow apps, repeated errors, unexpected login screens, expired sessions, network drops, automation failures and why, recovery suggestions, diagnostic reports, recurring problems.
12. Agent coordination: multiple agents on different apps, shared real-time state, central coordinator, no conflicts over the same app, handoffs, shared checkpoints, unified timeline, my approval for consequential handoffs, central supervision.
13. Interaction modes: live observation, guided assistance, demonstration, autonomous, collaborative, step-by-step, read-only screen analysis, debugging, workflow recording, workflow replay, teaching, emergency stop.

Core capability: observe in real time; understand my current activity; connect spoken instructions to visible elements; act inside apps; collaborate while working; adapt when apps change; verify actions succeeded; recover and continue; teach unfamiliar operations; turn repeated workflows into automations.

Design notes (direction, not final):
- Method order: Shortcuts/App Intents → Accessibility tree → screenshot + qwen3-vl.
- Screen awareness is event-driven (AX notifications on app/window/focus changes), not continuous screenshots, to fit a 16 GB Mac.
- Overlay = small native Swift app (transparent, click-through window).
- Safety: strict_yes for consequential actions, emergency-stop hotkey, never banking/password apps, everything local.
