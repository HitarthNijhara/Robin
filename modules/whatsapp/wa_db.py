"""The READ path: the WhatsApp Mac app's local message database (a Core Data SQLite file the app keeps of every chat).

Safety:
- opened READ-ONLY (`mode=ro` + `PRAGMA query_only`): Robin can't change it. Each query opens, reads and closes at
  once, so the app is never blocked. If that fails (locked, WAL), a private snapshot copy in Robin's own cache folder
  is read instead (and deleted).
- media and voice notes are listed by TYPE only ("photo", "voice note"); a photo's file is only READ for Robin's
  on-device OCR / a description the user asked for (core/media.py), never changed, moved or sent.
- needs Full Disk Access for the app that runs Robin (macOS protects the WhatsApp container). Claude Code never has
  that, and tests use a FAKE database built from fixtures (wa_fake.py), never the real one.

The layout differs between app versions, so tables and columns are looked up, never assumed: a missing optional column
(unread count, chat type, message type, group member…) has a fallback; a missing required one is a clear, counts-only
"unknown layout" error.
"""

import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from wa_errors import WaError

MAC_EPOCH = 978307200  # Core Data dates are seconds since 2001-01-01
DB_NAME = "ChatStorage.sqlite"
CONTAINERS = ("group.net.whatsapp.WhatsApp.shared", "group.net.whatsapp.family")
KINDS = {0: "text", 1: "photo", 2: "video", 3: "voice note", 4: "contact", 5: "location", 6: "group event",
         7: "link", 8: "document", 11: "gif", 14: "deleted", 15: "sticker", 59: "call"}


class DbUnavailable(WaError):
    """kind: no_access (Full Disk Access off) / missing / layout / error."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def candidates() -> list[Path]:
    """Where the app keeps its database (tests set ROBIN_WA_DB to a fake file)."""
    raw = os.environ.get("ROBIN_WA_DB")
    if raw:
        return [Path(raw).expanduser()]
    base = Path.home() / "Library" / "Group Containers"
    return [base / c / DB_NAME for c in CONTAINERS]


def locate() -> Path:
    for p in candidates():
        try:
            if p.is_file():
                return p
        except PermissionError:
            raise DbUnavailable("no_access", "Full Disk Access is off for the app running Robin, so macOS hides "
                                             "WhatsApp's folder") from None
    for p in candidates():
        try:
            if p.parent.exists() and not os.access(p.parent, os.R_OK):
                raise DbUnavailable("no_access", "Full Disk Access is off for the app running Robin")
        except PermissionError:
            raise DbUnavailable("no_access", "Full Disk Access is off for the app running Robin") from None
    raise DbUnavailable("missing", "WhatsApp's database wasn't found: install the WhatsApp Mac app from the App "
                                   "Store, log in and let it sync once")


def mac_time(value) -> str:
    """Core Data seconds → ISO time (UTC)."""
    try:
        v = float(value or 0)
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    unix = v + MAC_EPOCH if v < 1_200_000_000 else v  # older/odd layouts may already store Unix seconds
    return datetime.fromtimestamp(unix, tz=timezone.utc).isoformat()


def phone_of(jid: str) -> str:
    """'<digits>@s.whatsapp.net' → '+<digits>' ('' for groups and anything else)."""
    jid = jid or ""
    if "@s.whatsapp.net" not in jid and "@c.us" not in jid:
        return ""
    digits = "".join(ch for ch in jid.split("@")[0] if ch.isdigit())
    return f"+{digits}" if digits else ""


class ChatDB:
    # tables + columns Robin can't work without; everything else is looked up
    REQUIRED = {"ZWACHATSESSION": {"Z_PK", "ZCONTACTJID"},
                "ZWAMESSAGE": {"Z_PK", "ZCHATSESSION", "ZISFROMME", "ZMESSAGEDATE", "ZTEXT"}}

    def __init__(self, path: Path | None = None):
        self._path = path
        self._schema: dict[str, set[str]] | None = None
        self.mode = ""

    @property
    def path(self) -> Path:
        if self._path is None:
            self._path = locate()
        return self._path

    # ------------------------------------------------------------------ opening (read-only, never blocking the app)
    def _connect(self) -> sqlite3.Connection:
        try:
            conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=0.5)
            conn.execute("PRAGMA query_only = 1")
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            self.mode = "read-only"
            return conn
        except PermissionError:
            raise DbUnavailable("no_access", "Full Disk Access is off for the app running Robin") from None
        except sqlite3.Error:
            return self._snapshot()

    def _snapshot(self) -> sqlite3.Connection:
        """A private copy (database + -wal) in Robin's cache, read into memory, then deleted. The app's files are
        never touched."""
        try:
            from core import paths

            folder = Path(tempfile.mkdtemp(dir=paths.subdir("cache")))
        except Exception:
            folder = Path(tempfile.mkdtemp(prefix="robin-wa-"))
        try:
            for suffix in ("", "-wal"):
                src = Path(str(self.path) + suffix)
                if src.exists():
                    shutil.copyfile(src, folder / (DB_NAME + suffix))
            mem = sqlite3.connect(":memory:")
            disk = sqlite3.connect(f"file:{folder / DB_NAME}?mode=ro", uri=True)
            disk.backup(mem)
            disk.close()
            self.mode = "snapshot"
            return mem
        except PermissionError:
            raise DbUnavailable("no_access", "Full Disk Access is off for the app running Robin") from None
        except (OSError, sqlite3.Error) as e:
            raise DbUnavailable("error", f"WhatsApp's database couldn't be read ({type(e).__name__})") from None
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _query(self, sql: str, args: tuple | list = ()) -> list[tuple]:
        conn = self._connect()
        try:
            return conn.execute(sql, tuple(args)).fetchall()
        except sqlite3.Error as e:
            raise DbUnavailable("layout", f"WhatsApp's database has a layout Robin doesn't know ({e})") from None
        finally:
            conn.close()

    # ------------------------------------------------------------------ layout (looked up, never assumed)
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

    def has(self, table: str, col: str = "") -> bool:
        return table in self.schema and (not col or col in self.schema[table])

    def check(self) -> dict:
        """Raises DbUnavailable (counts-only message) if the layout is unknown. Returns a counts-only description."""
        s = self.schema
        for table, cols in self.REQUIRED.items():
            missing = cols - s.get(table, set())
            if table not in s or missing:
                raise DbUnavailable("layout", f"WhatsApp's database has a layout Robin doesn't know (table {table}: "
                                              f"{len(missing) or 'all'} required column(s) missing; {len(s)} tables "
                                              "found). Robin needs an update for this WhatsApp version.")
        layout = "current" if self.has("ZWACHATSESSION", "ZSESSIONTYPE") and self.has("ZWAMESSAGE", "ZMESSAGETYPE") \
            else "older"
        chats = self._query("SELECT COUNT(*) FROM ZWACHATSESSION")[0][0]
        msgs = self._query("SELECT COUNT(*) FROM ZWAMESSAGE")[0][0]
        return {"layout": layout, "tables": len(s), "chats": chats, "messages": msgs, "mode": self.mode,
                "mute_info": self._mute_expr() != "0", "archive_info": self.has("ZWACHATSESSION", "ZARCHIVED")}

    # ------------------------------------------------------------------ names
    def _names(self) -> dict[str, str]:
        """jid → best known name: chat partner names, group member contact names, then push names."""
        out: dict[str, str] = {}
        if self.has("ZWAPROFILEPUSHNAME", "ZJID") and self.has("ZWAPROFILEPUSHNAME", "ZPUSHNAME"):
            for jid, name in self._query("SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME"):
                if jid and name:
                    out[jid] = name
        if self.has("ZWAGROUPMEMBER", "ZMEMBERJID") and self.has("ZWAGROUPMEMBER", "ZCONTACTNAME"):
            for jid, name in self._query("SELECT ZMEMBERJID, ZCONTACTNAME FROM ZWAGROUPMEMBER"):
                if jid and name:
                    out[jid] = name
        if self.has("ZWACHATSESSION", "ZPARTNERNAME"):
            for jid, name in self._query("SELECT ZCONTACTJID, ZPARTNERNAME FROM ZWACHATSESSION"):
                if jid and name and not jid.endswith("@g.us"):
                    out[jid] = name
        return out

    # ------------------------------------------------------------------ chats
    def _is_group(self, jid: str, session_type) -> bool:
        return (session_type == 1) if session_type is not None else (jid or "").endswith("@g.us")

    # mute info: where it lives differs between versions, so a few known spots are tried (none = "not muted")
    MUTE_COLUMNS = ("ZMUTEEXPIRATIONDATE", "ZMUTEDUNTIL", "ZMUTEEXPIRATION", "ZMUTEDATE")

    def _mute_expr(self) -> str:
        for col in self.MUTE_COLUMNS:
            if self.has("ZWACHATSESSION", col):
                return f"COALESCE(c.{col}, 0)"
        for col in self.MUTE_COLUMNS:
            if self.has("ZWACHATPROPERTIES", col) and self.has("ZWACHATPROPERTIES", "ZCHATSESSION"):
                return (f"COALESCE((SELECT MAX(p.{col}) FROM ZWACHATPROPERTIES p WHERE p.ZCHATSESSION = c.Z_PK), 0)")
        return "0"

    def chats(self, unread_only: bool = False, limit: int = 30) -> list[dict]:
        """ALL chats (read, unread and archived), newest first, with flags for the unread list: archived, muted,
        channel, and how many messages the user sent there (their own history = a known recipient)."""
        self.check()
        h = self.has
        name = "ZPARTNERNAME" if h("ZWACHATSESSION", "ZPARTNERNAME") else "NULL"
        unread = "COALESCE(ZUNREADCOUNT, 0)" if h("ZWACHATSESSION", "ZUNREADCOUNT") else "0"
        stype = "ZSESSIONTYPE" if h("ZWACHATSESSION", "ZSESSIONTYPE") else "NULL"
        last = ("ZLASTMESSAGEDATE" if h("ZWACHATSESSION", "ZLASTMESSAGEDATE") else
                "(SELECT MAX(ZMESSAGEDATE) FROM ZWAMESSAGE m WHERE m.ZCHATSESSION = c.Z_PK)")
        archived = "COALESCE(ZARCHIVED, 0)" if h("ZWACHATSESSION", "ZARCHIVED") else "0"
        mine = "(SELECT COUNT(*) FROM ZWAMESSAGE m WHERE m.ZCHATSESSION = c.Z_PK AND m.ZISFROMME = 1)"
        alive = " AND COALESCE(ZREMOVED, 0) = 0" if h("ZWACHATSESSION", "ZREMOVED") else ""
        rows = self._query(f"SELECT Z_PK, ZCONTACTJID, {name}, {unread}, {stype}, {last}, {archived}, "
                           f"{self._mute_expr()}, {mine} FROM ZWACHATSESSION c WHERE ZCONTACTJID IS NOT NULL{alive} "
                           "ORDER BY 6 DESC")
        names = self._names()
        now_mac = datetime.now(timezone.utc).timestamp() - MAC_EPOCH
        out = []
        for pk, jid, nm, n_unread, st, ts, arch, mute, sent_by_me in rows:
            if st in (2, 3) or (jid or "").endswith("@status") or (jid or "").endswith("@broadcast"):
                continue  # broadcast lists and status updates are not chats
            if unread_only and not n_unread:
                continue
            channel = (jid or "").endswith("@newsletter")
            group = self._is_group(jid, st) or channel
            try:
                muted = float(mute or 0) > now_mac or float(mute or 0) < 0  # a future end date, or "always" (-1)
            except (TypeError, ValueError):
                muted = False
            out.append({"id": pk, "jid": jid, "name": nm or names.get(jid) or phone_of(jid) or jid, "group": group,
                        "phone": "" if group else phone_of(jid), "unread": int(n_unread or 0), "last": mac_time(ts),
                        "members": self.member_count(pk) if group and not channel else 0, "archived": bool(arch),
                        "muted": muted, "channel": channel, "sent_by_me": int(sent_by_me or 0)})
            if len(out) >= limit:
                break
        return out

    def member_count(self, chat_id: int) -> int:
        if not self.has("ZWAGROUPMEMBER", "ZCHATSESSION"):
            return 0
        active = " AND COALESCE(ZISACTIVE, 1) = 1" if self.has("ZWAGROUPMEMBER", "ZISACTIVE") else ""
        return int(self._query(f"SELECT COUNT(*) FROM ZWAGROUPMEMBER WHERE ZCHATSESSION = ?{active}", (chat_id,))[0][0])

    # ------------------------------------------------------------------ messages
    def _select(self) -> str:
        h = self.has
        kind = "COALESCE(m.ZMESSAGETYPE, 0)" if h("ZWAMESSAGE", "ZMESSAGETYPE") else (
            "CASE WHEN m.ZMEDIAITEM IS NOT NULL THEN 1 ELSE 0 END" if h("ZWAMESSAGE", "ZMEDIAITEM") else "0")
        member = ("(SELECT g.ZMEMBERJID FROM ZWAGROUPMEMBER g WHERE g.Z_PK = m.ZGROUPMEMBER)"
                  if h("ZWAMESSAGE", "ZGROUPMEMBER") and h("ZWAGROUPMEMBER", "ZMEMBERJID") else "NULL")
        frm = "m.ZFROMJID" if h("ZWAMESSAGE", "ZFROMJID") else "NULL"
        push = "m.ZPUSHNAME" if h("ZWAMESSAGE", "ZPUSHNAME") else "NULL"
        media = h("ZWAMESSAGE", "ZMEDIAITEM") and h("ZWAMEDIAITEM", "Z_PK")
        local = ("(SELECT mi.ZMEDIALOCALPATH FROM ZWAMEDIAITEM mi WHERE mi.Z_PK = m.ZMEDIAITEM)"
                 if media and h("ZWAMEDIAITEM", "ZMEDIALOCALPATH") else "NULL")
        title = ("(SELECT mi.ZTITLE FROM ZWAMEDIAITEM mi WHERE mi.Z_PK = m.ZMEDIAITEM)"
                 if media and h("ZWAMEDIAITEM", "ZTITLE") else "NULL")
        return (f"SELECT m.Z_PK, m.ZCHATSESSION, m.ZISFROMME, m.ZTEXT, m.ZMESSAGEDATE, {kind}, {member}, {frm}, "
                f"{push}, c.ZCONTACTJID, {local}, {title} FROM ZWAMESSAGE m "
                f"JOIN ZWACHATSESSION c ON c.Z_PK = m.ZCHATSESSION")

    def media_file(self, rel: str | None) -> str:
        """The photo's file on disk (looked up, never assumed: next to the database, under Message/), '' if it isn't
        there. Only ever READ (OCR / a description the user asked for): never moved, changed or sent."""
        if not rel:
            return ""
        base = self.path.parent.resolve()
        for cand in (base / "Message" / rel, base / rel):
            try:
                c = cand.resolve()
            except OSError:
                continue
            if c.is_file() and base in c.parents:
                return str(c)
        return ""

    def _row(self, r, names: dict[str, str], chat_names: dict[int, str]) -> dict:
        pk, chat, from_me, text, ts, kind, member, frm, push, chat_jid, local, title = r
        group = (chat_jid or "").endswith("@g.us")
        sender_jid = "" if from_me else (member or (frm if frm and not frm.endswith("@g.us") else "") or
                                          ("" if group else chat_jid))
        sender = "you" if from_me else (names.get(sender_jid) or push or phone_of(sender_jid) or
                                         ("" if group else chat_names.get(chat, "")) or "someone")
        k = KINDS.get(int(kind or 0), "media")
        item = {"id": pk, "chat_id": chat, "chat": chat_names.get(chat, ""), "group": group, "from_me": bool(from_me),
                "sender": sender, "sender_phone": phone_of(sender_jid), "date": mac_time(ts), "kind": k}
        # media and voice notes: listed by type only (a document's NAME at most), never opened
        item["text"] = (text or "") if k in ("text", "link") else (f"[{k}: {text}]" if k == "document" and text
                                                                    else f"[{k}]")
        if k == "photo" and local:  # a path for READ-ONLY OCR / a description on request; never shown or sent
            path = self.media_file(local)
            if path:
                item["media_path"] = path
        if k == "sticker" and title and not str(title).isascii():
            item["sticker_emoji"] = str(title)[:8]
        return item

    def _chat_names(self) -> dict[int, str]:
        return {c["id"]: c["name"] for c in self.chats(limit=10_000)}

    def messages(self, chat_id: int, limit: int = 30, since: str = "", until: str = "") -> list[dict]:
        """The newest `limit` messages of one chat (oldest first), optionally only between `since` and `until`."""
        self.check()
        where, args = "WHERE m.ZCHATSESSION = ?", [chat_id]
        if since:
            where += " AND m.ZMESSAGEDATE >= ?"
            args.append(_to_mac(since))
        if until:
            where += " AND m.ZMESSAGEDATE < ?"
            args.append(_to_mac(until))
        rows = self._query(f"{self._select()} {where} ORDER BY m.ZMESSAGEDATE DESC LIMIT ?", args + [limit])
        names, chats = self._names(), self._chat_names()
        return [self._row(r, names, chats) for r in reversed(rows)]

    def search(self, text: str = "", sender_phone: str = "", since: str = "", limit: int = 20) -> list[dict]:
        """Messages containing `text` (any chat) and/or from one person, newest first."""
        self.check()
        where, args = ["1 = 1"], []
        if text:
            where.append("m.ZTEXT LIKE ?")
            args.append(f"%{text}%")
        if since:
            where.append("m.ZMESSAGEDATE >= ?")
            args.append(_to_mac(since))
        rows = self._query(f"{self._select()} WHERE {' AND '.join(where)} ORDER BY m.ZMESSAGEDATE DESC LIMIT ?",
                           args + [max(limit * 5, 50) if sender_phone else limit])
        names, chats = self._names(), self._chat_names()
        out = [self._row(r, names, chats) for r in rows]
        if sender_phone:
            want = "".join(ch for ch in sender_phone if ch.isdigit())
            out = [m for m in out if want and "".join(ch for ch in m["sender_phone"] if ch.isdigit()) == want]
        return out[:limit]

    def sent(self, limit: int = 300) -> list[dict]:
        """The user's own text messages, newest first (for the writing-style profile, with permission)."""
        self.check()
        kind = " AND COALESCE(m.ZMESSAGETYPE, 0) = 0" if self.has("ZWAMESSAGE", "ZMESSAGETYPE") else ""
        rows = self._query(f"{self._select()} WHERE m.ZISFROMME = 1 AND m.ZTEXT IS NOT NULL AND m.ZTEXT != ''{kind} "
                           "ORDER BY m.ZMESSAGEDATE DESC LIMIT ?", (limit,))
        names, chats = self._names(), self._chat_names()
        out = []
        for r in rows:
            item = self._row(r, names, chats)
            item["to"] = r[9]
            out.append(item)
        return out


def _to_mac(iso: str) -> float:
    d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp() - MAC_EPOCH


def access_status() -> str:
    """'granted' / 'no_access' / 'missing' / 'layout' / 'error' (reads table NAMES only)."""
    try:
        ChatDB().check()
        return "granted"
    except DbUnavailable as e:
        return e.kind
