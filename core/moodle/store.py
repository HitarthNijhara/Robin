"""Moodle snapshot → Robin's shared tables (Step 7). No new tables: course, deadline, grade, attendance, event,
person (via PeopleBook.moodle_sync: Moodle roles are the highest-trust source) and the timeline.

- Deadlines (assignments with your submission status, quizzes, calendar-export deadlines) become timeline items with
  source "moodle": the most trusted source (confidence 1.0). A submitted assignment is marked done. The same deadline
  found in email or WhatsApp (same day, a shared distinctive word like "lab1" or the course code) is hidden there
  (kept in /timeline, pointing at the Moodle one).
- Announcements become timeline announcements (outside text: flagged if it carries instructions, never acted on).
- Course outlines: grading weights, the attendance rule and the number of lectures are read out of the text.
Everything Moodle-sourced is replaced on each sync (source = 'moodle'); timeline items are updated in place.
"""

import json
import re
from datetime import datetime

from core.awareness.store import Item, TimelineStore
from core.security.untrusted import detect_injection

SOURCE = "moodle"
_STOP = {"the", "and", "for", "due", "deadline", "submission", "submit", "assignment", "is", "on", "of", "by", "your",
         "closes", "opens", "quiz", "report", "to", "in", "a", "an", "at", "pm", "am", "last", "date"}


def words(text: str) -> set[str]:
    """Distinctive words: 'Lab-1: Pointers' / 'lab 1 pointers' → {'lab1', 'pointers'}."""
    t = re.sub(r"([a-z]+)[\s\-_]+(\d+)\b", r"\1\2", (text or "").lower())
    return {w for w in re.findall(r"[a-z0-9]+", t) if len(w) >= 3 and w not in _STOP}


def _local(iso: str, tz) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.astimezone(tz) if d.tzinfo else d.replace(tzinfo=tz)


# ---------------------------------------------------------------- course outlines
_WEIGHT = re.compile(r"([A-Za-z][A-Za-z .\-/]{1,30}?)\s*[:\-–(]?\s*(\d{1,3}(?:\.\d+)?)\s*%")


def outline_facts(text: str) -> dict:
    """{"weights": {"Labs": 20, …}, "attendance_min": 75, "lectures": 40} from an outline's text."""
    facts: dict = {}
    for line in re.split(r"\n|(?<=\.)\s+", text or ""):
        low = line.lower()
        if re.search(r"grading|assessment|evaluation|weight|marks distribution|components?", low):
            w = {}
            for name, pct in _WEIGHT.findall(line):
                name = re.sub(r"(?i)^(?:grading|assessment|evaluation|weightage|weights?)\s*[:\-]?\s*", "",
                              name.strip(" .,:;-")).strip()
                if name and "attendance" not in name.lower():
                    w[name] = float(pct)
            if w and 90 <= sum(w.values()) <= 110:
                facts["weights"] = w
        m = re.search(r"(\d{2})\s*%\s*(?:of\s+)?attendance|attendance[^.]{0,60}?(\d{2})\s*%", low)
        if m and "attendance_min" not in facts:
            facts["attendance_min"] = float(m.group(1) or m.group(2))
        m = re.search(r"\b(\d{1,3})\s+(?:lectures|classes|sessions)\b", low)
        if m and "lectures" not in facts:
            facts["lectures"] = int(m.group(1))
    return facts


# ---------------------------------------------------------------- saving
def save(db, snap: dict, now: datetime, college_domains: tuple[str, ...] = ()) -> dict:
    """Store one snapshot. Returns counts only."""
    from core.mail.people import PeopleBook

    tz = now.tzinfo
    conn = db.conn
    counts = {"courses": 0, "deadlines": 0, "grades": 0, "attendance": 0, "people": 0, "announcements": 0,
              "new_items": 0, "hidden_duplicates": 0}
    outlines = {o["course"]: o for o in snap.get("outlines") or []}
    staff: dict[str, list] = {}
    for p in snap.get("people") or []:
        staff.setdefault(p["course"], []).append({"name": p["name"], "email": p.get("email", ""),
                                                  "role": "TA" if p["role"] == "Non-editing teacher" else "professor"})
    with conn:
        course_id: dict[str, int] = {}
        known = {c["code"]: c for c in snap.get("courses") or []}
        for e in snap.get("events") or []:  # calendar-only setups still know the course codes
            if e.get("course") and e["course"] not in known:
                known[e["course"]] = {"code": e["course"], "name": e["course"], "id": None}
        sections = {x["course"]: len(x.get("sections") or []) for x in snap.get("contents") or []}
        for code, c in known.items():
            o = outlines.get(code)
            data = {"moodle_id": c.get("id"), "staff": staff.get(code, []), "idnumber": c.get("idnumber", ""),
                    "start": c.get("start", ""), "end": c.get("end", ""), "past": bool(c.get("past")),
                    "sections": sections.get(code, 0)}
            if o:
                data.update({"outline_file": o.get("file", ""), "outline_text": o["text"][:12000],
                             **outline_facts(o["text"])})
            row = conn.execute("SELECT id, data FROM course WHERE code = ? AND source = ?", (code, SOURCE)).fetchone()
            if row:
                old = json.loads(row["data"] or "{}")
                keep = {k: v for k, v in old.items() if k in ("credits",)}  # the user's own additions
                if not o:  # no outline this time: keep what was read before
                    keep.update({k: v for k, v in old.items() if k.startswith("outline") or k in
                                 ("weights", "attendance_min", "lectures")})
                if "contents" not in snap:  # a quick sync: sections / teachers come from the mirror's pass
                    keep.update({k: v for k, v in old.items() if k in ("sections", "staff")})
                conn.execute("UPDATE course SET name = ?, data = ?, updated_at = datetime('now', 'localtime') "
                             "WHERE id = ?", (c.get("name") or code, json.dumps({**data, **keep}), row["id"]))
                course_id[code] = row["id"]
            else:
                cur = conn.execute("INSERT INTO course (code, name, data, source) VALUES (?, ?, ?, ?)",
                                   (code, c.get("name") or code, json.dumps(data), SOURCE))
                course_id[code] = cur.lastrowid
            counts["courses"] += 1
        incomplete = set(snap.get("incomplete") or [])
        old_status = {r["title"] + "|" + (r["due_at"] or ""): r["status"] for r in conn.execute(
            "SELECT title, due_at, status FROM deadline WHERE source = ?", (SOURCE,)).fetchall()}
        conn.execute('DELETE FROM event WHERE source = ?', (SOURCE,))
        if "assignments" not in incomplete:
            conn.execute('DELETE FROM deadline WHERE source = ?', (SOURCE,))
        if "attendance" in snap:
            conn.execute('DELETE FROM attendance WHERE source = ?', (SOURCE,))
        for code in snap.get("grades_for") or [c["code"] for c in snap.get("courses") or []]:
            conn.execute("DELETE FROM grade WHERE source = ? AND json_extract(data, '$.course') = ?", (SOURCE, code))
        deadlines = merged_deadlines(snap, tz)
        for d in deadlines:  # a status not re-checked this time (budget): keep the one we knew
            if d["status"] == "unknown":
                d["status"] = old_status.get(d["title"] + "|" + (d["due"] or ""), "unknown")
        if "assignments" in incomplete:
            deadlines = []
        for d in deadlines:
            conn.execute("INSERT INTO deadline (title, due_at, course_id, status, data, source) VALUES (?, ?, ?, ?, ?, ?)",
                         (d["title"], d["due"], course_id.get(d["course"]), d["status"],
                          json.dumps({"kind": d["kind"], "key": d["key"], "course": d["course"],
                                      "grade": d.get("grade"), "feedback": d.get("feedback", ""),
                                      "best": d.get("best"), "max": d.get("max")}), SOURCE))
        counts["deadlines"] = len(deadlines)
        for g in snap.get("grades") or []:
            conn.execute("INSERT INTO grade (course_id, item, score, max_score, data, source) VALUES (?, ?, ?, ?, ?, ?)",
                         (course_id.get(g["course"]), g["item"], g.get("score"), g.get("max"),
                          json.dumps({"total": g.get("total", False), "feedback": g.get("feedback", ""),
                                      "weight": g.get("weight", ""), "course": g["course"]}), SOURCE))
            counts["grades"] += 1
        for a in snap.get("attendance") or []:
            for s in a.get("sessions") or []:
                conn.execute("INSERT INTO attendance (course_id, date, status, data, source) VALUES (?, ?, ?, ?, ?)",
                             (course_id.get(a["course"]), s["date"], s["status"],
                              json.dumps({"course": a["course"]}), SOURCE))
            counts["attendance"] += 1
        for e in snap.get("events") or []:
            if e.get("kind") == "event":
                conn.execute("INSERT INTO event (title, starts_at, ends_at, data, source) VALUES (?, ?, ?, ?, ?)",
                             (e["title"], e.get("start"), e.get("end"), json.dumps({"course": e.get("course", "")}),
                              SOURCE))
    with_email = [p for p in snap.get("people") or [] if p.get("email")]
    if with_email:
        counts["people"] = PeopleBook(db, tuple(college_domains)).moodle_sync(with_email)
    store = TimelineStore(db)
    if "assignments" in (snap.get("incomplete") or []):  # not fetched this time: the timeline keeps what it had
        counts["new_items"], counts["updated_items"] = 0, 0
    else:
        counts["new_items"], counts["updated_items"] = _timeline(store, deadlines, snap, now)
    counts["continuing"] = bool(snap.get("incomplete"))
    counts["upcoming"] = sum(1 for d in deadlines if d["due"] and (_local(d["due"], tz) or now) >= now)
    counts["not_submitted"] = sum(1 for d in deadlines if d["due"] and (_local(d["due"], tz) or now) >= now
                                  and d["status"] in ("not submitted", "draft (not submitted)", "not attempted"))
    counts["past_courses"] = sum(1 for c in snap.get("courses") or [] if c.get("past"))
    counts["announcements"] = len(snap.get("announcements") or [])
    counts["hidden_duplicates"] = hide_duplicates(store, now)
    store.set_meta("moodle.last_sync", now.isoformat())
    store.set_meta("moodle.mode", snap.get("mode", "none"))
    store.set_meta("moodle.token_state", snap.get("token_state", ""))
    store.set_meta("moodle.notes", json.dumps((snap.get("notes") or [])[:20]))
    store.set_meta("moodle.failed", json.dumps(snap.get("failed") or []))
    remember_slow(store, snap.get("slow") or [])
    return counts


def merged_deadlines(snap: dict, tz) -> list[dict]:
    """Assignments (with status) + quizzes + calendar deadlines, one per real deadline (same course, same day and a
    shared distinctive word → the same thing; the web-service one wins because it knows the status)."""
    out: list[dict] = []
    for a in snap.get("assignments") or []:
        if a.get("due"):
            out.append({"key": f"assign:{a['id']}", "title": a["name"], "due": a["due"], "course": a["course"],
                        "status": a.get("status") or "unknown", "kind": "assignment", "grade": a.get("grade"),
                        "feedback": a.get("feedback", "")})
    for q in snap.get("quizzes") or []:
        if q.get("closes"):
            st = "attempted" if q.get("attempted") else ("not attempted" if q.get("attempted") is False else "unknown")
            out.append({"key": f"quiz:{q['id']}", "title": q["name"], "due": q["closes"], "course": q["course"],
                        "status": st, "kind": "quiz", "best": q.get("best"), "max": q.get("max")})
    for e in snap.get("events") or []:
        if e.get("kind") == "event" or not e.get("start"):
            continue
        day = (_local(e["start"], tz) or datetime.min).date()
        w = words(e["title"])
        same = [d for d in out if (not d["course"] or not e.get("course") or d["course"] == e.get("course"))
                and (_local(d["due"], tz) or datetime.min).date() == day and w & words(d["title"])]
        if same:
            continue
        title = re.sub(r"\s+(?:is due|closes|opens)$", "", e["title"], flags=re.I)
        out.append({"key": f"ics:{e.get('uid') or e['title']}", "title": title, "due": e["start"],
                    "course": e.get("course", ""), "status": "unknown", "kind": e.get("kind", "event")})
    return out


def _status_words(d: dict) -> str:
    return {"submitted": "submitted", "not submitted": "not submitted yet", "draft (not submitted)":
            "draft saved, not submitted yet", "attempted": "attempted", "not attempted": "not attempted yet"
            }.get(d["status"], "")


def _timeline(store: TimelineStore, deadlines: list[dict], snap: dict, now: datetime) -> tuple[int, int]:
    """Moodle deadlines + announcements → timeline items (due dates in LOCAL time, so 'due today' is the user's
    today). Returns (new, updated)."""
    conn = store.conn
    new = updated = 0
    seen = set()
    for d in deadlines:
        key = f"moodle:{d['key']}"
        seen.add(key)
        st = _status_words(d)
        summary = f"{d['title']}" + (f", {st}" if st else "")
        done = d["status"] in ("submitted", "attempted")
        due = (_local(d["due"], now.tzinfo) or now).isoformat() if d["due"] else ""
        ref = {"trusted": True, "status": d["status"], "course": d["course"], "kind": d["kind"]}
        row = conn.execute("SELECT id, summary, due, done FROM timeline_item WHERE source = ? AND ref_key = ?",
                           (SOURCE, key)).fetchone()
        if row:
            if (row["summary"], row["due"], bool(row["done"])) != (summary, due, done):
                updated += 1
            with conn:
                conn.execute("UPDATE timeline_item SET summary = ?, due = ?, done = ?, ref = ?, thread_name = ? "
                             "WHERE id = ?", (summary, due, int(done), json.dumps(ref), d["course"], row["id"]))
        else:
            new += store.add([Item(source=SOURCE, ref_key=key, at=now.isoformat(), type="deadline", summary=summary,
                                   thread_name=d["course"] or "Moodle", due=due, ref=ref, done=done,
                                   confidence=1.0)])
    for a in snap.get("announcements") or []:
        text = f"{a['title']}: {a.get('text', '')}"
        flagged = bool(detect_injection(text))
        summary = ("(suspicious instructions in this announcement, not followed) " if flagged else "") + \
            f"{a.get('by') or 'Moodle'}: {a['title']}" + (f": {a['text'][:120]}" if a.get("text") else "")
        key = f"moodle:news:{a['course']}:{a['title'][:60]}:{a.get('at', '')[:10]}"
        # judged like chat candidates (stage 2, when idle): a real change for the user, or routine noise?
        new += store.add([Item(source=SOURCE, ref_key=key, at=a.get("at") or now.isoformat(), type="announcement",
                               summary=summary, thread_name=a["course"] or "Moodle", people=[a.get("by", "")],
                               flagged=flagged, ambiguous=not flagged, ref={"trusted": True, "course": a["course"]},
                               confidence=0.0 if flagged else 0.8)])
    gone = [r["id"] for r in conn.execute("SELECT id, ref_key FROM timeline_item WHERE source = ? AND type = "
                                          "'deadline'", (SOURCE,)).fetchall() if r["ref_key"] not in seen]
    store.delete(gone)  # removed from Moodle
    return new, updated


def hide_duplicates(store: TimelineStore, now: datetime) -> int:
    """The same deadline found in email / WhatsApp as on Moodle → hidden there (confidence 0, `dup_of`)."""
    tz = now.tzinfo
    moodle = [(r["id"], r["due"], words(r["summary"]), r["thread_name"])  # the title's words (not just the course)
              for r in store.conn.execute("SELECT * FROM timeline_item WHERE source = ? AND type = 'deadline' AND "
                                          "due IS NOT NULL", (SOURCE,)).fetchall()]
    hidden = 0
    for r in store.conn.execute("SELECT * FROM timeline_item WHERE source IN ('email', 'whatsapp') AND type = "
                                "'deadline' AND due IS NOT NULL AND confidence > 0").fetchall():
        day = (_local(r["due"], tz) or datetime.min).date()
        w = words(f"{r['summary']} {r['thread_name'] or ''}")
        for mid, mdue, mw, course in moodle:
            if (_local(mdue, tz) or datetime.min).date() == day and (w & mw):
                ref = json.loads(r["ref"] or "{}")
                ref["dup_of"] = mid
                with store.conn:
                    store.conn.execute("UPDATE timeline_item SET confidence = 0, ref = ? WHERE id = ?",
                                       (json.dumps(ref), r["id"]))
                hidden += 1
                break
    return hidden


def remember_slow(store: TimelineStore, slow: list[dict]) -> None:
    """Slow web-service calls (function + seconds, no content) for `robin moodle check`: the last 30."""
    if not slow:
        return
    try:
        old = json.loads(store.meta("moodle.slow", "[]"))
    except ValueError:
        old = []
    store.set_meta("moodle.slow", json.dumps((old + slow)[-30:]))


def save_contents(db, res: dict, now: datetime, college_domains: tuple[str, ...] = ()) -> dict:
    """One course's HEAVY part (from the mirror's pass): sections count, teachers / TAs (→ people store), outline
    facts, attendance. Returns counts only."""
    from core.mail.people import PeopleBook

    code = res.get("course") or ""
    conn = db.conn
    row = conn.execute("SELECT id, data FROM course WHERE code = ? AND source = ?", (code, SOURCE)).fetchone()
    if row is None:
        return {}
    data = json.loads(row["data"] or "{}")
    data["sections"] = sum(len(c.get("sections") or []) for c in res.get("contents") or [])
    if "people" not in (res.get("incomplete") or []):
        data["staff"] = [{"name": p["name"], "email": p.get("email", ""),
                          "role": "TA" if p["role"] == "Non-editing teacher" else "professor"}
                         for p in res.get("people") or []]
    for o in res.get("outlines") or []:
        data.update({"outline_file": o.get("file", ""), "outline_text": o["text"][:12000], **outline_facts(o["text"])})
    with conn:
        conn.execute("UPDATE course SET data = ?, updated_at = datetime('now', 'localtime') WHERE id = ?",
                     (json.dumps(data), row["id"]))
        if "attendance" not in (res.get("incomplete") or []):
            conn.execute("DELETE FROM attendance WHERE source = ? AND course_id = ?", (SOURCE, row["id"]))
            for a in res.get("attendance") or []:
                for sess in a.get("sessions") or []:
                    conn.execute("INSERT INTO attendance (course_id, date, status, data, source) VALUES (?, ?, ?, ?, "
                                 "?)", (row["id"], sess["date"], sess["status"], json.dumps({"course": code}), SOURCE))
    with_email = [p for p in res.get("people") or [] if p.get("email")]
    if with_email:
        PeopleBook(db, tuple(college_domains)).moodle_sync(with_email)
    st = TimelineStore(db)
    remember_slow(st, res.get("slow") or [])
    if res.get("failed"):  # per-course failures join the list `robin moodle check` shows
        try:
            old = json.loads(st.meta("moodle.failed", "[]"))
        except ValueError:
            old = []
        st.set_meta("moodle.failed", json.dumps((old + [f for f in res["failed"] if f not in old])[-50:]))
    return {"sections": data["sections"], "people": len(res.get("people") or [])}
