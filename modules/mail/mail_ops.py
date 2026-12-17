"""Mail logic on top of a backend (the real Mail app or the fake): headers first, bodies only when needed,
search (Spotlight when it works, Mail's own search otherwise), threads, drafts and sends.

Safety here is a second wall behind Robin's safety gate: with dry run on, `send` refuses everything except the
test-send to the user's OWN address (ROBIN_MAIL_SELF, from `robin setup mail`).
"""

import time
from collections.abc import Callable, Iterator

from core.mail.text import domain, norm_subject, preview, split_sender, strip_quoted
from mail_errors import MailError, MailTimeout

CACHE_SECONDS = 15  # the index is fast: a short cache keeps lists fresh
PREVIEW_CHARS = 140


class MailOps:
    def __init__(self, backend, *, dry_run: bool = True, self_addresses: list[str] | None = None):
        self.b = backend
        self.dry_run = dry_run
        self.self_addresses = [a.strip().lower() for a in (self_addresses or []) if a.strip()]
        self._cache: dict[tuple, tuple[float, object]] = {}
        self._bodies: dict[tuple[str, int], str] = {}  # (box, id) → content (emails never change)
        self.last_search_method = ""

    # ------------------------------------------------------------------ helpers
    def _cached(self, key: tuple, fn):
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        value = fn()
        self._cache[key] = (time.monotonic(), value)
        return value

    def _enrich(self, items: list[dict], with_preview: bool, limit: int) -> list[dict]:
        items = sorted(items, key=lambda m: m.get("date", ""), reverse=True)[:limit]
        if with_preview:
            for box in ("inbox", "sent"):
                need = [m["id"] for m in items if m.get("box", "inbox") == box and (box, m["id"]) not in self._bodies]
                if need:
                    for k, v in self.b.contents(box, need).items():
                        self._bodies[(box, int(k))] = v
        out = []
        for m in items:
            name, email = split_sender(m.get("sender", ""))
            item = {**m, "from_name": name, "from_email": email}
            body = self._bodies.get((m.get("box", "inbox"), m["id"]))
            if body is not None:
                item["preview"] = preview(body, PREVIEW_CHARS)
                item["sig"] = _signature_tail(body)
                item["text"] = strip_quoted(body)[:800]  # for Robin's flags (deadline, question…), not shown
            out.append(item)
        return out

    # ------------------------------------------------------------------ reading
    def status(self) -> dict:
        s = self.b.status()
        return {**s, "spotlight": bool(self.b.spotlight_ok()), "source": getattr(self.b, "source", "mail app"),
                "index_problem": getattr(self.b, "index_problem", "")}

    def headers(self, box: str = "inbox", days: int = 30, unread_only: bool = False, limit: int = 30,
                previews: bool = True) -> dict:
        days = max(1, min(int(days or 30), 365))
        note = ""
        try:
            raw = self._cached(("h", box, days, unread_only), lambda: self.b.headers(box, days, unread=unread_only))
        except MailTimeout:
            if days <= 7:
                raise
            # only the slow Mail-app path can time out: show a shorter window rather than nothing
            raw = self._cached(("h", box, 7, unread_only), lambda: self.b.headers(box, 7, unread=unread_only))
            days, note = 7, "Mail is slow, so this covers the last 7 days only (Full Disk Access makes it fast)."
        out = {"box": box, "days": days, "total": len(raw), "messages": self._enrich(raw, previews, limit)}
        if note:
            out["note"] = note
        return out

    def search(self, query: str = "", sender: str = "", days: int = 30, limit: int = 15) -> dict:
        days = max(1, min(int(days or 30), 365))
        query, sender = (query or "").strip(), (sender or "").strip()
        found: list[dict] = []
        if getattr(self.b, "source", "") == "index":  # subjects + senders from the index (fast), bodies via Spotlight
            self.last_search_method = "index"
            for box in ("inbox", "sent"):
                found += self.b.headers(box, days, text=query, sender=sender)
            if query and not found and self.b.spotlight_ok():
                ids = self.b.spotlight_ids(query, sender, days)
                self.last_search_method = "index + spotlight"
                if ids:
                    found = self.b.headers("inbox", days, ids=ids)
        elif query and self.b.spotlight_ok():
            ids = self.b.spotlight_ids(query, sender, days)
            self.last_search_method = "spotlight"
            if ids:
                for box in ("inbox", "sent"):
                    found += self.b.headers(box, days, ids=ids)
        else:
            self.last_search_method = "mail"
            for box in ("inbox", "sent"):
                found += self.b.headers(box, days, text=query, sender=sender)
            if query and not found:  # nothing in subjects/senders: look inside bodies (slower)
                for box in ("inbox", "sent"):
                    found += self.b.headers(box, days, text=query, sender=sender, content=True)
                self.last_search_method = "mail (bodies)"
        return {"query": query, "sender": sender, "days": days, "method": self.last_search_method,
                "count": len(found), "messages": self._enrich(found, True, limit)}

    def message(self, mid: int, thread: bool = True, images: bool = False) -> dict:
        m = self.b.message(int(mid))
        if m is None:
            raise MailError("I couldn't find that email any more (it may have been moved or deleted).")
        if images:  # image attachments → Robin's on-device OCR only; base64 because tool results are JSON
            import base64

            got = self.b.images(int(mid)) if hasattr(self.b, "images") else []
            m["images"] = [{"name": n, "b64": base64.b64encode(d).decode("ascii")} for n, d in got]
        name, email = split_sender(m.get("sender", ""))
        body = strip_quoted(m.pop("content", "") or "")
        out = {**m, "from_name": name, "from_email": email, "body": body, "sig": _signature_tail(body)}
        if thread:
            key = norm_subject(m.get("subject", ""))
            older = []
            if key:
                for box in ("inbox", "sent"):
                    for h in self._cached(("h", box, 60, False), lambda b=box: self.b.headers(b, 60)):
                        if h["id"] != m["id"] and norm_subject(h.get("subject", "")) == key:
                            older.append(h)
            older = sorted(older, key=lambda h: h.get("date", ""))[-6:]
            if older:
                bodies = {}
                for box in ("inbox", "sent"):
                    ids = [h["id"] for h in older if h["box"] == box]
                    bodies.update({(box, int(k)): v for k, v in self.b.contents(box, ids).items()})
                out["thread"] = [{"id": h["id"], "box": h["box"], "sender": h.get("sender", ""), "date": h["date"],
                                  "body": strip_quoted(bodies.get((h["box"], h["id"]), ""))} for h in older]
        return out

    def sent(self, days: int = 365, limit: int = 200, bodies: bool = False) -> dict:
        raw = self.b.headers("sent", max(1, min(int(days), 3650)))
        raw = sorted(raw, key=lambda m: m.get("date", ""), reverse=True)[:limit]
        if bodies:
            got = self.b.contents("sent", [m["id"] for m in raw], 6000)
            for m in raw:
                m["content"] = got.get(str(m["id"]), "")
        return {"count": len(raw), "messages": raw}

    # ------------------------------------------------------------------ writing
    def save_draft(self, draft: dict) -> dict:
        r = self.b.outgoing("save", draft)
        self._cache.clear()
        return r

    def send(self, draft: dict, test_to_self: bool = False) -> dict:
        to = [a.strip().lower() for a in draft.get("to") or [] if a.strip()]
        if test_to_self:
            if not self.self_addresses:
                raise MailError("I don't know your own address yet: run  uv run robin setup mail  then restart me")
            mine = self.self_addresses[0]
            draft = {"to": [mine], "cc": [], "subject": "[Robin test] " + draft.get("subject", ""),
                     "body": draft.get("body", ""), "sender": draft.get("sender", "")}
            to = [mine]
        elif self.dry_run:
            raise MailError("dry run is on, so nothing is sent (only a test-send to your own address is allowed)")
        if not to or not all("@" in a for a in to):
            raise MailError("there's no valid recipient address")
        if test_to_self and any(a not in self.self_addresses for a in to):
            raise MailError("a test-send can only go to your own address")
        r = self.b.outgoing("send", draft)
        self._cache.clear()
        if r.get("status") != "sent":
            raise MailError("Mail didn't send it (check your connection, then try again)")
        return {"status": "sent", "to": to, "test": test_to_self}


def _signature_tail(body: str, n: int = 6) -> str:
    """The last few non-empty lines of the new part of an email (where titles like 'Assistant Professor' live)."""
    lines = [ln.strip() for ln in strip_quoted(body or "").split("\n") if ln.strip()]
    return "\n".join(lines[-n:])[:300]


class SentReader:
    """Reads the user's OWN Sent folders (college account first, then Gmail…), newest first, in small batches, for the
    writing-style profile. Never any other folder. Slow or stuck Mail never loses what was already read:

    - each Sent folder is listed with a shorter window if Mail is slow (2 years → 6 months → 2 months);
    - bodies come 25 at a time, each batch with its own timeout; a batch that times out is retried as smaller batches;
      if that fails too, reading stops early with MailTimeout and the caller keeps every email read so far;
    - `stopped_early` / `skipped` / `not_downloaded` say what happened, in plain words.
    """

    BATCH = 25
    SMALL_BATCH = 10
    WINDOWS = (730, 180, 60)  # days
    INDEX_TIMEOUT = 60
    BATCH_TIMEOUT = 90

    def __init__(self, backend, own: list[str] | None = None, college_domains: list[str] | None = None,
                 limit: int = 200, clock: Callable[[], float] = time.monotonic):
        self.b = backend
        self.own = [a.lower() for a in own or []]
        self.college = [d.lower() for d in college_domains or []]
        self.limit = limit
        self.clock = clock
        self.found: list[dict] = []
        self.skipped: list[str] = []  # Sent folders Mail was too slow to list
        self.not_downloaded = 0  # emails whose text Mail hasn't downloaded yet
        self.stopped_early = ""

    @staticmethod
    def label(box: dict) -> str:
        return f"{box['account']} › {box['path']}"

    def _college(self, box: dict) -> bool:
        return any(domain(e) in self.college for e in box.get("emails") or [])

    def boxes(self) -> list[dict]:
        boxes = self.b.sent_boxes(self.own)
        boxes.sort(key=lambda bx: (not self._college(bx), bx["account"].lower()))
        self.found = boxes
        return boxes

    def _index(self, box: dict) -> list[tuple[int, str]]:
        last: MailTimeout | None = None
        for days in self.WINDOWS:
            try:
                rows = self.b.sent_index(box["account"], box["path"], days, timeout=self.INDEX_TIMEOUT)
                return sorted(((int(i), d) for i, d in rows), key=lambda r: r[1], reverse=True)
            except MailTimeout as e:
                last = e
        self.skipped.append(self.label(box))
        raise last  # type: ignore[misc]

    def plan(self) -> list[tuple[dict, list[int]]]:
        """Which emails to read: the newest of each Sent folder, the limit shared fairly (college first)."""
        boxes = self.found or self.boxes()
        indexed, timeouts = [], []
        for bx in boxes:
            try:
                indexed.append((bx, [i for i, _ in self._index(bx)]))
            except MailTimeout as e:
                timeouts.append(e)
        if boxes and not indexed and timeouts:
            raise MailTimeout(f"Mail was too slow to list your Sent folder(s): {', '.join(self.skipped)}")
        # share the limit fairly: small folders get all they have, what they don't use goes to the bigger ones
        take: dict[int, int] = {}
        left = self.limit
        order = sorted(range(len(indexed)), key=lambda k: len(indexed[k][1]))
        for n, k in enumerate(order):
            take[k] = min(len(indexed[k][1]), left // (len(order) - n))
            left -= take[k]
        return [(bx, ids[:take[k]]) for k, (bx, ids) in enumerate(indexed)]  # reading order: college first

    def _batch(self, bx: dict, ids: list[int]) -> list[dict]:
        rows = self.b.sent_batch(bx["account"], bx["path"], ids, timeout=self.BATCH_TIMEOUT)
        out = []
        for r in rows:
            body = (r.get("content") or "").strip()
            if not body:
                self.not_downloaded += 1
                continue
            out.append({"to": (r.get("to") or [""])[0], "subject": r.get("subject", ""), "date": r.get("date", ""),
                        "body": body})
        return out

    def read(self) -> Iterator[tuple[list[dict], int, int]]:
        """Yields (samples in this batch, emails done, emails planned). Raises MailTimeout if Mail gets stuck; every
        batch yielded before that is the caller's to keep."""
        plan = self.plan()
        total = sum(len(ids) for _, ids in plan)
        done = 0
        for bx, ids in plan:
            for i in range(0, len(ids), self.BATCH):
                chunk = ids[i:i + self.BATCH]
                try:
                    got = self._batch(bx, chunk)
                except MailTimeout:
                    got = []
                    try:  # once more, in smaller pieces
                        for j in range(0, len(chunk), self.SMALL_BATCH):
                            got += self._batch(bx, chunk[j:j + self.SMALL_BATCH])
                    except MailTimeout:
                        self.stopped_early = f"Mail stopped answering while reading {self.label(bx)}"
                        raise
                done += len(chunk)
                yield got, done, total
