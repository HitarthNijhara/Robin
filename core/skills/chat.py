"""Skills + trackers by chat (Step 8): the fast lane (no model) and the two model tools `skills` and `tracker`.

    "what skills do I have"            "turn off attendance guard" / "enable grade posted"
    "move my briefing to 8"            "quiet hours 1 to 9"            "run my morning briefing"
    "add it" / "add them" / "skip it"  (a deadline proposal: saved only after this, in "Robin Test" while dry run)
    "make me an internship tracker (company, role, deadline)"     "add Google SWE to my internship tracker"
    "show my internship tracker"  "mark Google applied in my internship tracker"  "remove Google from …" (yes needed)
"""

import json
import re
from datetime import datetime

from core.skills import SkillEngine, SkillError, load_all, parse_hhmm, save_user
from core.skills.tracker import TrackerError, Trackers

_L = r"^\s*(?:(?:hey|ok|okay|so|robin|please|can you|could you)[\s,]+)*"
_T = r"(?:[\s,]+(?:please|robin))?\s*[?.!]*\s*$"


def _rx(body: str) -> re.Pattern:
    return re.compile(_L + "(?:" + body + ")" + _T, re.I)


_TIME = r"\d{1,2}(?::\d\d)?\s*(?:am|pm|a\.m\.|p\.m\.)?"
ROUTES = [
    ("list", _rx(r"(?:what|which) (?:skills|automations) (?:do i have|are there|are on|are running)|"
                 r"(?:list|show)(?: me)? (?:all )?(?:my |the )?(?:skills|automations)|my skills")),
    ("quiet", _rx(rf"(?:set |change )?(?:my )?quiet hours?(?: (?:to|from|are|=))? (?P<a>{_TIME}) (?:to|-|–|till|"
                  rf"until) (?P<b>{_TIME})")),
    ("time", _rx(rf"(?:move|set|change|shift|put) (?:my |the )?(?P<n>[\w -]{{3,40}}?)(?: time)? to (?P<t>{_TIME})|"
                 rf"(?:give me |send me |do )?(?:my |the )?(?P<n2>[\w -]{{3,40}}?) at (?P<t2>{_TIME}) (?:from now on|"
                 rf"every day|daily|instead)")),
    ("toggle", _rx(r"(?:turn|switch) (?P<on>on|off) (?:my |the )?(?P<n>[\w -]{3,40}?)(?: skill)?|"
                   r"(?:turn|switch) (?:my |the )?(?P<n2>[\w -]{3,40}?)(?: skill)? (?P<on2>on|off)|"
                   r"(?P<v>enable|disable|stop|pause|resume|start|mute|unmute) (?:my |the )?(?P<n3>[\w -]{3,40}?)"
                   r"(?: skill)?")),
    ("run", _rx(r"(?:run|do|give me|show me) (?:my |the )?(?P<n>[\w -]{3,40}?)(?: skill)? now")),
    ("accept", _rx(r"(?:yes,? )?(?:add|save) (?P<w>it|them|that|those|all(?: of them)?|both)(?: to my (?:calendar|"
                   r"reminders))?")),
    ("reject", _rx(r"(?:no,? )?(?:skip|ignore|don'?t add|forget) (?:it|them|that|those|all(?: of them)?)")),
    ("t_create", _rx(r"(?:make|create|start|set up|build) (?:me )?(?:an? |my |new )*(?P<name>[\w -]{2,30}?) "
                     r"tracker(?:\s*(?:with|for|fields?:?|columns?:?)?\s*\(?(?P<fields>[^)]*?)\)?)?")),
    ("t_list", _rx(r"(?:show|list)(?: me)? (?:all )?(?:my |the )?trackers|what trackers do i have")),
    ("t_add", _rx(r"add (?P<item>.+?) to (?:my |the )?(?P<name>[\w -]{2,30}?) tracker")),
    ("t_show", _rx(r"(?:show|list|open)(?: me)? (?:my |the )?(?P<name>[\w -]{2,30}?) tracker|what(?:'s| is) (?:in|on) "
                   r"(?:my |the )?(?P<name2>[\w -]{2,30}?) tracker")),
    ("t_update", _rx(r"(?:mark|set) (?P<item>.+?) (?:as )?(?P<value>[\w -]{2,25}?) in (?:my |the )?"
                     r"(?P<name>[\w -]{2,30}?) tracker|(?:update|change|set) (?P<item2>.+?)(?:'s)? (?P<field>[\w ]{2,20}?) "
                     r"to (?P<value2>.{1,60}?) in (?:my |the )?(?P<name2>[\w -]{2,30}?) tracker")),
    ("t_remove", _rx(r"(?:remove|delete) (?P<item>.+?) from (?:my |the )?(?P<name>[\w -]{2,30}?) tracker")),
]


def match(text: str):
    for name, rx in ROUTES:
        m = rx.match(text)
        if m:
            return name, {k: (v or "").strip() for k, v in m.groupdict().items()}
    return None


def find_skill(said: str):
    """'attendance guard' / 'the briefing' / 'grade posted alerts' → the skill (None if it isn't one)."""
    s = re.sub(r"(?i)\b(?:my|the|skill|alerts?|notifications?|automation)\b", " ", said or "").lower()
    s = " ".join(s.replace("-", " ").split())
    if not s:
        return None
    best, top = None, 0.0
    for k in load_all():
        words = set(f"{k.name.replace('-', ' ')} {k.title.lower()}".split())
        want = set(s.split())
        score = len(want & words) / len(want) if want else 0
        if s in (k.name.replace("-", " "), k.title.lower()):
            score = 2
        if score > top:
            best, top = k, score
    return best if top >= 0.5 else None


class SkillsLane:
    """Everything above, in code. `executor` runs the proposal's writes (private writes, with undo); `ask` is the
    chat's input for the strict yes."""

    def __init__(self, engine: SkillEngine, db, profile_fn, save_profile, executor=None, ask=None):
        self.engine = engine
        self.trackers = Trackers(db)
        self.db = db
        self.profile = profile_fn
        self.save_profile = save_profile
        self.executor = executor
        self.ask = ask

    _TYPOS = ((r"^(\s*)(?:dd|ad|addd)\s", r"\1add "), (r"\bintern?ship?s?\b|\bintership\b|\binternhsip\b",
                                                         "internship"), (r"\btracekr\b|\btrakcer\b|\btraker\b",
                                                                         "tracker"))

    def handle(self, line: str) -> str | None:
        for a, b in self._TYPOS:  # small typos never send a tracker request to the model
            line = re.sub(a, b, line, flags=re.I)
        pending = self._pending_tracker(line)
        if pending is not None:
            return pending
        hit = match(line)
        if hit is None:
            return None
        kind, a = hit
        try:
            return getattr(self, f"_{kind}")(a)
        except (SkillError, TrackerError) as e:
            return f"I couldn't do that: {e}."

    # ---- skills
    def describe(self) -> str:
        now = self.engine.now()
        lines = ["Your skills (they run while Robin is open):"]
        for s in load_all():
            nxt = self.engine.next_run(s, now)
            when = ("off" if not s.enabled else f"next {nxt.strftime('%a %H:%M')}" if nxt else s.schedule())
            lines.append(f"- {s.title}: {'on' if s.enabled else 'off'} · {s.schedule()} · {when}")
        p = self.profile()
        lines.append(f"Quiet hours: {p.quiet_start}-{p.quiet_end} (held for the next briefing).")
        return "\n".join(lines)

    def _list(self, a) -> str:
        return self.describe()

    def _toggle(self, a) -> str | None:
        name = a.get("n") or a.get("n2") or a.get("n3")
        s = find_skill(name)
        if s is None:
            return None  # not a skill ("turn off focus"): another lane handles it
        on = (a.get("on") or a.get("on2") or "").lower() == "on" or (a.get("v") or "").lower() in (
            "enable", "resume", "start", "unmute")
        s.enabled = on
        save_user(s)
        note = ""
        if s.name == "attendance-guard" and on:
            note = " It uses the numbers you tell me (\"I've attended 22 of 26 in CS101\")."
        return f"{s.title} is {'on' if on else 'off'}.{note}"

    def _time(self, a) -> str | None:
        s = find_skill(a.get("n") or a.get("n2"))
        if s is None or s.kind not in ("daily", "weekdays"):
            return None if s is None else f"{s.title} runs {s.schedule()}, not at a set time."
        t = parse_hhmm(a.get("t") or a.get("t2"))
        s.trigger = {s.kind: t}
        save_user(s)
        warn = " That's inside your quiet hours, so it waits until they end." if self.engine.quiet(
            datetime.combine(self.engine.now().date(), datetime.strptime(t, "%H:%M").time(), self.engine.now().tzinfo)
        ) else ""
        return f"{s.title} now runs {s.schedule()}.{warn}"

    def _quiet(self, a) -> str:
        start, end = parse_hhmm(a["a"]), parse_hhmm(a["b"])
        p = self.profile().model_copy(update={"quiet_start": start, "quiet_end": end})
        self.save_profile(p)
        return f"Quiet hours are now {start}-{end}. Nothing notifies then; it waits for your next briefing."

    def _run(self, a) -> str | None:
        s = find_skill(a["n"])
        if s is None:
            return None
        return self.engine.run_now(s.name)

    # ---- deadline proposals (inbox-to-tracker)
    def _accept(self, a) -> str | None:
        props = self.engine.proposals()
        if not props:
            return None
        todo = props if a["w"].lower() not in ("it", "that") else props[-1:]
        done = []
        for p in todo:
            with self.db.conn:
                self.db.conn.execute("INSERT INTO deadline (title, due_at, status, data, source) VALUES (?, ?, 'open', "
                                     "?, 'robin')", (p["title"], p["due"], json.dumps({"from": p["source"]})))
            notes = []
            if self.executor is not None:
                for tool, args in (("reminder_create", {"title": p["title"], "when": p["due"]}),
                                   ("calendar_create_event", {"title": f"Due: {p['title']}", "when": p["due"],
                                                              "duration_minutes": 30})):
                    if self.executor.registry.get(tool) is None:
                        continue
                    o = self.executor.run(tool, args, outside_source=f"{p['source']} (via inbox-to-tracker)")
                    what = tool.split("_")[0]
                    notes.append(f"{what} saved" if o.status == "ok" else
                                 f"{what} not saved (dry run)" if o.status == "dry_run" else f"{what} {o.status}")
            done.append(p["title"] + (f" ({', '.join(notes)})" if notes else " (deadline saved; reminders need "
                                                                             "Robin's Mac module)"))
        left = [p for p in props if p not in todo]
        self.engine._meta("proposals", json.dumps(left))
        return "Saved: " + "; ".join(done) + "."

    def _reject(self, a) -> str | None:
        n = self.engine.clear_proposals()
        return f"Skipped {n} proposal{'s' if n != 1 else ''}." if n else None

    # ---- trackers
    pending: dict | None = None  # a proposed tracker, waiting for the user's yes

    def _t_create(self, a) -> str:
        from core.skills.tracker import fields_ok, suggest_fields

        raw = re.sub(r"(?i)^\s*(?:with|for|fields?|columns?)\s*:?\s*", "", a.get("fields") or "")
        fields = [x.strip() for x in re.split(r"\s*(?:,|\band\b|/)\s*", raw) if x.strip()]
        name = re.sub(r"[,;].*$", "", a["name"]).strip()
        if fields_ok(fields):
            n = self.trackers.create(name, fields)
            return (f"Made your {n} tracker with: {', '.join(self.trackers.fields(n))}. Say \"add <item> to my {n} "
                    "tracker\".")
        # no real field names (or an instruction like "tweak it to my interests"): propose, never invent columns
        self.pending = {"name": name, "fields": suggest_fields(name)}
        return self._show_pending()

    def _about_user(self) -> str:
        """A short hint from what Robin knows (saved interests, current courses): shown, never stored as fields."""
        try:
            facts = [r["text"] for r in self.db.conn.execute(
                "SELECT text FROM memory_fact WHERE text LIKE '%interest%' OR text LIKE '%into %' OR text LIKE "
                "'%i like%' OR text LIKE '%i love%' ORDER BY id DESC LIMIT 5").fetchall()]
            courses = [r["name"] for r in self.db.conn.execute(
                "SELECT name, data FROM course WHERE source = 'moodle'").fetchall()
                       if not json.loads(r["data"] or "{}").get("past")]
        except Exception:
            facts, courses = [], []
        bits = []
        if facts:
            bits.append("what you've told me you're into (" + "; ".join(f[:50] for f in facts[:2]) + ")")
        if courses:
            bits.append("your courses (" + ", ".join(courses[:3]) + ")")
        return ("For \"domain\" I'll keep " + " and ".join(bits) + " in mind.") if bits else ""

    def _show_pending(self) -> str:
        p = self.pending
        hint = self._about_user() if "domain" in p["fields"] else ""
        return (f"For your {p['name']} tracker I'd keep: {', '.join(p['fields'])}." + (f" {hint}" if hint else "")
                + " Say \"yes\" to create it, or change it (\"add <field>\", \"drop <field>\", \"use: a, b, c\").")

    _YES = re.compile(r"^\s*(?:yes|yep|yeah|ok|okay|sure|sounds good|looks good|go ahead|do it|create it|perfect|"
                      r"great|that works)\b[\s.!]*$", re.I)

    def _pending_dup(self, line: str) -> str | None:
        if not self.dup:
            return None
        d = self.dup
        low = line.strip().lower().rstrip(".!")
        if re.match(r"^(?:update(?: it| that| the (?:old|existing) one)?|yes,? update(?: it)?|merge(?: them)?)$", low):
            self.dup = None
            it = d["existing"]
            for k, v in d["vals"].items():
                it = self.trackers.update(d["tracker"], it["title"], k, v)
            changed = ", ".join(f"{k} {v}" for k, v in d["vals"].items() if k != "status")
            return f"Updated {it['title']}" + (f": {changed}." if changed else " (nothing new to change).")
        if re.match(r"^(?:add (?:a )?(?:second|another|new)(?: one)?|add it anyway|add anyway|keep both|both)$", low):
            self.dup = None
            return self._t_add({"name": d["tracker"], "item": d["item"], "force": True})
        if re.match(r"^(?:no|nope|skip(?: it)?|leave it|cancel|never mind|forget it)$", low):
            self.dup = None
            return "Left it as it was."
        self.dup = None  # anything else: a new request
        return None

    def _pending_tracker(self, line: str) -> str | None:
        dup = self._pending_dup(line)
        if dup is not None:
            return dup
        if not self.pending:
            return None
        p = self.pending
        if self._YES.match(line):
            self.pending = None
            n = self.trackers.create(p["name"], p["fields"])
            return f"Made your {n} tracker with: {', '.join(self.trackers.fields(n))}. Say \"add <item> to my {n} tracker\"."
        m = re.match(r"(?i)^\s*(?:use|fields?|columns?)\s*:?\s*(.+)$", line)
        if m:
            p["fields"] = [x.strip().lower() for x in re.split(r"\s*(?:,|\band\b)\s*", m.group(1)) if x.strip()]
            return self._show_pending()
        m = re.match(r"(?i)^\s*(?:drop|remove|without|no)\s+(?:the\s+)?(.+?)(?:\s+field|\s+column)?[\s.!]*$", line)
        if m:
            gone = {x.strip().lower() for x in re.split(r"\s*(?:,|\band\b)\s*", m.group(1))}
            p["fields"] = [f for f in p["fields"] if f not in gone]
            return self._show_pending()
        m = re.match(r"(?i)^\s*(?:add|also|plus|include)\s+(?:a\s+|the\s+)?(.+?)(?:\s+field|\s+column)?[\s.!]*$", line)
        if m and " to my " not in line.lower():
            p["fields"] += [x.strip().lower() for x in re.split(r"\s*(?:,|\band\b)\s*", m.group(1)) if x.strip()]
            return self._show_pending()
        if re.match(r"(?i)^\s*(?:no|cancel|never mind|forget it)\b", line):
            self.pending = None
            return "OK, no tracker."
        return None

    def _t_list(self, a) -> str:
        names = self.trackers.names()
        return ("Your trackers: " + ", ".join(names) + ".") if names else "No trackers yet. Say \"make me a … tracker\"."

    dup: dict | None = None  # "already there: update it or add a second?" waiting for the answer

    def _t_add(self, a) -> str:
        t, title, vals = self.trackers.parse(a["name"], a["item"])
        same = self.trackers.similar(t, title)
        if same is not None and not a.get("force"):
            self.dup = {"tracker": t, "existing": same, "item": a["item"], "vals": vals}
            have = ", ".join(f"{k} {v}" for k, v in same["fields"].items() if k != "status" and v)
            new = ", ".join(f"{k} {v}" for k, v in vals.items() if k != "status")
            return (f"{same['title']} is already in your {t} tracker" + (f" ({have})" if have else "") + ". "
                    + (f"Update it with {new}, or add a second one?" if new else "Update it, or add a second one?")
                    + " Say \"update it\" or \"add a second\".")
        it = self.trackers.add(a["name"], a["item"])
        extra = ", ".join(f"{k} {v}" for k, v in it["fields"].items() if k != "status")
        return f"Added {it['title']} to your {it['tracker']} tracker" + (f" ({extra})" if extra else "") + "."

    on_list = None  # the context layer: (kind, [Entity]) for every list shown ("open the 2nd", "list them")

    def _t_show(self, a) -> str:
        name = a.get("name") or a.get("name2")
        text = self.trackers.show(name)
        if self.on_list is not None:
            from core.convo import Entity

            t = self.trackers.find(name)
            self.on_list("tracker", [Entity("tracker_row", str(i["id"]), i["title"], {
                "tracker": t, "detail": " · ".join([i["status"]] + [f"{k} {v}" for k, v in i["fields"].items()
                                                                     if k != "status" and v])})
                for i in self.trackers.items(name)], f"Your {t} tracker")
        return text

    def _t_update(self, a) -> str:
        name = a.get("name") or a.get("name2")
        if a.get("item2"):
            it = self.trackers.update(name, a["item2"], a["field"], a["value2"])
            return f"{it['title']}: {a['field']} is now {a['value2']}."
        it = self.trackers.update(name, a["item"], "status", a["value"])
        return f"{it['title']} is now {a['value']}."

    def _t_remove(self, a) -> str:
        from core.actions.confirm import strict_yes

        it = self.trackers._item(a["name"], a["item"])
        if self.ask is None or not strict_yes(self.ask, f"remove \"{it['title']}\" from your tracker").ok:
            return "Kept it."
        self.trackers.remove(a["name"], a["item"])
        return f"Removed {it['title']}."


def skill_tools(lane: SkillsLane) -> list:
    """The model's 2 tools (the fast lane handles the usual phrasings without it)."""
    from core.tools.base import Tool, params

    S = {"type": "string"}

    def skills(a: dict) -> dict:
        act = str(a.get("action") or "list").lower()
        name = str(a.get("name") or "")
        line = {"list": "what skills do I have", "enable": f"turn on {name}", "disable": f"turn off {name}",
                "run": f"run {name} now", "set_time": f"move {name} to {a.get('time', '')}",
                "quiet_hours": f"quiet hours {a.get('start', '')} to {a.get('end', '')}"}.get(act, "what skills do I have")
        return {"answer": lane.handle(line) or f"There's no skill called \"{name}\"."}

    def tracker(a: dict) -> dict:
        """Same path as the fast lane; every write is read back, and the answer says plainly if it didn't happen."""
        act = str(a.get("action") or "list").lower()
        n = re.sub(r"(?i)\s*\btrackers?\b\s*", " ", str(a.get("name") or "")).strip()
        item = str(a.get("item") or "").strip()
        before = len(lane.trackers.items(n)) if act == "add" and lane.trackers.find(n) else None
        line = {"create": f"make me a {n} tracker ({a.get('fields', '')})", "add": f"add {item} to my {n} tracker",
                "list": f"show my {n} tracker" if n else "show my trackers",
                "update": f"update {item} {a.get('field', 'status')} to {a.get('value', '')} in my {n} tracker",
                "done": f"mark {item} done in my {n} tracker"}.get(act, "show my trackers")
        text = lane.handle(line) or "I couldn't do that."
        ok = not text.startswith("I couldn't")
        if act == "add":  # verify: the item is really there now
            t = lane.trackers.find(n)
            ok = t is not None and before is not None and len(lane.trackers.items(n)) == before + 1
            if not ok and lane.dup is not None:
                pass  # "already there: update it or add a second?" (nothing saved yet; the user answers)
            elif not ok and not text.startswith("I couldn't"):
                text = f"I couldn't add it: there's no {n} tracker yet (say \"make me a {n} tracker\")."
        out = {"ok": ok, "answer": text, "note": "Tell the user exactly this. If ok is false, nothing was saved."}
        if n and lane.trackers.find(n):
            out["items"] = [i["title"] for i in lane.trackers.items(n)][-20:]
        return out

    return [
        Tool("skills", "Robin's automations (skills): list them, turn one on/off, run one now, change its time, or "
             "set quiet hours. action: list / enable / disable / run / set_time / quiet_hours; name: e.g. 'morning "
             "briefing'; time: e.g. '8:30'; start / end: quiet hours like '1' and '9'.",
             params({"action": S, "name": S, "time": S, "start": S, "end": S}), "local", skills, group="skills",
             tags=["skill", "skills", "automation", "briefing", "quiet hours", "turn off", "turn on", "remind me daily"]),
        Tool("tracker", "The user's own trackers (any list: internships, applications, books…). action: create / "
             "add / list / update / done; name: the tracker; item: the entry; fields: for create, comma-separated; "
             "field / value: for update.",
             params({"action": S, "name": S, "item": S, "fields": S, "field": S, "value": S}), "local", tracker,
             group="skills", tags=["tracker", "track", "list", "internship", "applications"]),
    ]
