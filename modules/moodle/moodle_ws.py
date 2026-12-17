"""Talking to Moodle, READ-ONLY.

- Web service (route b): the official REST endpoint with the user's mobile-app token. ONLY the functions in
  READ_FUNCTIONS can ever be called (anything that saves, submits, uploads, posts, marks or even logs a "view" is
  refused here, before any request). The site says which functions this token may use (core_webservice_get_site_info);
  missing ones are skipped and reported.
- Calendar export (route a): the .ics URL the user pasted in setup. Must be on the user's Moodle host.

Gentle: a short pause between calls, one request at a time, a plain descriptive client name, a 30 s timeout. The
network goes through core.net (the Moodle host only). The token never appears in errors, logs or results.
"""

import re
import time
from datetime import datetime, timezone

import httpx

USER_AGENT = "Robin-Moodle-Reader/1.0 (personal assistant, read-only)"
PAUSE = 0.5  # seconds between ANY two requests: at most ~2 requests a second (tests set 0)
TIMEOUT = 30.0
RETRIES = 3  # on 429 / 5xx / timeouts: wait 1, 2, 4 s (exponential backoff), then give up on that request
SLOW = 5.0  # a call slower than this is recorded (function + seconds, no content) for `robin moodle check`

# Official READ functions only. Nothing here changes anything on Moodle (no submit/save/post/mark/view).
READ_FUNCTIONS = frozenset({
    "core_webservice_get_site_info",
    "core_enrol_get_users_courses",
    "core_course_get_contents",
    "core_course_get_courses_by_field",
    "core_enrol_get_enrolled_users",  # only teacher / TA roles are kept, students are dropped at once
    "core_calendar_get_calendar_events",
    "mod_assign_get_assignments",
    "mod_assign_get_submission_status",
    "mod_quiz_get_quizzes_by_courses",
    "mod_quiz_get_user_attempts",
    "mod_quiz_get_user_best_grade",
    "gradereport_user_get_grade_items",
    "mod_attendance_get_sessions",
    "mod_forum_get_forums_by_courses",
    "mod_forum_get_forum_discussions",
    "mod_forum_get_discussion_posts",
    "mod_page_get_pages_by_courses",
    "mod_book_get_books_by_courses",
    "mod_resource_get_resources_by_courses",
    "mod_url_get_urls_by_courses",
    "mod_folder_get_folders_by_courses",
    "mod_label_get_labels_by_courses",
})
assert all("_get_" in f for f in READ_FUNCTIONS)  # only "get" functions, ever
FILE_PATH = "/webservice/pluginfile.php/"  # the only download path (files are fetched, never sent)


class Throttle:
    """One shared pace for every request (web service + downloads) + exponential backoff."""

    def __init__(self, pause: float = PAUSE, sleep=time.sleep, clock=time.monotonic):
        self.pause, self.sleep, self.clock = pause, sleep, clock
        self.last = None

    def wait(self) -> None:
        if self.pause and self.last is not None:
            left = self.pause - (self.clock() - self.last)
            if left > 0:
                self.sleep(left)
        self.last = self.clock()

    def backoff(self, attempt: int) -> None:
        if self.pause:
            self.sleep(2 ** attempt)  # 1, 2, 4 s


def _send(http: httpx.Client, throttle: "Throttle", method: str, url: str, **kw) -> httpx.Response:
    """One request, paced, retried on 429 / 5xx / timeouts with backoff. Auth answers (401/403) are returned as they
    are (the caller stops); other HTTP errors raise."""
    for attempt in range(RETRIES + 1):
        throttle.wait()
        try:
            r = http.request(method, url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, **kw)
        except (httpx.TimeoutException, httpx.TransportError):
            if attempt == RETRIES:
                raise
            throttle.backoff(attempt)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            if attempt == RETRIES:
                r.raise_for_status()
            throttle.backoff(attempt)
            continue
        return r
    raise httpx.TransportError("no answer")


class MoodleError(Exception):
    """kind: expired (token invalid/expired) / not_allowed (this function isn't open to students) / offline /
    refused (Robin's own read-only rule) / error."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def flatten(params: dict, prefix: str = "") -> dict:
    """{"courseids": [1, 2]} → {"courseids[0]": 1, "courseids[1]": 2} (Moodle's REST format)."""
    out = {}
    for k, v in params.items():
        key = f"{prefix}[{k}]" if prefix else str(k)
        if isinstance(v, dict):
            out.update(flatten(v, key))
        elif isinstance(v, (list, tuple)):
            for i, x in enumerate(v):
                if isinstance(x, dict):
                    out.update(flatten(x, f"{key}[{i}]"))
                else:
                    out[f"{key}[{i}]"] = x
        elif isinstance(v, bool):
            out[key] = int(v)
        elif v is not None:
            out[key] = v
    return out


class WsClient:
    def __init__(self, base_url: str, token: str, http: httpx.Client, pause: float | None = None,
                 throttle: Throttle | None = None):
        self.base = base_url.rstrip("/")
        self._token = token
        self.http = http
        self.throttle = throttle or Throttle(PAUSE if pause is None else pause)
        self.calls: list[str] = []  # function names called (no parameters, no token)
        self.failed: list[dict] = []  # [{"function", "code"}] (no content)
        self.slow: list[dict] = []  # [{"function", "seconds"}] calls slower than SLOW

    def call(self, function: str, **params) -> dict | list:
        if function not in READ_FUNCTIONS or "_get_" not in function:
            raise MoodleError("refused", f"{function} isn't a read-only function: Robin never changes Moodle")
        self.calls.append(function)
        data = {"wstoken": self._token, "wsfunction": function, "moodlewsrestformat": "json", **flatten(params)}
        t0 = self.throttle.clock()
        try:
            r = _send(self.http, self.throttle, "POST", f"{self.base}/webservice/rest/server.php", data=data)
            took = self.throttle.clock() - t0
            if took > SLOW:
                self.slow.append({"function": function, "seconds": round(took, 1)})
            r.raise_for_status()
            out = r.json()
        except httpx.HTTPError as e:
            self.failed.append({"function": function, "code": type(e).__name__})
            raise MoodleError("offline", f"Moodle didn't answer ({type(e).__name__})") from None
        except ValueError:
            self.failed.append({"function": function, "code": "not_json"})
            raise MoodleError("error", "Moodle sent back something that isn't JSON") from None
        if isinstance(out, dict) and out.get("exception"):
            code = str(out.get("errorcode") or "error")
            kind = ("expired" if code in ("invalidtoken", "invalidlogin") or "token" in
                    str(out.get("message", "")).lower() and code == "accessexception" else
                    "not_allowed" if code in ("accessexception", "webservice_access_exception", "nopermissions",
                                              "servicenotavailable", "requireloginerror", "nopermission") else "error")
            self.failed.append({"function": function, "code": code})
            raise MoodleError(kind, f"Moodle said no to {function} ({code})")
        return out

    def download(self, fileurl: str, limit: int) -> bytes:
        """A course file through webservice/pluginfile.php. The token goes in the POST body: never in a URL, a log or
        a path. Only files on the user's own Moodle."""
        from urllib.parse import urlsplit

        u, home = urlsplit(fileurl), urlsplit(self.base)
        path = u.path if FILE_PATH in u.path else u.path.replace("/pluginfile.php/", FILE_PATH, 1)
        if (u.scheme, u.netloc) != (home.scheme, home.netloc) or FILE_PATH not in path:
            raise MoodleError("refused", "not a file on your Moodle")
        url = f"{u.scheme}://{u.netloc}{path}" + (f"?{u.query}" if u.query and "token" not in u.query else "")
        try:
            r = _send(self.http, self.throttle, "POST", url, data={"token": self._token})
        except httpx.HTTPError as e:
            raise MoodleError("offline", f"download failed ({type(e).__name__})") from None
        if r.status_code in (401,):
            raise MoodleError("expired", "Moodle refused the login for files (token expired?)")
        if r.status_code == 403:
            raise MoodleError("not_allowed", "this file isn't open to you")
        if r.status_code >= 400:
            raise MoodleError("error", f"HTTP {r.status_code}")
        if len(r.content) > limit:
            raise MoodleError("too_big", "bigger than the limit")
        if r.headers.get("content-type", "").startswith("application/json") and b'"errorcode"' in r.content[:300]:
            code = "invalidtoken" if b"invalidtoken" in r.content else "error"
            raise MoodleError("expired" if code == "invalidtoken" else "error", f"Moodle said no ({code})")
        return r.content


def fetch_text(http: httpx.Client, url: str) -> str:
    r = http.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True)
    r.raise_for_status()
    return r.text


def fetch_bytes(http: httpx.Client, url: str, limit: int = 15 * 2**20) -> bytes:
    r = http.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True)
    r.raise_for_status()
    if len(r.content) > limit:
        raise MoodleError("error", "that file is too big to read")
    return r.content


# ---------------------------------------------------------------- the calendar export (.ics)
def _unfold(text: str) -> list[str]:
    lines = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _ics_time(value: str, params: str) -> str:
    v = value.strip()
    try:
        if re.fullmatch(r"\d{8}", v):  # an all-day date
            return datetime.strptime(v, "%Y%m%d").date().isoformat()
        if v.endswith("Z"):
            return datetime.strptime(v, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).isoformat()
        return datetime.strptime(v, "%Y%m%dT%H%M%S").isoformat()  # floating local time
    except ValueError:
        return ""


def _unescape(v: str) -> str:
    return v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def parse_ics(text: str) -> list[dict]:
    """Moodle's calendar export → [{"uid", "title", "start", "end", "course", "description", "kind"}]."""
    events, cur = [], None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            cur = {}
            continue
        if line == "END:VEVENT":
            if cur is not None and cur.get("title"):
                events.append(cur)
            cur = None
            continue
        if cur is None or ":" not in line:
            continue
        head, value = line.split(":", 1)
        name, _, params = head.partition(";")
        name = name.upper()
        if name == "UID":
            cur["uid"] = value.strip()
        elif name == "SUMMARY":
            cur["title"] = _unescape(value).strip()
        elif name == "DESCRIPTION":
            cur["description"] = _unescape(value).strip()[:600]
        elif name == "CATEGORIES":
            cur["course"] = _unescape(value).split(",")[0].strip()
        elif name in ("DTSTART", "DTEND"):
            cur["start" if name == "DTSTART" else "end"] = _ics_time(value, params)
    for e in events:
        t = e["title"].lower()
        e["kind"] = ("quiz" if re.search(r"\bquiz|test\b", t) else
                     "assignment" if re.search(r"\bis due\b|\bdue\b|deadline|last date|submission|assignment|lab", t) else
                     "closes" if "closes" in t else "event")
        e.setdefault("course", "")
        e.setdefault("end", e.get("start", ""))
    return events
