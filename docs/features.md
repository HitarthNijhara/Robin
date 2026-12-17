# features.md — Robin feature checklist

> Every feature from the master list (766 features, 33 sections), with the plan step that delivers it.
> Plan steps are in `ROADMAP.md`. Architecture is in `ARCHITECTURE.md`.

## How to use this file

- `- [ ]` not done · `- [x]` done (works and has been tested) · `- [~]` partly done (add a short note why)
- The tag after each feature is when it gets built: `S1`–`S14` = step in `ROADMAP.md`, `T2` = after the break, `PARKED` = not planned (reason given).
- **Claude Code:** when a step's "Done when" passes, tick every feature tagged with that step that now really works, mark partial ones `[~]`, and update the progress table. Only tick what was actually tested. If a feature gets built earlier or later than its tag, change the tag.
- A parked feature can be un-parked if a real data source turns up. Change its tag to `T2` and remove the reason.

## Progress

| Tag | What it is | Features | Done |
|---|---|---|---|
| `S1` | Skeleton + typed chat | 5 | 5 |
| `S2` | Brain, tools + safety | 22 | 15 (+7 partial) |
| `S3` | Memory | 29 | 14 (+9 partial) |
| `S4` | Mac hands | 24 | 12 (+12 partial) |
| `S5` | Email (Mail app) + writing style | 9 | 2 (+7 partial) |
| `S6` | WhatsApp | 1 | 0 (+1 partial) |
| `S7` | Moodle + calculators | 42 | 15 (+8 partial) |
| `S8` | Skills + automation | 88 | 0 (+3 partial, Step 6.5) |
| `S9` | Voice | 20 | 0 |
| `S10` | Phone remote (WhatsApp self-chat) | 3 | 0 |
| `S11` | Study + GitHub + Drive | 115 | 0 |
| `S12` | HUD + gestures + modes | 59 | 0 |
| `S13` | Vision + screen agent | 17 | 0 |
| `S14` | Skill factory + always-on | 8 | 0 |
| `T2` | After the break (Tier 2) | 283 | 0 (+2 partial, Step 6.5) |
| `PARKED` | Parked | 41 | 0 |
| **Total** | | **766** | **63** (+48 partial) |

## 1. College Platform Integrations

- [x] Moodle integration · `S7` (Step 7: read-only: calendar export + the official mobile web service (read functions only); built on a fake Moodle, real run pending)
- [~] Gmail integration · `S5` (same Mail-app module covers Gmail if the account is in Mail; tested on the fake mailbox, real check pending)
- [~] Outlook integration · `S5` (college Microsoft 365 through the Mac Mail app, modules/mail; tested on the fake mailbox, real check pending: `robin setup mail` + PART G live check)
- [~] Google Calendar integration · `S4` (through macOS Calendar: add the Google account in Calendar and Robin reads/writes it; not tested with a Google account yet)
- [ ] Google Drive integration · `S11`
- [ ] Google Docs integration · `S11`
- [ ] Google Sheets integration · `S11`
- [ ] Google Meet integration · `T2`
- [ ] Zoom integration · `T2`
- [~] WhatsApp integration · `S6` (WhatsApp Mac app: read-only database for unread / what X said / search / did X reply / group summaries / "anything I need to do"; drafts in the user's chat voice; send after the full preview + "yes" (groups via WhatsApp's own picker); dry run = only a test to "Message yourself"; built + tested on a fake database, the real run is the user's)
- [ ] Telegram integration · `PARKED` (replaced by WhatsApp self-chat remote)
- [ ] College website integration · `T2`
- [ ] Student portal integration · `T2`
- [ ] College ERP integration · `T2`
- [~] College announcement integration · `S7` (Step 7: Moodle announcements + site calendar events (no separate college site))
- [ ] College timetable integration · `S7`
- [ ] Campus event platform integration · `T2`
- [~] University notification integration · `S5` (college emails flagged as announcement / deadline / approval; turning them into tracker rows is Step 8)
- [ ] Microsoft Teams integration · `T2`
- [ ] Notion integration · `T2`
- [ ] Slack integration · `T2`

## 2. Academic Management

- [~] Course dashboard · `S7` (Step 7: courses, outlines (weights, attendance rule) and staff in the course table; no visual dashboard yet)
- [~] Course-wise knowledge base · `S11` (Step 7.5: Moodle files + pages + forum posts searchable with citations)
- [x] Assignment tracker · `S7` (Step 7: assignments + your submission status from Moodle, in the timeline)
- [x] Assignment deadline tracker · `S7` (Step 7: Moodle deadlines are the timeline's most trusted items; email/WhatsApp copies hidden)
- [ ] Assignment requirement analyser · `S8`
- [ ] Assignment breakdown · `S8`
- [ ] Submission checklist · `S7`
- [x] Submission confirmation tracker · `S7` (Step 7: "is X submitted?" from Moodle's submission status)
- [ ] Assignment version history · `S7`
- [~] Lab work tracker · `S7` (Step 7: labs are Moodle assignments)
- [ ] Practical work tracker · `S7`
- [x] Quiz tracker · `S7` (Step 7: quizzes + attempted or not)
- [~] Midterm tracker · `S7` (Step 7: mid-sem marks from Moodle grades)
- [~] End-term tracker · `S7` (Step 7: what you need in the end-sem, from the outline's weights)
- [ ] Project tracker · `S7`
- [~] Course material organiser · `S11` (Step 7.5: Moodle mirror: every course file in moodle/files/<course>/<section>/)
- [ ] Lecture notes organiser · `S11`
- [~] PDF summariser · `S11` (Step 7.5: "summarise lecture 3 of X" from the file's own text, with page labels)
- [ ] PPT summariser · `S11`
- [ ] Textbook summariser · `S11`
- [ ] Research paper summariser · `S11`
- [ ] Lecture recording summariser · `S11`
- [ ] Lecture transcription · `S11`
- [~] Syllabus tracker · `S7` (Step 7: the course outline PDF is read (grading, attendance rule); no topic tracking yet)
- [ ] Topic completion tracker · `S7`
- [ ] Academic progress tracker · `S7`
- [ ] Course-wise performance analytics · `S7`
- [x] Grade tracker · `S7` (Step 7: "my grades in X" from Moodle)
- [x] GPA calculator · `S7` (Step 7: SGPA/CGPA calculators)
- [x] SGPA calculator · `S7` (Step 7: core/calc on your college's own scale (asked in setup, never guessed))
- [x] CGPA calculator · `S7` (Step 7: core/calc with your CGPA so far + this semester)
- [ ] Grade prediction · `S7`
- [~] Grade scenario simulator · `S7` (Step 7: end-sem needed for a target %, letter or CGPA)
- [ ] Academic risk prediction · `S7`
- [ ] Course workload analysis · `S7`
- [ ] Study hours tracker · `S14`
- [ ] Revision tracker · `S11`
- [~] Academic calendar · `S4` (reads/writes your macOS calendars; no import from college systems yet (S7))
- [~] Exam calendar · `S4` (exam events you add or Robin adds; no import from college systems yet (S7))
- [~] Class schedule · `S4` (classes in your calendar are read; no timetable import yet (S7))
- [ ] Classroom locator · `PARKED` (no data source (college doesn't publish it))
- [x] Timetable conflict detection · `S4`
- [ ] Missed class tracker · `S7`
- [ ] Class preparation assistant · `S11`
- [ ] Post-class summary generator · `S11`
- [ ] Course feedback organiser · `S7`

## 3. Ai Study Assistant

- [ ] Syllabus-aware AI tutor · `S11`
- [ ] Personalised doubt solver · `S11`
- [ ] Step-by-step explanations · `S11`
- [ ] Concept simplifier · `S11`
- [ ] Subject-specific AI agents · `S11`
- [ ] Socratic learning mode · `S11`
- [ ] Practice question generator · `S11`
- [ ] MCQ generator · `S11`
- [ ] MSQ generator · `S11`
- [ ] Numerical question generator · `S11`
- [ ] Coding question generator · `S11`
- [ ] Flashcard generator · `S11`
- [ ] Mock test generator · `S11`
- [ ] Timed examination simulator · `S11`
- [ ] Adaptive difficulty · `S11`
- [ ] Topic-wise quizzes · `S11`
- [ ] Mistake analyser · `S11`
- [ ] Weak topic detection · `S11`
- [ ] Learning gap analyser · `S11`
- [ ] Revision recommendations · `S11`
- [ ] Spaced repetition · `S11`
- [ ] Formula sheet generator · `S11`
- [ ] Cheat sheet generator · `S11`
- [ ] Last-minute revision mode · `S11`
- [ ] Exam readiness score · `S11`
- [ ] Previous paper analysis · `S11`
- [ ] Question bank · `S11`
- [ ] Answer evaluation · `S11`
- [ ] Step marking · `S11`
- [ ] Rubric-based evaluation · `S11`
- [ ] Study plan generator · `S11`
- [ ] Personalised learning path · `S11`
- [ ] Study group preparation · `S11`
- [ ] Collaborative learning assistant · `S11`

## 4. Professor And Ta Intelligence

- [ ] Professor directory · `S8`
- [ ] TA directory · `S8`
- [ ] Course instructor information · `S8`
- [ ] Office hours tracker · `S8`
- [ ] Consultation booking reminders · `S8`
- [~] Email drafting · `S5` (in the user's voice: style profile + similar sent emails + AI-ism filter + signature; AI phrases never auto-kept from sent mail, AI-looking sent emails down-weighted, typed ones preferred, chosen greeting/sign-off; real model checked with a fake profile (bench/style_demo.py); saving into real Mail Drafts pending the live check)
- [ ] Doubt tracking · `S8`
- [ ] Feedback organiser · `S8`
- [ ] Assignment feedback analyser · `S8`
- [ ] Grading pattern analysis · `S8`
- [x] Course announcement monitoring · `S7` (Step 7: Moodle announcements in the timeline (flagged if they carry instructions))
- [~] Professor communication history · `S5` (professors/TAs in the person table with course topics; "emails from Prof X" search; roles guessed silently with a confidence, fixed in /people, Moodle roles win from Step 7)
- [ ] Meeting preparation · `S8`
- [ ] Academic query tracker · `S8`

## 5. Attendance Intelligence

- [x] Attendance tracking · `S7` (Step 7: from Moodle's attendance plugin when it's open to students; otherwise you give the numbers)
- [x] Course-wise attendance · `S7` (Step 7: "my attendance" per course)
- [x] Attendance percentage calculator · `S7` (Step 7: core/calc)
- [~] Attendance shortage alerts · `S7` (Step 7: shown when you're below the target; no scheduled alert yet (Step 8))
- [x] Attendance requirement calculator · `S7` (Step 7: classes in a row you must attend to get back to the target)
- [x] Safe absence calculator · `S7` (Step 7: "how many classes can I miss in X" (uses the outline's lecture count when known))
- [ ] Attendance trend analysis · `S7`
- [ ] Attendance prediction · `S7`
- [ ] Attendance calendar · `S7`
- [ ] Missed lecture tracking · `S7`
- [ ] Attendance-related reminders · `S7`
- [ ] Attendance report generation · `S7`

## 6. Campus Life Management

- [ ] Campus command centre · `S12`
- [ ] Campus map · `PARKED` (no data source (college doesn't publish it))
- [ ] Indoor navigation · `PARKED` (no data source (college doesn't publish it))
- [ ] Building locator · `PARKED` (no data source (college doesn't publish it))
- [ ] Classroom locator · `PARKED` (no data source (college doesn't publish it))
- [ ] Lecture hall locator · `PARKED` (no data source (college doesn't publish it))
- [ ] Study space finder · `PARKED` (no data source (college doesn't publish it))
- [ ] Quiet space finder · `PARKED` (no data source (college doesn't publish it))
- [ ] Meeting room finder · `PARKED` (no data source (college doesn't publish it))
- [ ] Room availability tracker · `PARKED` (no data source (college doesn't publish it))
- [ ] Library availability · `PARKED` (no data source (college doesn't publish it))
- [ ] Lab availability · `PARKED` (no data source (college doesn't publish it))
- [ ] Equipment availability · `PARKED` (no data source (college doesn't publish it))
- [ ] Equipment booking · `PARKED` (no data source (college doesn't publish it))
- [ ] Sports facility availability · `PARKED` (no data source (college doesn't publish it))
- [ ] Gym information · `T2`
- [ ] Campus opening hours · `T2`
- [ ] Campus facility directory · `T2`
- [ ] Campus service directory · `T2`
- [ ] Campus transport information · `PARKED` (no data source (college doesn't publish it))
- [ ] Shuttle tracking · `PARKED` (no data source (college doesn't publish it))
- [ ] Parking availability · `PARKED` (no data source (college doesn't publish it))
- [ ] Campus announcements · `S8`
- [ ] Campus issue reporting · `T2`
- [ ] Campus maintenance tracking · `PARKED` (no data source (college doesn't publish it))
- [ ] Infrastructure feedback · `T2`
- [ ] Emergency information · `T2`
- [ ] Campus safety alerts · `T2`

## 7. Hostel And Residential Life

- [ ] Hostel information · `T2`
- [ ] Room management · `T2`
- [ ] Roommate coordination · `T2`
- [ ] Hostel maintenance requests · `T2`
- [ ] Laundry tracking · `T2`
- [ ] Laundry reminders · `T2`
- [ ] Laundry availability · `PARKED` (no data source (college doesn't publish it))
- [ ] Cleaning schedule · `T2`
- [ ] Hostel announcements · `T2`
- [ ] Hostel event tracker · `T2`
- [ ] Hostel complaint tracking · `T2`
- [ ] Shared expense management · `T2`
- [ ] Room inventory · `T2`
- [ ] Personal belongings tracker · `T2`
- [ ] Parcel and delivery tracker · `T2`
- [ ] Hostel visitor information · `T2`

## 8. Food And Dining

- [ ] Mess menu tracker · `T2`
- [ ] Cafeteria menu tracker · `T2`
- [ ] Daily food updates · `T2`
- [ ] Meal reminders · `T2`
- [ ] Food preference tracking · `T2`
- [ ] Food rating system · `T2`
- [ ] Mess feedback · `T2`
- [ ] Food complaint tracking · `T2`
- [ ] Cafeteria crowd estimation · `PARKED` (no data source (college doesn't publish it))
- [ ] Queue tracking · `PARKED` (no data source (college doesn't publish it))
- [ ] Food budget tracking · `T2`
- [ ] Meal history · `T2`
- [ ] Food recommendations · `T2`
- [ ] Dining schedule · `T2`

## 9. Campus Events And Communities

- [ ] Campus event discovery · `T2`
- [ ] Event calendar · `T2`
- [ ] Event registration · `T2`
- [ ] Registration deadline alerts · `T2`
- [ ] Event reminders · `T2`
- [ ] Event recommendations · `T2`
- [ ] Club directory · `T2`
- [ ] Society directory · `T2`
- [ ] Club activity tracker · `T2`
- [ ] Club recruitment tracker · `T2`
- [ ] Club application tracker · `T2`
- [ ] Club membership tracker · `T2`
- [ ] Event participation history · `T2`
- [ ] Event feedback · `T2`
- [ ] Event organiser assistant · `T2`
- [ ] Volunteer management · `T2`
- [ ] Event task allocation · `T2`
- [ ] Event scheduling · `T2`
- [ ] Event attendance tracking · `T2`
- [ ] Event documentation · `T2`
- [ ] Event report generation · `T2`
- [ ] Club collaboration tracker · `T2`
- [ ] Inter-college event discovery · `T2`

## 10. Student Administration

- [ ] Leave application assistant · `S8`
- [ ] Outpass application assistant · `S8`
- [ ] Permission request assistant · `S8`
- [ ] Certificate request tracker · `S8`
- [ ] Transcript request tracker · `S8`
- [ ] Bonafide certificate tracker · `S8`
- [ ] Financial aid application tracker · `S8`
- [ ] Scholarship documentation tracker · `S8`
- [x] Fee payment reminders · `S8` (Step 8: fee deadlines from mail/Moodle → deadline alerts / proposals)
- [ ] Fee receipt organiser · `S8`
- [ ] Reimbursement tracker · `S8`
- [x] Administrative deadline tracker · `S8` (Step 8: any tracker by chat + deadline alerts)
- [ ] Document submission tracker · `S8`
- [ ] Student portal assistance · `T2`
- [~] Administrative email drafting · `S5` (same drafter, admin style from the profile; real Mail pending)
- [x] Application status tracking · `S8` (Step 8: trackers with a status field ("mark Google applied"))
- [ ] College policy search · `S11`
- [ ] College handbook search · `S11`
- [ ] Administrative FAQ assistant · `S8`

## 11. Student Collaboration

- [ ] Group project manager · `T2`
- [ ] Team creation · `T2`
- [ ] Team finder · `PARKED` (needs other users of Robin (separate product))
- [ ] Co-founder finder · `PARKED` (needs other users of Robin (separate product))
- [ ] Study partner finder · `PARKED` (needs other users of Robin (separate product))
- [ ] Skill-based student discovery · `PARKED` (needs other users of Robin (separate product))
- [ ] Student directory · `PARKED` (needs other users of Robin (separate product))
- [ ] Peer learning network · `PARKED` (needs other users of Robin (separate product))
- [ ] Shared project workspace · `T2`
- [ ] Task allocation · `T2`
- [ ] Contribution tracking · `T2`
- [ ] Project milestones · `T2`
- [~] Group deadlines · `T2` (Step 6.5: deadlines from group chats land in the timeline with real due dates; "what's due this week?")
- [~] Meeting scheduler · `S4` (creates events + finds free slots; no invites to other people yet)
- [ ] Meeting minutes generator · `S11`
- [~] Action item tracker · `T2` (Step 6.5: questions to you and "I'll send it tomorrow" promises tracked in the timeline; fixes: rules propose + the model judges, a later "done"/file/"thanks" closes it, "2 is done" / "not a task" / "ignore <name>" feedback)
- [ ] Group progress dashboard · `T2`
- [ ] Team performance analytics · `T2`
- [ ] Shared notes · `T2`
- [ ] Resource sharing · `T2`
- [ ] Peer tutoring · `PARKED` (needs other users of Robin (separate product))
- [ ] Course discussion assistant · `T2`
- [ ] Study group organiser · `T2`
- [ ] Project conflict alerts · `T2`
- [ ] Team communication assistant · `T2`

## 12. Career And Opportunity Intelligence

- [ ] Internship discovery · `T2`
- [ ] Internship tracker · `T2`
- [ ] Research assistant opportunities · `T2`
- [ ] Research internship tracker · `T2`
- [ ] Hackathon discovery · `T2`
- [ ] Hackathon deadline tracker · `T2`
- [ ] Competition discovery · `T2`
- [ ] Scholarship discovery · `T2`
- [ ] Fellowship discovery · `T2`
- [ ] Conference discovery · `T2`
- [ ] Workshop discovery · `T2`
- [ ] Startup opportunity discovery · `T2`
- [ ] Campus recruitment tracker · `T2`
- [ ] Job opportunity discovery · `T2`
- [ ] Application deadline alerts · `T2`
- [ ] Application tracker · `T2`
- [ ] Resume builder · `T2`
- [ ] Resume analyser · `T2`
- [ ] CV generator · `T2`
- [ ] Portfolio builder · `T2`
- [ ] LinkedIn profile assistant · `T2`
- [ ] GitHub profile analyser · `S11`
- [ ] Project-to-CV converter · `S11`
- [ ] Achievement tracker · `T2`
- [ ] Skill gap analyser · `T2`
- [ ] Interview preparation · `T2`
- [ ] Technical interview practice · `T2`
- [ ] Behavioural interview practice · `T2`
- [ ] Networking assistant · `T2`
- [ ] Alumni directory · `T2`
- [ ] Alumni connection assistant · `T2`
- [ ] Personal proof-of-work archive · `T2`
- [ ] Opportunity recommendation engine · `T2`

## 13. Project And Developer Intelligence

- [ ] GitHub integration · `S11`
- [ ] Repository monitoring · `S11`
- [ ] Commit tracking · `S11`
- [ ] Pull request summaries · `S11`
- [ ] Issue tracking · `S11`
- [ ] Code review assistant · `S11`
- [ ] Bug tracking · `S11`
- [ ] Bug explanation · `S11`
- [ ] Documentation generator · `S11`
- [ ] Code explanation · `S11`
- [ ] Code optimisation suggestions · `S11`
- [ ] Code debugging · `S11`
- [ ] Test generation · `S11`
- [ ] API documentation · `S11`
- [ ] API testing assistant · `S11`
- [ ] Database monitoring · `T2`
- [ ] Project architecture assistant · `S11`
- [ ] Project progress tracking · `S11`
- [ ] Project-specific memory · `S11`
- [ ] GitHub-to-LinkedIn automation · `S11`
- [ ] GitHub-to-CV automation · `S11`
- [ ] VS Code integration · `S11`
- [ ] Terminal integration · `S11`
- [ ] Local project monitoring · `S11`
- [ ] Development environment manager · `S11`
- [ ] Dependency monitoring · `S11`
- [ ] Version tracking · `S11`
- [ ] Deployment monitoring · `T2`
- [ ] Build error analysis · `S11`
- [ ] Figma integration · `T2`
- [ ] Overleaf integration · `T2`
- [ ] Research project manager · `S11`
- [ ] Project idea repository · `S11`
- [ ] Project portfolio manager · `S11`

## 14. Personal Project Intelligence

- [ ] Personal project memory (projects configured in setup) · `S11`
- [ ] Personal project development tracker · `S11`
- [ ] Personal project CV tracker · `S11`
- [ ] Second personal project memory · `S11`
- [ ] Additional personal project tracker · `S11`
- [ ] Community / social project tracker · `S11`
- [ ] Past club / event project archive · `S11`
- [ ] Project documentation · `S11`
- [ ] Project decision history · `S11`
- [ ] Project milestone tracker · `S11`
- [ ] Project task management · `S11`
- [ ] Project brainstorming · `S11`
- [ ] Project research assistant · `S11`
- [ ] Project architecture records · `S11`
- [ ] Project resource library · `S11`
- [ ] Project retrospective generator · `S11`
- [ ] Project showcase generator · `S11`
- [ ] Cross-project search · `S11`

## 15. Economics And Finance Intelligence

- [ ] Economics news tracker · `T2`
- [ ] Financial market updates · `T2`
- [ ] Stock market watchlist · `T2`
- [ ] Company tracking · `T2`
- [ ] Market news summariser · `T2`
- [ ] Economic indicator tracker · `T2`
- [ ] Inflation tracker · `T2`
- [ ] Interest rate tracker · `T2`
- [ ] GDP data tracker · `T2`
- [ ] Currency tracker · `T2`
- [ ] Business intelligence · `T2`
- [ ] Startup tracking · `T2`
- [ ] Industry analysis · `T2`
- [ ] Company comparison · `T2`
- [ ] Financial statement analysis · `T2`
- [ ] Investment research assistant · `T2`
- [ ] Personal finance tracker · `T2`
- [ ] Expense categorisation · `T2`
- [ ] Monthly budget tracking · `T2`
- [ ] Subscription tracking · `T2`
- [ ] Bill reminders · `T2`
- [ ] Financial goal tracking · `T2`
- [ ] Spending analytics · `T2`
- [ ] Financial report generation · `T2`
- [ ] Market terminology learning · `T2`
- [ ] Economics concept tutor · `T2`
- [ ] Mathematical economics assistant · `T2`

## 16. Ai And Machine Learning Intelligence

- [ ] AI/ML news tracker · `T2`
- [ ] Research paper discovery · `T2`
- [ ] Research paper summarisation · `T2`
- [ ] Research topic tracking · `T2`
- [ ] Dataset discovery · `T2`
- [ ] Dataset organiser · `T2`
- [ ] Model comparison · `T2`
- [ ] Model performance tracking · `T2`
- [ ] Experiment tracker · `T2`
- [ ] ML project manager · `T2`
- [ ] AI tool discovery · `T2`
- [ ] AI model directory · `T2`
- [x] Local LLM management · `S2`
- [x] Ollama integration · `S1`
- [ ] Prompt library · `T2`
- [ ] Prompt testing · `T2`
- [ ] RAG knowledge base · `S11`
- [x] Vector database search · `S3`
- [x] Embedding-based search · `S3`
- [ ] Model benchmarking · `T2`
- [ ] AI workflow automation · `T2`
- [ ] AI learning roadmap · `T2`
- [ ] AI/ML concept tutor · `T2`

## 17. Personal Interests

- [ ] Guitar practice tracker · `T2`
- [ ] Guitar learning assistant · `T2`
- [ ] Chord and scale library · `T2`
- [ ] Practice reminders · `T2`
- [ ] Music discovery · `T2`
- [ ] Playlist organiser · `T2`
- [ ] Music mood analyser · `T2`
- [ ] Dance practice tracker · `T2`
- [ ] Dance routine organiser · `T2`
- [ ] Practice session tracker · `T2`
- [ ] Anime watchlist · `T2`
- [ ] Manga reading tracker · `T2`
- [ ] Episode release tracker · `T2`
- [ ] Character and storyline knowledge base · `T2`
- [ ] Fitness tracker · `T2`
- [ ] Workout planner · `T2`
- [ ] Exercise library · `T2`
- [ ] Gym progress tracker · `T2`
- [ ] Personal habit tracker · `T2`
- [ ] Personal hobby dashboard · `T2`

## 18. Productivity Management

- [ ] Smart task manager · `S8`
- [x] Personal calendar · `S4`
- [ ] Daily planner · `S8`
- [ ] Weekly planner · `S8`
- [ ] Monthly planner · `S8`
- [ ] Goal tracker · `S8`
- [x] Habit tracker · `S8` (Step 8: generic tracker engine ("make me a habit tracker"))
- [ ] Routine manager · `S8`
- [~] Focus mode · `S4` (Do Not Disturb on/off via two shortcuts you create once (modules/macos/README.md); tested with fakes)
- [ ] Pomodoro timer · `S12`
- [ ] Time tracking · `T2`
- [ ] Productivity analytics · `T2`
- [ ] Workload management · `S8`
- [ ] Priority management · `S8`
- [x] Context-aware reminders · `S8` (Step 8: inbox-to-tracker proposals + deadline alerts on current data)
- [x] Smart notifications · `S8` (Step 8: skills notify (macOS + chat line), quiet hours hold them for the briefing)
- [x] Daily briefing · `S8` (Step 8: morning-briefing skill at a set time (by chat), catch-up within 3 h)
- [ ] Weekly report · `S8`
- [ ] Monthly report · `T2`
- [ ] Personal journal · `T2`
- [~] Decision assistant · `S2` (general advice in chat only; no structured decision tool yet)
- [~] Decision history · `S3` (decisions are saved as memories (kind 'decision') and listed in /memories; no history view yet)
- [ ] Personal milestone tracker · `S8`
- [ ] Personal achievement timeline · `S8`
- [x] Email prioritisation · `S5` (important = deadline / announcement / approval / direct question, weighted by sender; injections flagged, never important)
- [~] Inbox management · `S5` (unread / important / search / read thread / replies both ways ("did X reply?" and "who's waiting on me?") / draft / reply / forward / send after yes; injected instructions get Robin's fixed warning line; real Mail pending)
- [~] Follow-up reminders · `S8` (Step 6.5: questions waiting for you + your own promises, from chats/email; nudged, never acted on)
- [ ] Clipboard history · `S8`
- [~] Universal search · `S3` (memories, files (Step 4) and email (Step 5); chats come with their module)
- [ ] Personal document vault · `S8`
- [~] Personal knowledge base · `S3` (facts you tell Robin, searchable by meaning; no documents yet (S11))
- [ ] Personal finance management · `T2`
- [ ] Life administration assistant · `S8`

## 19. Personal Ai Memory

- [x] Long-term memory · `S3`
- [x] Short-term conversational memory · `S3`
- [x] Personal profile memory · `S3`
- [~] Academic memory · `S3` (exam dates/plans you tell Robin; no Moodle link yet (S7))
- [~] Project memory · `S3` (project facts as plain memories; not linked to project records yet)
- [x] Preference memory · `S3`
- [x] Important date memory · `S3`
- [x] Decision memory · `S3`
- [~] Conversation search · `S3` (Step 6.5: timeline search across WhatsApp/email with embeddings; "what did X say about Y"; daily chat notes per chat per day for overviews)
- [ ] Memory timeline · `S3`
- [ ] Knowledge graph · `S3`
- [~] Relationship mapping · `S3` ("my sister Riya…" links the memory to a person record; no map view)
- [x] Context retrieval · `S3`
- [ ] Memory summarisation · `S3`
- [x] Memory correction · `S3`
- [x] Memory deletion controls · `S3`
- [ ] Cross-project knowledge retrieval · `S3`
- [~] Personal information organisation · `S3` (memories sorted into fact/preference/plan/date/person/decision, /memories)
- [x] Automatic knowledge capture · `S3`
- [~] Memory-based recommendations · `S3` (relevant memories shape answers (e.g. what to study first); no proactive suggestions)

## 20. Core Jarvis Intelligence

- [x] Natural language interaction · `S2`
- [x] Context-aware responses · `S2`
- [x] Personalised responses · `S2`
- [ ] Voice interaction · `S9`
- [x] Text interaction · `S2`
- [ ] Wake-word activation · `S9`
- [ ] Interruptible conversations · `S9`
- [x] Multi-turn conversations · `S2`
- [x] Long-term contextual awareness · `S3`
- [ ] Proactive intelligence · `S8`
- [ ] Predictive reminders · `S8`
- [ ] Smart recommendations · `S8`
- [~] Multi-step task execution · `S2` (agent loop works (up to 6 steps); the 8B model often misses the 2nd tool in two-part requests)
- [ ] Autonomous workflow engine · `S8`
- [ ] Multi-agent architecture · `S12`
- [ ] Agent collaboration · `T2`
- [ ] Task delegation · `S8`
- [ ] Task prioritisation · `S8`
- [~] Decision-making assistance · `S2` (general advice in chat only; no structured decision tool yet)
- [ ] Research agent · `T2`
- [ ] Coding agent · `S11`
- [ ] Academic agent · `S11`
- [ ] Productivity agent · `S8`
- [ ] Finance agent · `T2`
- [ ] Creative agent · `T2`
- [ ] Data analysis agent · `T2`
- [ ] Computer-use agent · `S13`
- [~] Personal assistant agent · `S2` (agent + safety gate work; only demo tools until S4+)
- [ ] Custom AI skills · `S8`
- [ ] Custom AI plugins · `S14`

## 21. Voice Intelligence

- [ ] Voice activation · `S9`
- [ ] Wake-word detection · `S9`
- [ ] Speech-to-text · `S9`
- [ ] Text-to-speech · `S9`
- [ ] Natural voice responses · `S9`
- [ ] Voice note creation · `S9`
- [ ] Voice-based task creation · `S9`
- [ ] Voice-based reminders · `S9`
- [ ] Voice-based search · `S9`
- [ ] Voice-controlled applications · `S9`
- [ ] Voice-controlled computer · `S9`
- [ ] Multilingual voice support · `T2`
- [ ] Conversation interruption · `S9`
- [ ] Continuous conversation mode · `S9`
- [ ] Voice personalisation · `S9`
- [ ] Speaker recognition where appropriate · `T2`
- [ ] Audio summarisation · `S11`
- [ ] Meeting transcription · `S11`
- [ ] Lecture transcription · `S11`

## 22. Multimodal Intelligence

- [ ] Image understanding · `S13`
- [ ] Screenshot analysis · `S13`
- [~] OCR · `S13` (Step 6.5 fixes: Apple Vision OCR, English + Hindi, of WhatsApp photos and email image attachments during sync, into the timeline; screen OCR still Step 13)
- [ ] Text extraction · `S13`
- [ ] PDF understanding · `S11`
- [ ] Document comparison · `S11`
- [ ] Audio transcription · `S11`
- [ ] Audio summarisation · `S11`
- [ ] Video summarisation · `T2`
- [ ] Lecture recording analysis · `S11`
- [ ] Diagram understanding · `S13`
- [ ] Chart analysis · `S13`
- [ ] Graph interpretation · `S13`
- [ ] Handwritten notes recognition · `S11`
- [ ] Visual search · `S13`
- [ ] Camera-based object recognition · `S13`
- [ ] Real-time visual assistance · `S13`
- [ ] Image-based doubt solving · `S13`
- [ ] Image-based assignment analysis · `S13`
- [ ] Video-based learning assistance · `T2`

## 23. Computer And Device Control

- [x] Desktop application control · `S4`
- [ ] Browser automation · `S13`
- [~] File management · `S4` (Spotlight search, open, reveal, move/rename after a yes; never deletes)
- [~] Folder organisation · `S4` (open folders, move/rename files after a yes; no automatic organising yet)
- [x] Application launching · `S4`
- [x] Application switching · `S4`
- [ ] Terminal command execution · `S8`
- [x] System monitoring · `S4`
- [x] CPU monitoring · `S4`
- [x] RAM monitoring · `S4`
- [x] Battery monitoring · `S4`
- [x] Storage monitoring · `S4`
- [~] Network monitoring · `S4` (Wi-Fi on/off and connected only)
- [ ] Clipboard management · `S8`
- [~] Screenshot capture · `S4` (saved to the Desktop; needs Screen Recording permission (not granted yet); tested with fakes)
- [ ] Window management · `S13`
- [x] Local file search · `S4`
- [ ] Software installation assistance · `T2`
- [ ] Software update tracking · `T2`
- [ ] Cross-device synchronisation · `T2`
- [ ] Phone-to-computer communication · `S10`
- [ ] Remote device control · `S10`
- [ ] Computer automation workflows · `S8`

## 24. Creative Studio

- [ ] Document generation · `T2`
- [ ] Presentation generation · `T2`
- [ ] Report generation · `T2`
- [ ] Research brief generation · `T2`
- [ ] Project proposal generation · `T2`
- [ ] PRD generation · `T2`
- [ ] Technical documentation · `T2`
- [ ] Flowchart generation · `T2`
- [ ] Architecture diagram generation · `T2`
- [ ] Mind map generation · `T2`
- [ ] Spreadsheet generation · `T2`
- [ ] Data visualisation · `T2`
- [ ] Social media content generation · `T2`
- [ ] Caption writing · `T2`
- [ ] Copywriting · `T2`
- [ ] Reel script generation · `T2`
- [ ] Content repurposing · `T2`
- [ ] Poster design assistance · `T2`
- [ ] Graphic design assistance · `T2`
- [ ] Brainstorming assistant · `T2`
- [ ] Idea development · `T2`
- [ ] Storyboarding · `T2`
- [ ] Creative writing assistance · `T2`

## 25. Workflow Automation

- [ ] Automatic task creation from emails · `S8`
- [ ] Automatic deadline extraction · `S8`
- [ ] Automatic calendar scheduling · `S8`
- [ ] Automatic meeting summaries · `S11`
- [ ] Automatic reminder generation · `S8`
- [ ] Automatic file organisation · `S8`
- [ ] Automatic assignment tracking · `S8`
- [ ] Automatic weekly reports · `S8`
- [ ] Automatic project status updates · `S8`
- [ ] Automatic opportunity alerts · `S8`
- [ ] Automatic study revision reminders · `S8`
- [ ] Automatic email drafting · `S8`
- [ ] Automatic follow-up reminders · `S8`
- [ ] Automatic document generation · `T2`
- [ ] Automatic data extraction · `S8`
- [ ] Scheduled workflows · `S8`
- [ ] Conditional workflows · `S8`
- [ ] Trigger-based workflows · `S8`
- [ ] Multi-application workflows · `S8`
- [ ] Custom workflow builder · `S8`
- [ ] Workflow history · `S8`
- [ ] Workflow failure recovery · `S8`
- [ ] Workflow templates · `S8`
- [ ] Reusable automation skills · `S8`

## 26. Smart Dashboard

- [ ] Personal command centre · `S12`
- [ ] Today's schedule · `S12`
- [ ] Upcoming classes · `S12`
- [ ] Upcoming deadlines · `S12`
- [ ] Pending assignments · `S12`
- [ ] Attendance overview · `S12`
- [ ] Academic performance overview · `S12`
- [ ] Exam countdown · `S12`
- [ ] Project progress · `S12`
- [ ] Task overview · `S12`
- [ ] Upcoming events · `S12`
- [ ] Important notifications · `S12`
- [ ] Opportunity feed · `S12`
- [ ] Personal finance overview · `S12`
- [ ] Productivity overview · `S12`
- [ ] Habit overview · `S12`
- [ ] Recent activity · `S12`
- [ ] AI conversation interface · `S12`
- [ ] Voice interaction interface · `S12`
- [ ] Custom widgets · `S12`
- [ ] Customisable layout · `S12`
- [ ] Custom themes · `S12`
- [ ] Mobile dashboard · `S10`
- [ ] Desktop dashboard · `S12`
- [ ] Quick actions · `S12`
- [ ] Search everything · `S12`

## 27. Student Wellbeing And Lifestyle

- [ ] Workload awareness · `T2`
- [ ] Study-life balance tracking · `T2`
- [ ] Break reminders · `T2`
- [ ] Sleep schedule tracking · `T2`
- [ ] Exercise reminders · `T2`
- [ ] Personal routine tracking · `T2`
- [ ] Stress-aware workload suggestions · `T2`
- [ ] Burnout warning indicators · `T2`
- [ ] Personal reflection journal · `T2`
- [ ] Mood journaling · `T2`
- [ ] Social activity reminders · `T2`
- [ ] Wellbeing resource directory · `T2`
- [ ] Campus counselling information · `T2`
- [ ] Emergency contact directory · `T2`
- [ ] Personal boundaries and quiet hours · `T2`

## 28. Student Governance And Feedback

- [ ] Student council updates · `T2`
- [ ] Election manifesto tracker · `T2`
- [ ] Candidate comparison · `T2`
- [ ] Student representative directory · `T2`
- [ ] Student feedback collection · `T2`
- [ ] Feedback categorisation · `T2`
- [ ] Campus issue reporting · `T2`
- [ ] Issue status tracking · `T2`
- [ ] Complaint follow-ups · `T2`
- [ ] Student survey analysis · `T2`
- [ ] Wellbeing fest feedback analysis · `T2`
- [ ] Campus initiative tracker · `T2`
- [ ] Student community sentiment analysis · `PARKED` (needs other users of Robin (separate product))
- [ ] Meeting and discussion summaries · `T2`
- [ ] Accountability dashboard · `T2`

## 29. Personal Finance And Life Administration

- [ ] Expense tracker · `T2`
- [ ] Budget manager · `T2`
- [ ] Subscription manager · `T2`
- [ ] Bill reminders · `T2`
- [ ] Fee payment tracker · `T2`
- [ ] Financial aid tracker · `T2`
- [ ] Reimbursement tracker · `T2`
- [ ] Receipt organiser · `T2`
- [ ] Warranty tracker · `T2`
- [ ] Important document vault · `T2`
- [ ] ID and certificate organiser · `T2`
- [ ] Travel document organiser · `T2`
- [ ] Personal inventory · `T2`
- [ ] Purchase history · `T2`
- [ ] Shopping list · `T2`
- [x] Personal calendar · `S4`
- [ ] Appointment reminders · `T2`
- [ ] Parcel tracking · `T2`
- [ ] Travel planning · `T2`
- [ ] Personal admin automation · `T2`

## 30. Experimental And Advanced Features

- [ ] Personal digital twin · `T2`
- [ ] Predictive workload analyser · `T2`
- [ ] Personal knowledge graph visualiser · `S12`
- [ ] Autonomous research workflows · `T2`
- [ ] Personal AI memory timeline · `S3`
- [ ] Smart campus digital twin · `PARKED` (needs other users of Robin (separate product))
- [ ] Personal opportunity radar · `T2`
- [ ] Voice-controlled computer · `S9`
- [ ] Natural language computer automation · `S13`
- [ ] Collaborative AI agents · `T2`
- [ ] Real-time context awareness · `S13`
- [ ] Self-improving workflow recommendations · `T2`
- [ ] Personal analytics and life insights · `T2`
- [ ] Jarvis-to-Jarvis communication between students · `PARKED` (needs other users of Robin (separate product))
- [ ] Student skill graph · `PARKED` (needs other users of Robin (separate product))
- [ ] Campus talent marketplace · `PARKED` (needs other users of Robin (separate product))
- [ ] Personal knowledge discovery engine · `T2`
- [ ] Predictive deadline conflict detection · `S8`
- [ ] Intelligent schedule optimisation · `S8`
- [ ] Personal AI command language · `T2`
- [ ] Custom AI skill marketplace · `PARKED` (needs other users of Robin (separate product))
- [x] Offline AI mode · `S1`
- [x] Local-first personal assistant · `S1`
- [ ] Multi-device Jarvis network · `PARKED` (needs other users of Robin (separate product))
- [ ] Personal automation marketplace · `PARKED` (needs other users of Robin (separate product))
- [ ] Agent-generated applications and tools · `T2`

## 31. Security, Privacy And Reliability

- [ ] OAuth authentication · `PARKED` (the Mail-app route needs no OAuth; Microsoft Graph is a parked fallback, modules/outlook)
- [x] Permission-based integrations · `S2`
- [ ] Encrypted personal data · `S14`
- [x] Local memory storage · `S2`
- [x] User-controlled memory · `S3`
- [~] Integration permission management · `S2` (module manifests enforced; no screen to view/change them yet)
- [x] Action confirmation system · `S2`
- [x] Audit logs · `S2`
- [~] Workflow history · `S2` (every tool call is in action_log; workflows themselves come in S8)
- [x] Error detection · `S2`
- [ ] Failed task recovery · `S14`
- [ ] Backup and restore · `S14`
- [ ] Data export · `S14`
- [x] Data deletion · `S2`
- [ ] Integration health monitoring · `S14`
- [ ] Source citations · `S8`
- [~] Privacy controls · `S2` (secrets in Keychain, robin wipe/export, network allowlist; no per-module toggles yet)
- [ ] Role-based access · `PARKED` (not needed for one user)
- [ ] Session management · `PARKED` (not needed for one user)
- [x] Secure API key storage · `S5` (core/secrets.py: macOS Keychain, hidden input, redacted everywhere; built in the security baseline)
- [x] Activity logs · `S2`
- [x] Confirmation for sensitive actions · `S2`
- [x] Human approval for important operations · `S2`

## 32. Customisation

- [x] Custom Jarvis personality · `S1`
- [ ] Custom voice · `S9`
- [ ] Custom wake word · `S9`
- [ ] Custom dashboard · `S12`
- [ ] Custom themes · `S12`
- [ ] Custom shortcuts · `S12`
- [ ] Custom commands · `S12`
- [ ] Custom AI agents · `S12`
- [ ] Custom skills · `S8`
- [ ] Custom workflows · `S8`
- [ ] Custom notification rules · `S8`
- [ ] Custom memory settings · `S3`
- [ ] Custom integrations · `S14`
- [ ] Custom automation triggers · `S8`
- [ ] Personal preferences · `S12`
- [ ] Per-project settings · `S12`
- [ ] Per-course settings · `S12`
- [ ] Custom modes · `S12`
- [ ] Developer mode · `S12`
- [~] Focus mode · `S4` (Do Not Disturb on/off via two shortcuts you create once (modules/macos/README.md); tested with fakes)
- [ ] Study mode · `S12`
- [ ] Work mode · `S12`
- [ ] Research mode · `S12`
- [ ] Campus mode · `S12`

## 33. Jarvis Modes

- [ ] General assistant mode · `S12`
- [ ] College mode · `S12`
- [ ] Study mode · `S12`
- [ ] Exam preparation mode · `S12`
- [ ] Research mode · `S12`
- [ ] Coding mode · `S12`
- [ ] Developer mode · `S12`
- [ ] Project management mode · `S12`
- [ ] Finance mode · `S12`
- [ ] Career mode · `S12`
- [ ] Fitness mode · `S12`
- [ ] Creative mode · `S12`
- [~] Focus mode · `S4` (Do Not Disturb on/off via two shortcuts you create once (modules/macos/README.md); tested with fakes)
- [ ] Meeting mode · `S12`
- [ ] Travel mode · `S12`
- [ ] Personal administration mode · `S12`
- [ ] Emergency mode · `S12`
- [x] Offline mode · `S1`
