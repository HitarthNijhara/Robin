"""A FAKE Moodle server for tests and benchmarks: the web-service REST endpoint, the calendar export (.ics) and course
files, answered from fixtures/moodle/ (ws.json + calendar.ics, times relative to "now"). Plugged into httpx as a
MockTransport, so nothing ever leaves the Mac. Never a real Moodle.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

import httpx

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "moodle"
BASE = "https://lms.example.edu"
CAL_PATH = "/calendar/export_execute.php"
CAL_URL = f"{BASE}{CAL_PATH}?userid=501&authtoken=fake-cal-0000&preset_what=all&preset_time=recentupcoming"
STATUS = [{"id": 1, "acronym": "P", "description": "Present"}, {"id": 2, "acronym": "A", "description": "Absent"},
          {"id": 3, "acronym": "L", "description": "Late"}, {"id": 4, "acronym": "E", "description": "Excused"}]


def make_pdf(pages) -> bytes:
    """A tiny valid PDF (Helvetica). `pages`: a list of lines (one page) or a list of pages (lists of lines)."""
    if pages and isinstance(pages[0], str):
        pages = [pages]

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    n = len(pages)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [" + " ".join(f"{3 + 2 * i} 0 R" for i in range(n)) + f"] /Count {n} >>"]
    font = 3 + 2 * n
    for i, lines in enumerate(pages):
        text = "BT /F1 11 Tf 50 750 Td 16 TL " + " ".join(f"({esc(x)}) Tj T*" for x in lines) + " ET"
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R "
                    f"/Resources << /Font << /F1 {font} 0 R >> >> >>")
        objs.append(f"<< /Length {len(text.encode('latin-1'))} >>\nstream\n{text}\nendstream")
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{off:010d} 00000 n \n" for off in offsets).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def _zip(parts: dict[str, str]) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return buf.getvalue()


def make_file(spec: dict) -> bytes:
    """FAKE file bytes in each format Robin reads (enough structure for its text extractors)."""
    from xml.sax.saxutils import escape as x

    name = spec["filename"].lower()
    if name.endswith(".pdf"):
        return make_pdf(spec.get("pages") or [["(empty)"]])
    if name.endswith(".pptx"):
        return _zip({f"ppt/slides/slide{i}.xml": f"<p:sld><a:t>{x(t)}</a:t></p:sld>"
                     for i, t in enumerate(spec.get("slides") or [], 1)})
    if name.endswith(".docx"):
        return _zip({"word/document.xml": "<w:document><w:body>" + "".join(
            f"<w:p><w:r><w:t>{x(t)}</w:t></w:r></w:p>" for t in spec.get("paras") or []) + "</w:body></w:document>"})
    if name.endswith(".xlsx"):
        strings, rows = [], []
        for r in spec.get("cells") or []:
            cells = []
            for v in r:
                strings.append(v)
                cells.append(f'<c t="s"><v>{len(strings) - 1}</v></c>')
            rows.append("<row>" + "".join(cells) + "</row>")
        return _zip({"xl/sharedStrings.xml": "<sst>" + "".join(f"<si><t>{x(v)}</t></si>" for v in strings) + "</sst>",
                     "xl/worksheets/sheet1.xml": "<worksheet><sheetData>" + "".join(rows) + "</sheetData></worksheet>"})
    if name.endswith(".ipynb"):
        return json.dumps({"cells": [{"cell_type": t, "source": [src]} for t, src in spec.get("cells") or []],
                           "nbformat": 4}).encode()
    if name.endswith((".png", ".jpg", ".jpeg")):
        return b"\x89PNG fake image " + name.encode()
    if name.endswith((".html", ".htm")):
        return (spec.get("html") or "").encode()
    return (spec.get("text") or name).encode()


class FakeClock:
    """Time for slow-server tests: requests advance it, sleeping advances it (no real waiting)."""

    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += max(0.0, s)


class FakeMoodle:
    def __init__(self, now: datetime | None = None, fixtures: Path = FIXTURES, tz: str = "Asia/Kolkata",
                 token: str | None = None, cal_url: str = CAL_URL, clock: FakeClock | None = None,
                 delays: dict | None = None):
        self.tz = ZoneInfo(tz)
        self.now = (now or datetime.now(self.tz)).astimezone(self.tz)
        self.data = json.loads((fixtures / "ws.json").read_text(encoding="utf-8"))
        self.ics_template = (fixtures / "calendar.ics").read_text(encoding="utf-8")
        self.token = token or self.data["token"]
        self.cal_url = cal_url
        self.files: dict[str, tuple[bytes, dict]] = {}  # pluginfile path → (bytes, spec): built from the fixtures
        self.downloads: list[str] = []  # file paths served
        self.status_override: dict[str, int] = {}  # path → HTTP status (to test errors)
        self.calls: list[str] = []  # every wsfunction asked for (to prove nothing but reads ever happens)
        self.requests: list[str] = []  # every URL path asked for
        self.down = False
        self.clock = clock  # with `delays` ({function or "file" or "*": seconds}): a slow server, on a fake clock
        self.delays = delays or {}

    # ------------------------------------------------------------------ relative times
    def when(self, rel: str) -> datetime:
        m = re.fullmatch(r"@(?:now|([+-]\d+)d(?:(\d{1,2}):(\d\d))?)", rel)
        if not m:
            raise ValueError(rel)
        if rel == "@now":
            return self.now
        day = self.now.date() + timedelta(days=int(m.group(1)))
        h, mi = (int(m.group(2)), int(m.group(3))) if m.group(2) else (12, 0)
        return datetime(day.year, day.month, day.day, h, mi, tzinfo=self.tz)

    def ts(self, rel) -> int:
        return int(self.when(rel).timestamp()) if isinstance(rel, str) and rel.startswith("@") else rel

    def ics(self) -> str:
        return re.sub(r"\{(@[^}]+)\}", lambda m: self.when(m.group(1)).astimezone(timezone.utc)
                      .strftime("%Y%m%dT%H%M%SZ"), self.ics_template).replace("\n", "\r\n")

    # ------------------------------------------------------------------ the HTTP side
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.path)
        if self.down:
            raise httpx.ConnectError("fake Moodle is down")
        if request.url.path == CAL_PATH:
            q = parse_qs(request.url.query.decode())
            if q.get("authtoken", [""])[0] != parse_qs(self.cal_url.split("?", 1)[1])["authtoken"][0]:
                return httpx.Response(200, text="Invalid authentication token")
            return httpx.Response(200, text=self.ics(), headers={"Content-Type": "text/calendar"})
        if request.url.path.startswith("/webservice/pluginfile.php/"):
            q = parse_qs(request.url.query.decode())
            form = parse_qs(request.content.decode(errors="ignore")) if request.method == "POST" else {}
            if "token" in q:
                return httpx.Response(400, text="Robin must never put the token in a URL")
            if form.get("token", [""])[0] != self.token:
                return httpx.Response(401, text="invalid token")
            path = request.url.path
            if path in self.status_override:
                return httpx.Response(self.status_override[path], text="error")
            if path not in self.files:
                self._register_files()
            if path not in self.files:
                return httpx.Response(404, text="not found")
            self.downloads.append(path)
            if self.clock is not None:
                self.clock.sleep(self.delays.get("file", self.delays.get("*", 0)))
            return httpx.Response(200, content=self.files[path][0])
        if request.url.path == "/lib/ajax/service-nologin.php":  # the official QR-code login exchange
            body = json.loads(request.content.decode() or "[]")[0]
            ok = body.get("methodname") == "tool_mobile_get_tokens_for_qr_login" and \
                body.get("args", {}).get("qrloginkey") == "fake-qr-key"
            return httpx.Response(200, json=[{"error": False, "data": {"token": self.token, "privatetoken": "x"}}
                                             if ok else {"error": True, "exception": {"errorcode": "invalidkey"}}])
        if request.url.path == "/webservice/rest/server.php":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            fn = form.get("wsfunction", "")
            self.calls.append(fn)
            if self.clock is not None:
                self.clock.sleep(self.delays.get(fn, self.delays.get("*", 0)))
            if form.get("wstoken") != self.token:
                return httpx.Response(200, json={"exception": "moodle_exception", "errorcode": "invalidtoken",
                                                 "message": "Invalid token - token not found"})
            return httpx.Response(200, json=self.ws(fn, form))
        return httpx.Response(404, text="not found")

    # ------------------------------------------------------------------ course contents + files
    def _file_entry(self, ctx: str, spec: dict) -> dict:
        from urllib.parse import quote

        path = f"/webservice/pluginfile.php/{ctx}/content/1{spec.get('filepath', '/')}{quote(spec['filename'])}"
        data = make_file(spec)
        from urllib.parse import unquote

        self.files[unquote(path)] = (data, spec)
        size = int(spec["filesize_mb"] * 2**20) if spec.get("filesize_mb") else len(data)
        mime = {"pdf": "application/pdf", "png": "image/png", "mp4": "video/mp4"}.get(
            spec["filename"].rsplit(".", 1)[-1].lower(), "application/octet-stream")
        return {"type": "file", "filename": spec["filename"], "filepath": spec.get("filepath", "/"), "filesize": size,
                "timemodified": self.ts(spec.get("timemodified", "@-1d")), "mimetype": mime,
                "fileurl": f"{BASE}{path}"}

    def _register_files(self) -> None:
        for cid in self.data.get("sections", {}):
            self.contents(cid)
        for a in self.data["assignments"]:
            for x in a.get("introattachments") or []:
                self._file_entry(f"assign{a['id']}", x)
        for cid, o in self.data["outlines"].items():
            self._outline_entry(cid, o)

    def _outline_entry(self, cid: str, o: dict) -> dict:
        return self._file_entry(f"{cid}/outline", {"filename": o["filename"], "pages": [o["lines"]],
                                                   "timemodified": "@-60d"})

    def contents(self, cid: str) -> list:
        d = self.data
        sections = []
        for n, sec in enumerate(d.get("sections", {}).get(cid, [])):
            mods = []
            for m in sec["modules"]:
                mod = {"id": m["id"], "modname": m["modname"], "name": m["name"],
                       "description": m.get("description", "")}
                if m.get("files"):
                    mod["contents"] = [self._file_entry(f"{cid}/{m['id']}", x) for x in m["files"]]
                if m["modname"] == "url":
                    mod["contents"] = [{"type": "url", "filename": m["name"], "fileurl": m["url"]}]
                mods.append(mod)
            sections.append({"id": n, "section": n, "name": sec["name"], "summary": sec.get("summary", ""),
                             "modules": mods})
        if not sections:
            sections = [{"id": 0, "section": 0, "name": "General", "summary": "", "modules": []}]
        att = d["attendance"].get(cid)
        if att:
            sections[0]["modules"].append({"id": 900 + int(cid), "modname": "attendance",
                                           "instance": att["attendanceid"], "name": "Attendance"})
        o = d["outlines"].get(cid)
        if o:
            sections[0]["modules"].append({"id": 950 + int(cid), "modname": "resource", "name": "Course Outline",
                                           "contents": [self._outline_entry(cid, o)]})
        sections[0]["modules"].append({"id": 990, "modname": "forum", "name": "Announcements"})
        return sections

    def _ids(self, form: dict, key: str) -> list[int]:
        return [int(v) for k, v in form.items() if k.startswith(f"{key}[")]

    def ws(self, fn: str, f: dict):
        d = self.data
        if fn == "core_webservice_get_site_info":
            return d["site_info"]
        if fn == "core_enrol_get_users_courses":
            return [{**c, "startdate": self.ts(c["startdate"]), "enddate": self.ts(c["enddate"]), "visible": 1}
                    for c in d["courses"]]  # past courses too (Robin keeps them, flagged as past)
        if fn == "mod_assign_get_assignments":
            ids = self._ids(f, "courseids")
            return {"courses": [{"id": c, "assignments": [
                {**{k: v for k, v in a.items() if k not in ("course", "introattachments")},
                 "duedate": self.ts(a["duedate"]), "cutoffdate": 0,
                 "introattachments": [self._file_entry(f"assign{a['id']}", x) for x in a.get("introattachments") or []]}
                for a in d["assignments"] if a["course"] == c]} for c in ids], "warnings": []}
        if fn == "mod_assign_get_submission_status":
            aid = str(f.get("assignid"))
            status = d["submission_status"].get(aid, "new")
            out = {"lastattempt": {"submission": {"status": status}, "gradingstatus": "notgraded"}}
            fb = d.get("feedback", {}).get(aid)
            if fb:
                out["feedback"] = {"grade": {"grade": fb["grade"]}, "gradefordisplay": fb["grade"], "plugins": [
                    {"type": "comments", "editorfields": [{"name": "comments", "text": fb["text"]}]}]}
            return out
        if fn == "mod_quiz_get_quizzes_by_courses":
            ids = self._ids(f, "courseids")
            return {"quizzes": [{**q, "timeclose": self.ts(q["timeclose"])} for q in d["quizzes"] if q["course"] in ids]}
        if fn == "mod_quiz_get_user_attempts":
            return {"attempts": d["quiz_attempts"].get(str(f.get("quizid")), [])}
        if fn == "gradereport_user_get_grade_items":
            items = d["grades"].get(str(f.get("courseid")), [])
            return {"usergrades": [{"courseid": int(f.get("courseid", 0)), "gradeitems": [
                {**g, "gradeformatted": f"{g['graderaw']:.2f}",
                 "percentageformatted": f"{100 * g['graderaw'] / g['grademax']:.2f} %"} for g in items]}]}
        if fn == "core_course_get_contents":
            return self.contents(str(f.get("courseid")))
        if fn == "mod_attendance_get_sessions":
            aid = int(f.get("attendanceid", 0))
            spec = next((v["sessions"] for v in d["attendance"].values() if v["attendanceid"] == aid), "")
            seq = []
            for n, letter in re.findall(r"(\d+)([PALE])", spec):
                seq += [letter] * int(n)
            sid = {s["acronym"]: s["id"] for s in STATUS}
            return [{"id": aid * 100 + i, "sessdate": int((self.now - timedelta(days=len(seq) - i)).timestamp()),
                     "statuses": STATUS, "attendance_log": [{"studentid": d["site_info"]["userid"],
                                                             "statusid": sid[x]}]} for i, x in enumerate(seq)]
        if fn == "mod_forum_get_forums_by_courses":
            ids = self._ids(f, "courseids")
            return [x for x in d["forums"] if x["course"] in ids]
        if fn in ("mod_page_get_pages_by_courses", "mod_label_get_labels_by_courses", "mod_book_get_books_by_courses",
                  "mod_url_get_urls_by_courses", "mod_resource_get_resources_by_courses",
                  "mod_folder_get_folders_by_courses"):
            kind = fn.split("_")[1]
            key = {"page": "pages", "label": "labels", "book": "books", "url": "urls", "resource": "resources",
                   "folder": "folders"}[kind]
            field = {"page": "content", "url": "externalurl"}.get(kind, "intro")
            ids = self._ids(f, "courseids")
            out = []
            for cid, secs in d.get("sections", {}).items():
                if int(cid) not in ids:
                    continue
                for sec in secs:
                    for m in sec["modules"]:
                        if m["modname"] == kind:
                            val = m.get("content") or m.get("url") or m.get("description") or ""
                            out.append({"coursemodule": m["id"], "course": int(cid), "name": m["name"], field: val})
            return {key: out, "warnings": []}
        if fn == "mod_forum_get_discussion_posts":
            posts = d.get("posts", {}).get(str(f.get("discussionid")), [])
            return {"posts": [{"subject": x["subject"], "message": x["message"], "author": {"fullname": x["author"]},
                               "timecreated": self.ts(x["timecreated"])} for x in posts]}
        if fn == "mod_quiz_get_user_best_grade":
            g = d.get("quiz_best", {}).get(str(f.get("quizid")))
            return {"hasgrade": g is not None, "grade": g}
        if fn == "core_calendar_get_calendar_events":
            return {"events": [], "warnings": []}
        if fn == "mod_forum_get_forum_discussions":
            return {"discussions": [{**x, "timemodified": self.ts(x["timemodified"])}
                                    for x in d["discussions"].get(str(f.get("forumid")), [])]}
        if fn == "core_enrol_get_enrolled_users":
            p = d["participants"].get(str(f.get("courseid")), [])
            if p == "not_allowed":
                return {"exception": "required_capability_exception", "errorcode": "nopermissions",
                        "message": "Sorry, but you do not currently have permissions to do that."}
            return p
        if fn == "core_course_get_courses_by_field":
            cid = str(f.get("value"))
            c = next((x for x in d["courses"] if str(x["id"]) == cid), {})
            return {"courses": [{"id": int(cid), "shortname": c.get("shortname", ""), "fullname": c.get("fullname", ""),
                                 "contacts": d["contacts"].get(cid, [])}]}
        return {"exception": "invalid_parameter_exception", "errorcode": "invalidrecord",
                "message": f"fake Moodle doesn't know {fn}"}
