"""The fast READ path: Mail's own local index ("Envelope Index", an SQLite database Mail keeps of every email's
headers) + the matching .emlx files for bodies, one email at a time.

Safety:
- opened READ-ONLY (`mode=ro`): Robin can't change it. As a reader it never blocks Mail (the index is in WAL mode,
  where readers don't lock out the writer); each query opens, reads and closes at once. If that fails, a private
  snapshot copy in Robin's own cache folder is read instead (and deleted).
- bodies: only the one .emlx asked for (or the few shown as previews). Attachments: only their names, except
  image attachments read (≤ 3, read-only) for Robin's on-device OCR (`images`).
- needs Full Disk Access for the app that runs Robin (macOS protects the Mail folder). Without it, Robin falls back
  to the Mail app (slower, small batches).

The layout differs a little between macOS versions, so the columns are looked up, not assumed: a missing optional
column (read/flagged/deleted/summary…) has a fallback; a missing required one means "use the Mail app instead".
Tests use a FAKE index built from fixtures (mail_fake_index.py), never the real one.
"""

import email
import html
import os
import re
import shutil
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from email import policy
from pathlib import Path
from urllib.parse import unquote, urlparse

from mail_errors import MailError

MAC_EPOCH = 978307200  # 2001-01-01 in Unix time (older layouts store "Mac absolute" seconds)
SENT_NAMES = ("sent", "sent items", "sent messages", "sent mail")
INDEX_NAME = "Envelope Index"


class IndexUnavailable(MailError):
    """The index can't be used. kind: no_access (Full Disk Access off) / missing / layout / error."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def mail_dir() -> Path:
    """Mail's data folder (tests point ROBIN_MAIL_DIR at a fake one)."""
    raw = os.environ.get("ROBIN_MAIL_DIR")
    return Path(raw).expanduser() if raw else Path.home() / "Library" / "Mail"


def locate(root: Path | None = None) -> tuple[Path, Path]:
    """(version folder, index file): the highest V<n> folder that has MailData/Envelope Index."""
    root = root or mail_dir()
    try:
        entries = os.listdir(root)
    except PermissionError:
        raise IndexUnavailable("no_access", "Full Disk Access is off for the app running Robin, so macOS hides Mail's "
                                            "folder") from None
    except FileNotFoundError:
        raise IndexUnavailable("missing", "Mail has no data on this Mac yet (open Mail and add an account)") from None
    versions = sorted((int(m.group(1)), name) for name in entries if (m := re.fullmatch(r"V(\d+)", name)))
    for _, name in reversed(versions):
        idx = root / name / "MailData" / INDEX_NAME
        try:
            if idx.is_file():
                return root / name, idx
        except PermissionError:
            raise IndexUnavailable("no_access", "Full Disk Access is off for the app running Robin") from None
    raise IndexUnavailable("missing", "Mail's index wasn't found (open Mail once so it builds it)")


def access_status(root: Path | None = None) -> str:
    """'granted' (index readable) / 'no_access' / 'missing' / 'layout' / 'error'. Reads table NAMES only."""
    try:
        EnvelopeIndex(root).check()
        return "granted"
    except IndexUnavailable as e:
        return e.kind


def _html_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n\n", s).strip()


def read_emlx(path: Path, max_chars: int = 20000) -> dict:
    """Parse one .emlx (a byte count line, the raw RFC 822 email, then a plist). Text only; attachments by name."""
    raw = path.read_bytes()
    first, _, rest = raw.partition(b"\n")
    try:
        body = rest[: int(first.strip())]
    except ValueError:
        body = raw
    msg = email.message_from_bytes(body, policy=policy.default)
    text = ""
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is not None:
        try:
            content = part.get_content()
        except (LookupError, ValueError):
            content = part.get_payload(decode=True).decode("utf-8", "replace") if part.get_payload() else ""
        text = _html_text(content) if part.get_content_type() == "text/html" else content
    names = [a.get_filename() for a in msg.iter_attachments() if a.get_filename()]
    return {"content": text.replace("\r\n", "\n")[:max_chars], "attachments": names,
            "partial": path.name.endswith(".partial.emlx")}


MAX_IMAGES = 3
MAX_IMAGE_BYTES = 5 * 2**20


def read_emlx_images(path: Path) -> list[tuple[str, bytes]]:
    """The image attachments inside one .emlx (at most MAX_IMAGES, each ≤ 5 MB), as (name, bytes): only for
    on-device OCR by Robin (core/media.py). The file is only READ."""
    raw = path.read_bytes()
    first, _, rest = raw.partition(b"\n")
    try:
        body = rest[: int(first.strip())]
    except ValueError:
        body = raw
    msg = email.message_from_bytes(body, policy=policy.default)
    out = []
    for part in msg.iter_attachments():
        if part.get_content_maintype() != "image" or len(out) >= MAX_IMAGES:
            continue
        data = part.get_payload(decode=True) or b""
        if 0 < len(data) <= MAX_IMAGE_BYTES:
            out.append((part.get_filename() or f"image{len(out) + 1}", data))
    return out


class EnvelopeIndex:
    def __init__(self, root: Path | None = None):
        self.root = root or mail_dir()
        self._paths: tuple[Path, Path] | None = None
        self._schema: dict[str, set[str]] | None = None
        self._offset: int | None = None
        self._boxes: list[dict] | None = None
        self.mode = ""  # "read-only" or "snapshot"

    # ------------------------------------------------------------------ opening (read-only, never blocking Mail)
    @property
    def paths(self) -> tuple[Path, Path]:
        if self._paths is None:
            self._paths = locate(self.root)
        return self._paths

    def _connect(self) -> sqlite3.Connection:
        _, idx = self.paths
        try:
            conn = sqlite3.connect(f"file:{idx}?mode=ro", uri=True, timeout=0.5)
            conn.execute("PRAGMA query_only = 1")
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            self.mode = "read-only"
            return conn
        except PermissionError:
            raise IndexUnavailable("no_access", "Full Disk Access is off for the app running Robin") from None
        except sqlite3.Error:
            return self._snapshot(idx)

    def _snapshot(self, idx: Path) -> sqlite3.Connection:
        """A private copy in Robin's cache (index + its -wal), read, then removed. Mail is never touched."""
        try:
            from core import paths

            folder = Path(tempfile.mkdtemp(dir=paths.subdir("cache")))
        except Exception:
            folder = Path(tempfile.mkdtemp(prefix="robin-mailindex-"))
        try:
            for suffix in ("", "-wal"):
                src = Path(str(idx) + suffix)
                if src.exists():
                    shutil.copyfile(src, folder / (INDEX_NAME + suffix))
            mem = sqlite3.connect(":memory:")
            disk = sqlite3.connect(f"file:{folder / INDEX_NAME}?mode=ro", uri=True)
            disk.backup(mem)
            disk.close()
            self.mode = "snapshot"
            return mem
        except PermissionError:
            raise IndexUnavailable("no_access", "Full Disk Access is off for the app running Robin") from None
        except (OSError, sqlite3.Error) as e:
            raise IndexUnavailable("error", f"Mail's index couldn't be read ({type(e).__name__})") from None
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _query(self, sql: str, args: tuple | list = ()) -> list[tuple]:
        conn = self._connect()
        try:
            return conn.execute(sql, tuple(args)).fetchall()
        except sqlite3.Error as e:
            raise IndexUnavailable("layout", f"Mail's index has a layout Robin doesn't know ({e})") from None
        finally:
            conn.close()

    # ------------------------------------------------------------------ layout (columns looked up, not assumed)
    REQUIRED = {"messages": {"sender", "subject", "mailbox", "date_received"}, "mailboxes": {"url"},
                "subjects": {"subject"}, "addresses": {"address"}}

    @property
    def schema(self) -> dict[str, set[str]]:
        if self._schema is None:
            conn = self._connect()
            try:
                tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
                self._schema = {t: {r[1] for r in conn.execute(f"PRAGMA table_info('{t}')")} for t in tables}
            finally:
                conn.close()
        return self._schema

    def check(self) -> dict:
        """Raises IndexUnavailable if the index can't be used. Returns a counts-only description."""
        s = self.schema
        for table, cols in self.REQUIRED.items():
            missing = cols - s.get(table, set())
            if table not in s or missing:
                raise IndexUnavailable("layout", f"Mail's index has a layout Robin doesn't know (table {table}: "
                                                 f"{', '.join(sorted(missing)) or 'missing'})")
        return {"version": self.paths[0].name, "tables": len(s), "mode": self.mode}

    def _has(self, table: str, col: str) -> bool:
        return col in self.schema.get(table, set())

    @property
    def offset(self) -> int:
        """Unix seconds, or Mac absolute seconds (older layouts)? Decided from the newest date."""
        if self._offset is None:
            top = self._query("SELECT MAX(date_received) FROM messages")[0][0] or 0
            self._offset = MAC_EPOCH if 0 < top < 1_200_000_000 else 0
        return self._offset

    def _expr(self) -> dict[str, str]:
        has = self._has
        flags = has("messages", "flags")
        return {
            "read": "m.read" if has("messages", "read") else "(m.flags & 1)" if flags else "1",
            "flagged": "m.flagged" if has("messages", "flagged") else "((m.flags >> 4) & 1)" if flags else "0",
            "replied": "((m.flags >> 2) & 1)" if flags else "0",
            "alive": ("COALESCE(m.deleted, 0) = 0" if has("messages", "deleted") else
                      "(m.flags & 2) = 0" if flags else "1 = 1"),
            "subject": ("COALESCE(m.subject_prefix, '') || COALESCE(s.subject, '')" if has("messages", "subject_prefix")
                        else "COALESCE(s.subject, '')"),
            "sent": "COALESCE(m.date_sent, m.date_received)" if has("messages", "date_sent") else "m.date_received",
            "name": "COALESCE(a.comment, '')" if has("addresses", "comment") else "''",
            "summary": ("su.summary" if has("messages", "summary") and has("summaries", "summary") else "NULL"),
            "summary_join": ("LEFT JOIN summaries su ON su.ROWID = m.summary"
                             if has("messages", "summary") and has("summaries", "summary") else ""),
        }

    # ------------------------------------------------------------------ mailboxes
    def boxes(self) -> list[dict]:
        if self._boxes is None:
            out = []
            for rowid, url in self._query("SELECT ROWID, url FROM mailboxes"):
                u = urlparse(url or "")
                path = unquote(u.path).strip("/")
                last = path.split("/")[-1].lower() if path else ""
                kind = "inbox" if last == "inbox" else "sent" if last in SENT_NAMES else "other"
                out.append({"id": rowid, "url": url, "scheme": u.scheme, "account": u.netloc, "path": path,
                            "kind": kind})
            self._boxes = out
        return self._boxes

    def box_ids(self, kind: str, accounts: list[str] | None = None) -> list[int]:
        return [b["id"] for b in self.boxes() if b["kind"] == kind and (accounts is None or b["account"] in accounts)]

    def own_addresses(self) -> dict[str, list[str]]:
        """Each account's own address(es): who sends the mail in its Sent folder (no account files needed)."""
        out: dict[str, list[str]] = {}
        for acc in sorted({b["account"] for b in self.boxes() if b["kind"] == "sent"}):
            ids = self.box_ids("sent", [acc])
            q = ",".join("?" * len(ids))
            rows = self._query(f"SELECT LOWER(a.address), COUNT(*) c FROM messages m JOIN addresses a ON a.ROWID = "
                               f"m.sender WHERE m.mailbox IN ({q}) GROUP BY 1 ORDER BY c DESC LIMIT 3", ids)
            out[acc] = [r[0] for r in rows if r[0]]
        return out

    # ------------------------------------------------------------------ headers
    def headers(self, kind: str = "inbox", days: int = 30, unread: bool = False, text: str = "", sender: str = "",
                ids: list[int] | None = None, box_ids: list[int] | None = None, limit: int = 3000) -> list[dict]:
        e = self._expr()
        where, args = [e["alive"]], []
        if ids:
            where.append(f"m.ROWID IN ({','.join('?' * len(ids))})")
            args += list(ids)
        else:
            boxes = box_ids if box_ids is not None else self.box_ids(kind)
            if not boxes:
                return []
            where.append(f"m.mailbox IN ({','.join('?' * len(boxes))})")
            args += boxes
            where.append("m.date_received > ?")
            args.append(time.time() - days * 86400 - self.offset)
        if unread:
            where.append(f"{e['read']} = 0")
        if text:
            where.append(f"({e['subject']} LIKE ? OR a.address LIKE ? OR {e['name']} LIKE ?)")
            args += [f"%{text}%"] * 3
        if sender:
            where.append(f"(a.address LIKE ? OR {e['name']} LIKE ?)")
            args += [f"%{sender}%"] * 2
        sql = (f"SELECT m.ROWID, m.mailbox, {e['subject']}, a.address, {e['name']}, m.date_received, {e['sent']}, "
               f"{e['read']}, {e['replied']}, {e['flagged']}, {e['summary']} FROM messages m "
               f"LEFT JOIN subjects s ON s.ROWID = m.subject LEFT JOIN addresses a ON a.ROWID = m.sender "
               f"{e['summary_join']} WHERE {' AND '.join(where)} ORDER BY m.date_received DESC LIMIT ?")
        rows = self._query(sql, [*args, limit])
        kinds = {b["id"]: b["kind"] for b in self.boxes()}
        rcpt = self.recipients([r[0] for r in rows])
        out = []
        for rid, box, subj, addr, name, recv, sent, read, replied, flagged, summary in rows:
            k = kinds.get(box, "other")
            when = (sent if k == "sent" else recv) or recv or 0
            out.append({"id": rid, "box": "sent" if k == "sent" else "inbox", "mailbox_id": box,
                        "subject": subj or "", "sender": f"{name} <{addr}>" if name else (addr or ""),
                        "date": datetime.fromtimestamp(when + self.offset, timezone.utc).isoformat(),
                        "read": bool(read), "replied": bool(replied), "flagged": bool(flagged),
                        "to": rcpt.get(rid, {}).get("to", []), "cc": rcpt.get(rid, {}).get("cc", []),
                        "summary": summary or ""})
        return out

    def recipients(self, ids: list[int]) -> dict[int, dict[str, list[str]]]:
        if not ids or "recipients" not in self.schema or not {"message", "address"} <= self.schema["recipients"]:
            return {}
        typ = "r.type" if self._has("recipients", "type") else "0"
        pos = "r.position" if self._has("recipients", "position") else "r.ROWID"
        out: dict[int, dict[str, list[str]]] = {}
        for chunk in range(0, len(ids), 500):
            part = ids[chunk:chunk + 500]
            rows = self._query(f"SELECT r.message, {typ}, LOWER(a.address) FROM recipients r JOIN addresses a ON "
                               f"a.ROWID = r.address WHERE r.message IN ({','.join('?' * len(part))}) ORDER BY "
                               f"r.message, {pos}", part)
            for mid, t, addr in rows:
                d = out.setdefault(mid, {"to": [], "cc": []})
                d["cc" if t == 1 else "to"].append(addr)
        return out

    def count(self, kind: str, days: int) -> int:
        boxes = self.box_ids(kind)
        if not boxes:
            return 0
        e = self._expr()
        return self._query(f"SELECT COUNT(*) FROM messages m WHERE {e['alive']} AND m.mailbox IN "
                           f"({','.join('?' * len(boxes))}) AND m.date_received > ?",
                           [*boxes, time.time() - days * 86400 - self.offset])[0][0]

    # ------------------------------------------------------------------ bodies (.emlx), one email at a time
    def mbox_dir(self, box: dict) -> Path:
        version, _ = self.paths
        parts = [p for p in box["path"].split("/") if p]
        return version / box["account"] / Path(*[p + ".mbox" for p in parts]) if parts else version / box["account"]

    def emlx_path(self, mid: int, mailbox_id: int) -> Path | None:
        box = next((b for b in self.boxes() if b["id"] == mailbox_id), None)
        if box is None:
            return None
        mbox = self.mbox_dir(box)
        n = int(mid) // 1000
        sub = Path("Data", *list(str(n))[::-1], "Messages") if n else Path("Data", "Messages")
        try:
            roots = [mbox] + [p for p in mbox.iterdir() if p.is_dir() and (p / "Data").is_dir()]
        except OSError:
            return None
        for r in roots:
            for name in (f"{mid}.emlx", f"{mid}.partial.emlx"):
                if (r / sub / name).is_file():
                    return r / sub / name
        return None

    def images(self, mid: int, mailbox_id: int) -> list[tuple[str, bytes]]:
        p = self.emlx_path(mid, mailbox_id)
        if p is None:
            return []
        try:
            return read_emlx_images(p)
        except (OSError, ValueError):
            return []

    def body(self, mid: int, mailbox_id: int, max_chars: int = 20000) -> dict | None:
        p = self.emlx_path(mid, mailbox_id)
        if p is None:
            return None
        try:
            return read_emlx(p, max_chars)
        except (OSError, ValueError):
            return None


class IndexMailBackend:
    """Reads from the index (+ .emlx bodies); the Mail app (`app`) only for drafts, sends, Spotlight and, for an
    email whose file isn't downloaded yet, its body. Same methods as AppleMailBackend / FakeMailBackend."""

    source = "index"

    def __init__(self, index: EnvelopeIndex, app=None):
        self.ix = index
        self.app = app
        self._sent_boxes: dict[tuple[str, str], int] = {}

    # ------------------------------------------------------------------ status
    def status(self, days: int = 7) -> dict:
        accounts = []
        if self.app is not None:
            try:
                accounts = self.app.status(days).get("accounts") or []
            except MailError:
                accounts = []
        if not accounts:
            accounts = [{"name": addrs[0] if addrs else acc, "type": next((b["scheme"] for b in self.ix.boxes()
                                                                            if b["account"] == acc), ""),
                         "enabled": True, "emails": addrs} for acc, addrs in self.ix.own_addresses().items()]
        recent = self.ix.headers("inbox", days, limit=1)
        return {"accounts": accounts, "recent": self.ix.count("inbox", days),
                "newest": recent[0]["date"] if recent else "", "source": "index"}

    # ------------------------------------------------------------------ reading
    def headers(self, box="inbox", days=30, unread=False, text="", sender="", content=False, ids=None):
        if content and text:  # inside bodies: Spotlight finds them, the index describes them
            found = self.spotlight_ids(text, sender, days) if self.spotlight_ok() else []
            return [h for h in self.ix.headers(box, days, ids=found)] if found else []
        return self.ix.headers(box, days, unread=unread, text=text, sender=sender, ids=ids)

    def contents(self, box, ids, max_chars=4000):
        heads = {h["id"]: h for h in self.ix.headers(box, 3650, ids=list(ids))}
        out, missing = {}, []
        for mid in ids:
            h = heads.get(mid)
            got = self.ix.body(mid, h["mailbox_id"], max_chars) if h else None
            if got and got["content"].strip():
                out[str(mid)] = got["content"]
            elif h and h.get("summary"):
                out[str(mid)] = h["summary"]
            else:
                missing.append(mid)
        if missing and self.app is not None and len(missing) <= 10:  # not downloaded yet: ask Mail, a few only
            try:
                out.update(self.app.contents(box, missing, max_chars))
            except MailError:
                pass
        return out

    def images(self, mid) -> list[tuple[str, bytes]]:
        heads = self.ix.headers(ids=[int(mid)])
        return self.ix.images(heads[0]["id"], heads[0]["mailbox_id"]) if heads else []

    def message(self, mid):
        heads = self.ix.headers(ids=[int(mid)])
        if not heads:
            return None
        h = heads[0]
        got = self.ix.body(h["id"], h["mailbox_id"])
        if got is None and self.app is not None:
            try:
                m = self.app.message(mid)
                if m:
                    return {**h, "content": m.get("content", ""), "attachments": m.get("attachments", [])}
            except MailError:
                pass
        return {**h, "content": (got or {}).get("content") or h.get("summary", ""),
                "attachments": (got or {}).get("attachments", [])}

    def spotlight_ok(self) -> bool:
        return bool(self.app is not None and self.app.spotlight_ok())

    def spotlight_ids(self, query, sender="", days=30, limit=40):
        return self.app.spotlight_ids(query, sender, days, limit) if self.app is not None else []

    # ------------------------------------------------------------------ own Sent folders (style profile)
    def sent_boxes(self, own):
        own = [a.lower() for a in own or []]
        mine = self.ix.own_addresses()
        out = []
        for b in self.ix.boxes():
            if b["kind"] != "sent":
                continue
            addrs = mine.get(b["account"], [])
            if own and not set(addrs) & set(own):
                continue
            label = next((a for a in addrs if not own or a in own), "") or b["account"]
            self._sent_boxes[(label, b["path"])] = b["id"]
            out.append({"account": label, "path": b["path"], "emails": addrs})
        return out

    def _box(self, account, path) -> int:
        if (account, path) not in self._sent_boxes:
            self.sent_boxes([])
        try:
            return self._sent_boxes[(account, path)]
        except KeyError:
            raise MailError(f"the Sent folder {account} › {path} is gone") from None

    def sent_index(self, account, path, days, timeout=60):
        rows = self.ix.headers("sent", days, box_ids=[self._box(account, path)], limit=5000)
        return [[h["id"], h["date"]] for h in rows]

    def sent_batch(self, account, path, ids, timeout=90):
        heads = self.ix.headers(ids=list(ids))
        out = []
        for h in heads:
            got = self.ix.body(h["id"], h["mailbox_id"], 6000)
            out.append({"id": h["id"], "subject": h["subject"], "date": h["date"], "to": h["to"],
                        "content": (got or {}).get("content", "")})
        return out

    # ------------------------------------------------------------------ writing: always the Mail app
    def outgoing(self, action, draft):
        if self.app is None:
            raise MailError("drafting and sending need the Mail app")
        return self.app.outgoing(action, draft)
