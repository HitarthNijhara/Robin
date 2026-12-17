"""A FAKE WhatsApp database for tests and benchmarks, built from fixtures/whatsapp/chats.json with the same table
layout as the Mac app's (Core Data tables ZWACHATSESSION, ZWAMESSAGE, ZWAGROUPMEMBER, ZWAPROFILEPUSHNAME,
ZWAMEDIAITEM), or an OLDER layout variant (no chat type / unread count / message type / group-member link) to prove
that columns are looked up, not assumed. Never the real database.
"""

import json
import sqlite3
import time
from pathlib import Path

MAC_EPOCH = 978307200
FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "whatsapp" / "chats.json"
TYPES = {"text": 0, "image": 1, "video": 2, "voice": 3, "document": 8, "sticker": 15}


def jid(phone: str) -> str:
    return "".join(ch for ch in phone if ch.isdigit()) + "@s.whatsapp.net"


def build(path: str | Path, layout: str = "current", now: float | None = None, fixture: Path = FIXTURE) -> Path:
    """Write a fake database at `path` (replaced if it exists). Returns the path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    data = json.loads(fixture.read_text())
    now = time.time() if now is None else now
    old = layout == "older"
    conn = sqlite3.connect(path)
    c = conn.cursor()
    c.execute("CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZCONTACTJID TEXT, ZPARTNERNAME TEXT, "
              + ("ZLASTMESSAGEDATE REAL" if old else "ZUNREADCOUNT INTEGER, ZSESSIONTYPE INTEGER, ZLASTMESSAGEDATE "
                 "REAL, ZARCHIVED INTEGER, ZREMOVED INTEGER") + ")")
    c.execute("CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZISFROMME INTEGER, "
              "ZFROMJID TEXT, ZTOJID TEXT, ZTEXT TEXT, ZMESSAGEDATE REAL, ZPUSHNAME TEXT, ZMEDIAITEM INTEGER"
              + ("" if old else ", ZMESSAGETYPE INTEGER, ZGROUPMEMBER INTEGER, ZSTARRED INTEGER") + ")")
    c.execute("CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZMEMBERJID TEXT, "
              "ZCONTACTNAME TEXT" + ("" if old else ", ZISACTIVE INTEGER") + ")")
    c.execute("CREATE TABLE ZWAPROFILEPUSHNAME (Z_PK INTEGER PRIMARY KEY, ZJID TEXT, ZPUSHNAME TEXT)")
    c.execute("CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMESSAGE INTEGER, ZTITLE TEXT"
              + ("" if old else ", ZMEDIALOCALPATH TEXT") + ")")
    c.execute("CREATE TABLE Z_METADATA (Z_VERSION INTEGER, Z_UUID TEXT, Z_PLIST BLOB)")
    if not old:  # mute info lives in a chat-properties table in this layout
        c.execute("CREATE TABLE ZWACHATPROPERTIES (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, "
                  "ZMUTEEXPIRATIONDATE REAL)")
    names = {jid(x["phone"]): x["name"] for x in data["contacts"]}
    for j, n in names.items():
        c.execute("INSERT INTO ZWAPROFILEPUSHNAME (ZJID, ZPUSHNAME) VALUES (?, ?)", (j, n.split()[0]))
    me = jid(data["me"]["phone"])
    for i, chat in enumerate(data["chats"], 1):
        group = bool(chat.get("group")) or bool(chat.get("channel"))
        cjid = (f"1203630000000099{i:02d}@newsletter" if chat.get("channel") else
                f"1203630000000000{i:02d}@g.us" if group else
                f"9900000000{i:02d}@lid" if chat.get("lid") else jid(chat["phone"]))  # newer 1:1 chats: …@lid
        last = max(m["mins_ago"] for m in chat["messages"])
        newest = now - min(m["mins_ago"] for m in chat["messages"]) * 60 - MAC_EPOCH
        if old:
            c.execute("INSERT INTO ZWACHATSESSION (Z_PK, ZCONTACTJID, ZPARTNERNAME, ZLASTMESSAGEDATE) VALUES "
                      "(?, ?, ?, ?)", (i, cjid, chat["name"], newest))
        else:
            c.execute("INSERT INTO ZWACHATSESSION VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                      (i, cjid, chat["name"], chat.get("unread", 0), 1 if group else 0, newest,
                       int(bool(chat.get("archived")))))
            if chat.get("muted"):  # muted for a year
                c.execute("INSERT INTO ZWACHATPROPERTIES (ZCHATSESSION, ZMUTEEXPIRATIONDATE) VALUES (?, ?)",
                          (i, now - MAC_EPOCH + 365 * 86400))
        members = {}
        for k in range(int(chat.get("member_count", 0))):  # a big group: generated members (no real numbers)
            c.execute("INSERT INTO ZWAGROUPMEMBER (ZCHATSESSION, ZMEMBERJID, ZCONTACTNAME) VALUES (?, ?, ?)",
                      (i, f"9100000{i:02d}{k:04d}@s.whatsapp.net", ""))
        for phone in chat.get("members", []):
            c.execute("INSERT INTO ZWAGROUPMEMBER (ZCHATSESSION, ZMEMBERJID, ZCONTACTNAME" + ("" if old else
                      ", ZISACTIVE") + ") VALUES (?, ?, ?" + ("" if old else ", 1") + ")",
                      (i, jid(phone), names.get(jid(phone), "")))
            members[phone] = c.lastrowid
        for m in chat["messages"]:
            from_me = bool(m.get("from_me"))
            sender = me if from_me else (jid(m["from"]) if group else cjid)
            ts = now - m["mins_ago"] * 60 - MAC_EPOCH
            kind = TYPES[m.get("kind", "text")]
            media = None
            text = m.get("text") or None
            if kind and m.get("media") and not old:  # a FAKE media file next to the fake database (Message/…)
                f = path.parent / "Message" / m["media"]
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(m.get("media_bytes", "fake image").encode() if isinstance(m.get("media_bytes", ""), str)
                              else m["media_bytes"])
                c.execute("INSERT INTO ZWAMEDIAITEM (ZTITLE, ZMEDIALOCALPATH) VALUES (?, ?)",
                          (m.get("emoji") or text or "media", m["media"]))
                media = c.lastrowid
            elif kind:
                c.execute("INSERT INTO ZWAMEDIAITEM (ZTITLE) VALUES (?)", (m.get("emoji") or text or "media",))
                media = c.lastrowid
                text = text if kind == 8 else None
            frm = None if from_me else (cjid if group else cjid)
            if old:
                c.execute("INSERT INTO ZWAMESSAGE (ZCHATSESSION, ZISFROMME, ZFROMJID, ZTOJID, ZTEXT, ZMESSAGEDATE, "
                          "ZPUSHNAME, ZMEDIAITEM) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (i, int(from_me), frm, cjid if from_me else me, text, ts,
                           None if from_me or not group else names.get(sender, "").split()[0], media))
            else:
                c.execute("INSERT INTO ZWAMESSAGE (ZCHATSESSION, ZISFROMME, ZFROMJID, ZTOJID, ZTEXT, ZMESSAGEDATE, "
                          "ZPUSHNAME, ZMEDIAITEM, ZMESSAGETYPE, ZGROUPMEMBER, ZSTARRED) VALUES "
                          "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                          (i, int(from_me), frm, cjid if from_me else me, text, ts, None, media, kind,
                           members.get(m.get("from", "")) if group and not from_me else None))
        del last
    conn.commit()
    conn.close()
    return path


def own_phone(fixture: Path = FIXTURE) -> str:
    return json.loads(fixture.read_text())["me"]["phone"]
