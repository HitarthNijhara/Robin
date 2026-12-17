"""What the Moodle module does, READ-ONLY: one gentle snapshot of the user's Moodle + file downloads.

Route a (if set up): the calendar export (.ics) → every assignment / quiz / event deadline.
Route b (the mobile-app token): official web-service READ functions only (moodle_ws.READ_FUNCTIONS) →
  every course (current AND past, flagged, never hidden), its sections and modules (resources, folders, pages, labels,
  books, URLs) with file lists, assignments + briefs + brief attachments + my submission status / grade / feedback,
  quizzes + my best grade, grade items (weights, feedback), attendance (if open to students), forums (announcements +
  discussions + posts), teachers / TAs only (students are dropped at once), course outline PDFs.
Downloads (`download`): only through webservice/pluginfile.php with the token in the POST body, into Robin's data
folder (moodle/files/<course>/<section>/<file>), never larger than the limit.

Two speeds, so nothing ever runs into the 60-second call limit:
- `snapshot(budget_s)`: the QUICK part, inside a time budget: courses, assignments + my status (nearest first),
  quizzes, grades, announcements (news discussions). Whatever didn't fit is listed in "incomplete" (the core keeps
  the previous values for it and carries on in the background).
- `contents(courseid)`: the HEAVY part, one course per call: sections + modules + page/label/book/URL texts, assignment
  briefs + attachments, attendance, teachers / TAs, the outline PDF, forum discussions + posts. The mirror plans
  course by course with it (resumable).
Gentle: ≤ ~2 requests a second, a 30 s timeout per request, exponential backoff, stop on auth errors. Failures and slow
calls are recorded as {function, error code / seconds} (no content). Course text is OUTSIDE content.
"""

import html
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from moodle_ws import MoodleError, Throttle, WsClient, fetch_bytes, fetch_text, parse_ics

MAX_COURSES = 30
MAX_STATUS = 60  # submission-status calls per snapshot (current + recent assignments)
MAX_QUIZ_CALLS = 20
MAX_DISCUSSIONS = 5  # per forum
MAX_POSTS = 20  # per discussion
OUTLINE = re.compile(r"outline|syllabus|course (?:plan|handout|information|info|policy)|handout|course document",
                     re.I)
ROLE_NAMES = {"editingteacher": "Teacher", "teacher": "Non-editing teacher", "manager": "Manager"}
STATUS_WORD = {"P": "present", "A": "absent", "L": "late", "E": "excused"}


def _iso(ts) -> str:
    try:
        return datetime.fromtimestamp(int(ts), timezone.utc).isoformat() if ts else ""
    except (TypeError, ValueError, OSError):
        return ""


def _plain(text: str, n: int = 500) -> str:
    t = re.sub(r"<(?:br|/p|/li|/h\d|/div)[^>]*>", "\n", text or "", flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = "\n".join(" ".join(line.split()) for line in t.splitlines())
    t = re.sub(r"\n{2,}", "\n", t).strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def pdf_text(data: bytes) -> str:
    """Text of a PDF, read on the Mac with Apple's PDFKit. '' if it can't be read."""
    try:
        from Foundation import NSData
        from Quartz import PDFDocument

        doc = PDFDocument.alloc().initWithData_(NSData.dataWithBytes_length_(data, len(data)))
        if doc is None:
            return ""
        return "\n".join(str(doc.pageAtIndex_(i).string() or "") for i in range(min(doc.pageCount(), 30)))
    except Exception:
        return ""


def _file(f: dict) -> dict:
    return {"filename": f.get("filename", ""), "fileurl": f.get("fileurl", ""), "filesize": int(f.get("filesize") or 0),
            "timemodified": int(f.get("timemodified") or 0), "mimetype": f.get("mimetype", ""),
            "filepath": f.get("filepath", "/")}


class MoodleOps:
    def __init__(self, base_url: str, token: str | None, cal_url: str | None, http: httpx.Client,
                 cache_dir: Path | None = None, pause: float | None = None, tz: str = "Asia/Kolkata",
                 files_dir: Path | None = None, sleep=time.sleep, clock=time.monotonic):
        self.base = (base_url or "").rstrip("/")
        self.token = token or ""
        self.cal_url = cal_url or ""
        self.http = http
        self.cache_dir = cache_dir
        self.files_dir = files_dir
        self.tz = ZoneInfo(tz)
        self.clock = clock
        self.throttle = Throttle(0.5 if pause is None else pause, sleep=sleep, clock=clock)
        self.ws = WsClient(self.base, self.token, http, throttle=self.throttle) if self.base and self.token else None

    # ------------------------------------------------------------------ status (doctor / setup)
    def status(self) -> dict:
        out = {"url": bool(self.base), "calendar": "not set", "token": "not set"}
        if self.cal_url:
            try:
                n = len(parse_ics(fetch_text(self.http, self.cal_url)))
                out["calendar"], out["events"] = "ok", n
            except Exception as e:
                out["calendar"] = f"failed ({type(e).__name__})"
        if self.ws is not None:
            try:
                info = self.ws.call("core_webservice_get_site_info")
                out["token"], out["functions"] = "valid", len(info.get("functions") or [])
            except MoodleError as e:
                out["token"] = "expired" if e.kind == "expired" else f"failed ({e.kind})"
        return out

    # ------------------------------------------------------------------ the snapshot
    def snapshot(self, budget_s: float = 40) -> dict:
        """The QUICK part (see the module docstring), never longer than `budget_s` (+ one request)."""
        now = datetime.now(timezone.utc)
        self._deadline = self.clock() + budget_s
        out = {"mode": "none", "fetched_at": now.isoformat(), "courses": [], "events": [], "assignments": [],
               "quizzes": [], "grades": [], "grades_for": [], "announcements": [], "incomplete": [], "notes": [],
               "failed": [], "slow": [], "token_state": "not set" if self.ws is None else "unknown", "calls": 0}
        if self.cal_url:
            try:
                out["events"] = parse_ics(fetch_text(self.http, self.cal_url))
                out["mode"] = "calendar"
            except Exception as e:
                out["notes"].append(f"calendar export not read ({type(e).__name__})")
        if self.ws is not None:
            try:
                self._quick(out, now)
                out["mode"] = "token"
                out["token_state"] = "valid"
            except MoodleError as e:
                out["token_state"] = "expired" if e.kind == "expired" else e.kind
                out["notes"].append("the Moodle app token " + ("has expired: run  uv run robin setup moodle --catch"
                                                               if e.kind == "expired" else f"didn't work ({e.kind})"))
            out["calls"] = len(self.ws.calls)
            out["failed"] = self.ws.failed[-50:]
            out["slow"] = self.ws.slow[-50:]
        return out

    def _left(self) -> float:
        return getattr(self, "_deadline", float("inf")) - self.clock()

    def _site(self, out: dict) -> tuple[set, int]:
        info = self.ws.call("core_webservice_get_site_info")
        allowed = {f.get("name") for f in info.get("functions") or []}
        out["site"] = {"userid": info.get("userid"), "functions": len(allowed), "name": info.get("sitename", "")}
        return allowed, info.get("userid")

    def _course_list(self, out: dict, allowed: set, uid, now: datetime) -> None:
        courses = (self._try(out, allowed, "core_enrol_get_users_courses", userid=uid) or [])[:MAX_COURSES]
        for c in courses:
            end = int(c.get("enddate") or 0)
            out["courses"].append({"id": c["id"], "code": c.get("shortname", ""), "name": c.get("fullname", ""),
                                   "idnumber": c.get("idnumber", ""), "start": _iso(c.get("startdate")),
                                   "end": _iso(end), "past": bool(end) and end < now.timestamp() - 14 * 86400})

    def courses(self) -> dict:
        """Just the course list (for the mirror when no sync has run yet)."""
        out = {"courses": [], "notes": [], "failed": [], "slow": []}
        if self.ws is None:
            out["notes"].append("no Moodle token")
            return out
        allowed, uid = self._site(out)
        self._course_list(out, allowed, uid, datetime.now(timezone.utc))
        out["failed"], out["slow"] = self.ws.failed[-50:], self.ws.slow[-50:]
        return out

    def _quick(self, out: dict, now: datetime) -> None:
        allowed, uid = self._site(out)
        self._course_list(out, allowed, uid, now)
        code = {c["id"]: c["code"] for c in out["courses"]}
        current = [c["id"] for c in out["courses"] if not c["past"]] or list(code)
        if not code:
            return
        for name, step in (("assignments", lambda: self._assignments(out, allowed, list(code), code, now)),
                           ("grades", lambda: self._grades(out, allowed, current + [i for i in code if i not in current],
                                                           code, uid)),
                           ("quizzes", lambda: self._quizzes(out, allowed, list(code), code)),
                           ("announcements", lambda: self._news(out, allowed, list(code), code))):
            if self._left() <= 0:
                out["incomplete"].append(name)
                continue
            step()

    def _grades(self, out, allowed, ids, code, uid) -> None:
        for cid in ids:
            if self._left() <= 0:
                out["incomplete"].append("grades")
                return
            g = self._try(out, allowed, "gradereport_user_get_grade_items", courseid=cid, userid=uid)
            if g is None:
                continue
            out["grades_for"].append(code[cid])
            for ug in g.get("usergrades") or []:
                for it in ug.get("gradeitems") or []:
                    if it.get("graderaw") is None:
                        continue
                    total = it.get("itemtype") == "course"
                    out["grades"].append({"course": code[cid], "item": "Course total" if total else
                                          (it.get("itemname") or "Item"), "score": it.get("graderaw"),
                                          "max": it.get("grademax"), "total": total,
                                          "weight": it.get("weightformatted", ""),
                                          "feedback": _plain(it.get("feedback") or "", 400)})

    def _news(self, out, allowed, ids, code) -> None:
        forums = self._try(out, allowed, "mod_forum_get_forums_by_courses", courseids=ids) or []
        for f in [x for x in forums if x.get("type") == "news"]:
            if self._left() <= 0:
                out["incomplete"].append("announcements")
                return
            d = self._try(out, allowed, "mod_forum_get_forum_discussions", forumid=f["id"], sortorder=1, page=0,
                          perpage=MAX_DISCUSSIONS) or {}
            for x in (d.get("discussions") or [])[:MAX_DISCUSSIONS]:
                out["announcements"].append({"course": code.get(f.get("course"), ""), "title": x.get("name", ""),
                                             "text": _plain(x.get("message", ""), 600),
                                             "by": x.get("userfullname", ""), "at": _iso(x.get("timemodified"))})

    # ------------------------------------------------------------------ the heavy part: one course per call
    def contents(self, courseid: int, budget_s: float = 45) -> dict:
        """Everything heavy for ONE course (see the module docstring). Partial if the budget runs out."""
        self._deadline = self.clock() + budget_s
        out = {"course": "", "id": courseid, "contents": [], "assignments": [], "attendance": [], "people": [],
               "outlines": [], "forums": [], "announcements": [], "notes": [], "failed": [], "slow": [],
               "incomplete": [], "token_state": "valid"}
        if self.ws is None:
            out["notes"].append("no Moodle token")
            out["token_state"] = "not set"
            return out
        try:
            allowed, uid = self._site(out)
            got = self._try(out, allowed, "core_course_get_courses_by_field", field="id", value=courseid) or {}
            info = (got.get("courses") or [{}])[0]
            code = info.get("shortname") or str(courseid)
            out["course"] = code
            now = datetime.now(timezone.utc)
            a = self._try(out, allowed, "mod_assign_get_assignments", courseids=[courseid]) or {}
            for c in a.get("courses") or []:
                for x in c.get("assignments") or []:
                    out["assignments"].append({"id": x["id"], "course": code, "name": x.get("name", ""),
                                               "due": _iso(x.get("duedate")), "intro": _plain(x.get("intro") or "",
                                                                                              3000),
                                               "files": [_file(f) for f in x.get("introattachments") or []]})
            texts = self._by_courses(out, allowed, [courseid])
            contents = self._try(out, allowed, "core_course_get_contents", courseid=courseid) or []
            mods = [m for s in contents for m in s.get("modules") or []]
            out["contents"].append(self._sections(code, contents, texts))
            for name, step in (("attendance", lambda: self._attendance(
                                    out, allowed, code, uid, [m for m in mods if m.get("modname") == "attendance"])),
                               ("outline", lambda: self._outline(out, code, mods)),
                               ("people", lambda: self._people(out, allowed, courseid, code, info)),
                               ("forums", lambda: self._forums(out, allowed, [courseid], {courseid: code}))):
                if self._left() <= 0:
                    out["incomplete"].append(name)
                    continue
                step()
            del now
        except MoodleError as e:
            out["token_state"] = "expired" if e.kind == "expired" else e.kind
            out["notes"].append(f"stopped: {e.kind}")
        out["failed"], out["slow"] = self.ws.failed[-50:], self.ws.slow[-50:]
        return out

    def _try(self, out: dict, allowed: set[str], fn: str, **params):
        if fn not in allowed:
            if not any(n.startswith(f"{fn} isn't open") for n in out["notes"]):
                out["notes"].append(f"{fn} isn't open to students on this Moodle")
            return None
        try:
            return self.ws.call(fn, **params)
        except MoodleError as e:
            if e.kind == "expired":
                raise
            out["notes"].append(f"{fn}: {e.kind}")
            return None

    def _assignments(self, out, allowed, ids, code, now) -> None:
        got = self._try(out, allowed, "mod_assign_get_assignments", courseids=ids) or {}
        window = (now - timedelta(days=120)).timestamp(), (now + timedelta(days=90)).timestamp()
        items = []
        for c in got.get("courses") or []:
            for a in c.get("assignments") or []:
                items.append((int(a.get("duedate") or 0), c["id"], a))
        # my status: the nearest deadlines first (upcoming before past), only while the budget lasts
        order = sorted((x for x in items if x[0] and window[0] <= x[0] <= window[1]),
                       key=lambda x: (x[0] < now.timestamp(), abs(x[0] - now.timestamp())))
        check = {id(x[2]) for x in order[:MAX_STATUS]}
        for due, cid, a in items:
            item = {"id": a["id"], "cmid": a.get("cmid"), "course": code.get(cid, ""), "name": a.get("name", ""),
                    "due": _iso(due), "status": "unknown", "kind": "assignment", "grade": None, "feedback": ""}
            out["assignments"].append(item)
        by_id = {x["id"]: x for x in out["assignments"]}
        for due, cid, a in order:
            if id(a) not in check:
                continue
            if self._left() <= 0:
                out["incomplete"].append("submission status")
                return
            s = self._try(out, allowed, "mod_assign_get_submission_status", assignid=a["id"]) or {}
            item = by_id[a["id"]]
            st = ((s.get("lastattempt") or {}).get("submission") or {}).get("status", "")
            item["status"] = {"submitted": "submitted", "draft": "draft (not submitted)", "new": "not submitted",
                              "reopened": "reopened"}.get(st, st or "unknown")
            fb = s.get("feedback") or {}
            item["grade"] = (fb.get("grade") or {}).get("grade") or fb.get("gradefordisplay")
            for plugin in fb.get("plugins") or []:
                for f in plugin.get("editorfields") or []:
                    if f.get("text"):
                        item["feedback"] = _plain(f["text"], 800)

    def _quizzes(self, out, allowed, ids, code) -> None:
        q = self._try(out, allowed, "mod_quiz_get_quizzes_by_courses", courseids=ids) or {}
        for n, z in enumerate(q.get("quizzes") or []):
            item = {"id": z["id"], "course": code.get(z.get("course"), ""), "name": z.get("name", ""),
                    "closes": _iso(z.get("timeclose")), "attempted": None, "best": None, "max": z.get("grade")}
            if n < MAX_QUIZ_CALLS and self._left() > 0:
                att = self._try(out, allowed, "mod_quiz_get_user_attempts", quizid=z["id"], status="all")
                if att is not None:
                    item["attempted"] = bool(att.get("attempts"))
                if item["attempted"]:
                    best = self._try(out, allowed, "mod_quiz_get_user_best_grade", quizid=z["id"]) or {}
                    if best.get("hasgrade"):
                        item["best"] = best.get("grade")
            out["quizzes"].append(item)

    def _by_courses(self, out, allowed, ids) -> dict:
        """Pages / books / URLs / labels text by course module id (one call each, for every course at once)."""
        texts: dict[int, str] = {}
        for fn, key, field in (("mod_page_get_pages_by_courses", "pages", "content"),
                               ("mod_label_get_labels_by_courses", "labels", "intro"),
                               ("mod_book_get_books_by_courses", "books", "intro"),
                               ("mod_url_get_urls_by_courses", "urls", "externalurl"),
                               ("mod_resource_get_resources_by_courses", "resources", "intro"),
                               ("mod_folder_get_folders_by_courses", "folders", "intro")):
            got = self._try(out, allowed, fn, courseids=ids) or {}
            for x in got.get(key) or []:
                cm = x.get("coursemodule")
                val = x.get(field) or ""
                if cm and val:
                    texts[int(cm)] = val if field == "externalurl" else _plain(val, 20000)
        return texts

    def _sections(self, course: str, contents: list, texts: dict) -> dict:
        sections = []
        for s in contents:
            mods = []
            for m in s.get("modules") or []:
                if m.get("modname") in ("attendance", "forum"):
                    continue
                mod = {"id": m.get("id"), "type": m.get("modname", ""), "name": m.get("name", ""),
                       "text": texts.get(int(m.get("id") or 0), "") or _plain(m.get("description") or "", 4000),
                       "files": [_file(f) for f in m.get("contents") or [] if f.get("type", "file") == "file"]}
                if mod["type"] == "url":
                    mod["files"] = []
                    mod["url"] = texts.get(int(m.get("id") or 0), "") or next(
                        (f.get("fileurl", "") for f in m.get("contents") or [] if f.get("type") == "url"), "")
                mods.append(mod)
            sections.append({"name": s.get("name") or f"Section {s.get('section', '')}".strip(),
                             "summary": _plain(s.get("summary") or "", 1000), "modules": mods})
        return {"course": course, "sections": sections}

    def _forums(self, out, allowed, ids, code) -> None:
        forums = self._try(out, allowed, "mod_forum_get_forums_by_courses", courseids=ids) or []
        for f in forums:
            d = self._try(out, allowed, "mod_forum_get_forum_discussions", forumid=f["id"], sortorder=1, page=0,
                          perpage=MAX_DISCUSSIONS) or {}
            course = code.get(f.get("course"), "")
            for x in (d.get("discussions") or [])[:MAX_DISCUSSIONS]:
                posts = []
                if (x.get("discussion") or x.get("id")) and self._left() > 0:
                    p = self._try(out, allowed, "mod_forum_get_discussion_posts",
                                  discussionid=x.get("discussion") or x.get("id")) or {}
                    for post in (p.get("posts") or [])[:MAX_POSTS]:
                        posts.append({"by": (post.get("author") or {}).get("fullname", ""),
                                      "at": _iso(post.get("timecreated")),
                                      "text": _plain(post.get("message", ""), 1500)})
                out["forums"].append({"course": course, "forum": f.get("name", ""), "news": f.get("type") == "news",
                                      "title": x.get("name", ""), "at": _iso(x.get("timemodified")), "posts": posts})

    def _attendance(self, out, allowed, course, uid, mods) -> None:
        for m in mods[:1]:
            sessions = self._try(out, allowed, "mod_attendance_get_sessions", attendanceid=m.get("instance"))
            if not sessions:
                continue
            counts = {"present": 0, "absent": 0, "late": 0, "excused": 0}
            log = []
            for s in sessions:
                st = {x["id"]: x.get("acronym", "") for x in s.get("statuses") or []}
                mine = [x for x in s.get("attendance_log") or [] if x.get("studentid") == uid]
                if not mine:
                    continue
                word = STATUS_WORD.get(st.get(mine[0].get("statusid"), ""), "")
                if word:
                    counts[word] += 1
                    log.append({"date": _iso(s.get("sessdate"))[:10], "status": word})
            if log:
                out["attendance"].append({"course": course, **counts, "total": len(log), "sessions": log})

    def _outline(self, out, course, mods) -> None:
        for m in mods:
            for f in m.get("contents") or []:
                name = f"{m.get('name', '')} {f.get('filename', '')}"
                if f.get("mimetype") != "application/pdf" or not OUTLINE.search(name) or not f.get("fileurl"):
                    continue
                cached = None
                if self.cache_dir is not None:  # Robin's own cache (private data folder), read locally
                    d = self.cache_dir / re.sub(r"[^\w-]", "_", course)
                    cached = d / re.sub(r"[^\w.-]", "_", f.get("filename", "outline.pdf"))
                tm, size = int(f.get("timemodified") or 0), int(f.get("filesize") or 0)
                if cached is not None and cached.exists() and int(cached.stat().st_mtime) == tm and \
                        cached.stat().st_size == size:
                    data = cached.read_bytes()  # unchanged on Moodle: never downloaded twice
                else:
                    try:
                        data = self.ws.download(f["fileurl"], 15 * 2**20)
                    except MoodleError as e:
                        if e.kind == "expired":
                            raise
                        out["notes"].append(f"outline for {course} not downloaded ({e.kind})")
                        return
                    if cached is not None:
                        cached.parent.mkdir(parents=True, exist_ok=True)
                        cached.write_bytes(data)
                        if tm:
                            import os

                            os.utime(cached, (tm, tm))
                text = pdf_text(data)
                if text.strip():
                    out["outlines"].append({"course": course, "file": f.get("filename", ""), "text": text[:12000]})
                return

    def _people(self, out, allowed, cid, course, info=None) -> None:
        users = None
        if "core_enrol_get_enrolled_users" in allowed:
            try:
                users = self.ws.call("core_enrol_get_enrolled_users", courseid=cid)
            except MoodleError as e:
                if e.kind == "expired":
                    raise
                users = None
        if isinstance(users, list):
            for u in users:  # teachers / TAs only; students are never kept
                for r in u.get("roles") or []:
                    name = ROLE_NAMES.get(r.get("shortname", ""))
                    if name in ("Teacher", "Non-editing teacher"):
                        out["people"].append({"course": course, "name": u.get("fullname", ""),
                                              "email": u.get("email", ""), "role": name})
            return
        for c in [info] if info else []:  # course contacts are teachers
            for p in c.get("contacts") or []:
                out["people"].append({"course": course, "name": p.get("fullname", ""), "email": "",
                                      "role": "Teacher"})

    # ------------------------------------------------------------------ downloads (the mirror)
    def download(self, files: list[dict], max_mb: float = 50, budget_s: float = 60) -> dict:
        """[{"fileurl", "dest"}] → each written to files_dir/dest (a relative path chosen by Robin, sanitised again
        here). Stops at the time budget or on an auth error. Returns statuses only (never file content)."""
        if self.ws is None or self.files_dir is None:
            return {"results": [], "stopped": "no token"}
        root = self.files_dir.resolve()
        start, results, stopped = time.monotonic(), [], ""
        for f in files:
            if time.monotonic() - start > budget_s:
                stopped = "time"
                break
            rel = Path(*[re.sub(r"[^\w .()+-]", "_", part)[:120] or "_" for part in Path(f["dest"]).parts
                         if part not in ("..", "/", "")])
            dest = (root / rel).resolve()
            if root not in dest.parents:
                results.append({"dest": f["dest"], "status": "failed", "why": "bad path"})
                continue
            try:
                data = self.ws.download(f["fileurl"], int(max_mb * 2**20))
            except MoodleError as e:
                if e.kind == "expired":
                    stopped = "auth"
                    results.append({"dest": f["dest"], "status": "failed", "why": "token expired"})
                    break
                results.append({"dest": f["dest"], "status": "skipped" if e.kind == "too_big" else "failed",
                                "why": e.kind})
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            results.append({"dest": f["dest"], "status": "downloaded", "path": str(dest), "bytes": len(data)})
        return {"results": results, "stopped": stopped}
