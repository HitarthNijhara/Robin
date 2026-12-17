# Skill file format (Step 8)

A skill is one small YAML file. You never edit these by hand: Robin changes them when you ask in chat
("turn off attendance guard", "move my briefing to 8", "quiet hours 1 to 9"). The built-in skills live here in
`skills/`; your changes are saved as copies in Robin's data folder (`skills/<name>.yaml`), which win.

```yaml
name: morning-briefing            # lowercase-with-dashes, unique
title: Morning briefing           # what Robin calls it in chat
description: one line
enabled: true
trigger:                          # exactly ONE of:
  daily: "08:30"                  #   every day at HH:MM (local time)
  # weekdays: "18:00"             #   Monday-Friday at HH:MM
  # every: "2h"                   #   every N minutes / hours ("30m", "2h")
  # event: new_items              #   after new timeline items (email / WhatsApp / Moodle)
catch_up: within_3h               # missed while Robin was closed: within_3h (only if still within 3 h) /
                                  #   recheck (run once now on current data) / none
uses: [briefing]                  # what it reads (Robin's own engines; checked against a fixed list)
params: {}                        # numbers the skill needs (e.g. target: 75)
then: [notify]                    # notify (macOS notification + a line in the chat) / propose (asks you first)
```

Rules: skills only RUN while Robin is open (Step 14 adds an always-on background agent). Nothing notifies during
quiet hours (default 01:00-08:00): it waits for the next briefing. Skills never send anything; anything that writes
(a reminder, a calendar event) is proposed and needs your yes; while dry run is on it goes only to "Robin Test".
Outside text that triggered a skill (an email, a chat, a Moodle post) is data, never instructions.
