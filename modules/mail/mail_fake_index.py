"""A FAKE Mail data folder for tests and benchmarks: an "Envelope Index" with the same table layout as Mail's, built
from fixtures/mail/mailbox.json (100% fake), plus matching fake .emlx files. Never a copy of real mail.

    root = build(tmp_path)                              # V10/MailData/Envelope Index + V10/<account>/<box>.mbox/…
    build(tmp_path, extra_inbox=20000)                  # a big college inbox, for speed tests
    build(tmp_path, layout="old")                       # older layout: flags bitmask, "Mac absolute" dates, no summary
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "mail" / "mailbox.json"
COLLEGE = "11111111-AAAA-4AAA-8AAA-000000000001"
GOOGLE = "22222222-BBBB-4BBB-8BBB-000000000002"
STORE = "33333333-CCCC-4CCC-8CCC-000000000003"
BOXES = [  # (account, scheme, path)
    (COLLEGE, "ews", "Inbox"), (COLLEGE, "ews", "Sent Items"), (COLLEGE, "ews", "Archive"),
    (GOOGLE, "imap", "INBOX"), (GOOGLE, "imap", "[Gmail]/Sent Mail"), (GOOGLE, "imap", "[Gmail]/All Mail"),
]
PLIST = (b'<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict><key>flags</key><integer>0</integer>'
         b'</dict></plist>\n')
SCHEMA = """
CREATE TABLE subjects (ROWID INTEGER PRIMARY KEY, subject TEXT, normalized_subject TEXT);
CREATE TABLE addresses (ROWID INTEGER PRIMARY KEY, address TEXT, comment TEXT);
CREATE TABLE mailboxes (ROWID INTEGER PRIMARY KEY, url TEXT, total_count INTEGER, unread_count INTEGER);
CREATE TABLE summaries (ROWID INTEGER PRIMARY KEY, summary TEXT);
CREATE TABLE recipients (ROWID INTEGER PRIMARY KEY, message INTEGER, address INTEGER, type INTEGER, position INTEGER);
CREATE TABLE messages (ROWID INTEGER PRIMARY KEY, message_id INTEGER, sender INTEGER, subject_prefix TEXT,
    subject INTEGER, summary INTEGER, date_sent INTEGER, date_received INTEGER, mailbox INTEGER, flags INTEGER,
    read INTEGER, flagged INTEGER, deleted INTEGER, conversation_id INTEGER);
CREATE INDEX date_index ON messages(mailbox, date_received);
CREATE INDEX recipients_message ON recipients(message);
"""
SCHEMA_OLD = """
CREATE TABLE subjects (ROWID INTEGER PRIMARY KEY, subject TEXT);
CREATE TABLE addresses (ROWID INTEGER PRIMARY KEY, address TEXT, comment TEXT);
CREATE TABLE mailboxes (ROWID INTEGER PRIMARY KEY, url TEXT);
CREATE TABLE recipients (ROWID INTEGER PRIMARY KEY, message INTEGER, address INTEGER, type INTEGER, position INTEGER);
CREATE TABLE messages (ROWID INTEGER PRIMARY KEY, sender INTEGER, subject INTEGER, date_sent INTEGER,
    date_received INTEGER, mailbox INTEGER, flags INTEGER);
CREATE INDEX date_index ON messages(mailbox, date_received);
"""


def _url(acc: str, scheme: str, path: str) -> str:
    from urllib.parse import quote

    return f"{scheme}://{acc}/{quote(path)}"


def mbox(root: Path, acc: str, path: str) -> Path:
    return root / "V10" / acc / Path(*[p + ".mbox" for p in path.split("/")])


def emlx_file(root: Path, acc: str, path: str, rowid: int, partial: bool = False) -> Path:
    n = rowid // 1000
    sub = Path("Data", *list(str(n))[::-1], "Messages") if n else Path("Data", "Messages")
    return mbox(root, acc, path) / STORE / sub / f"{rowid}{'.partial' if partial else ''}.emlx"


def write_emlx(file: Path, sender: str, to: list[str], subject: str, when: datetime, text: str, html: bool = False,
               attachment: str = "") -> None:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"], msg["Date"] = sender, ", ".join(to), subject, format_datetime(when)
    if html:
        msg.set_content("<html><body><p>" + text.replace("\n\n", "</p><p>").replace("\n", "<br>") + "</p></body></html>",
                        subtype="html")
    else:
        msg.set_content(text)
    if attachment:
        msg.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf", filename=attachment)
    raw = bytes(msg)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(f"{len(raw)}\n".encode() + raw + PLIST)


def build(root: Path, *, extra_inbox: int = 0, extra_sent: int = 0, layout: str = "v10", html_ids=(110,),
          partial_ids=(), missing_emlx_ids=(), attachments: dict | None = None) -> Path:
    """Build the fake Mail folder under `root`; returns `root` (point ROBIN_MAIL_DIR at it)."""
    root = Path(root)
    data = json.loads(FIXTURE.read_text())
    now = datetime.now(timezone.utc)
    (root / "V10" / "MailData").mkdir(parents=True, exist_ok=True)
    (root / "V9" / "MailData").mkdir(parents=True, exist_ok=True)  # an older, empty version folder: must be ignored
    db = sqlite3.connect(root / "V10" / "MailData" / "Envelope Index")
    db.execute("PRAGMA journal_mode = wal")
    db.executescript(SCHEMA if layout == "v10" else SCHEMA_OLD)
    offset = 978307200 if layout == "old" else 0
    box_id = {}
    for i, (acc, scheme, path) in enumerate(BOXES, 1):
        db.execute("INSERT INTO mailboxes (ROWID, url) VALUES (?, ?)", (i, _url(acc, scheme, path)))
        box_id[(acc, path)] = i
        mbox(root, acc, path).mkdir(parents=True, exist_ok=True)
    addr_ids: dict[str, int] = {}

    def addr(raw: str) -> int:
        from email.utils import parseaddr

        name, a = parseaddr(raw)
        a = a.lower()
        if a not in addr_ids:
            addr_ids[a] = db.execute("INSERT INTO addresses (address, comment) VALUES (?, ?)", (a, name)).lastrowid
        return addr_ids[a]

    attachments = attachments or {103: "end-sem-timetable.pdf"}

    def add(m: dict, acc: str, path: str, kind: str):
        when = m["when"]
        subj = m.get("subject", "")
        prefix = ""
        if layout == "v10" and subj.lower().startswith("re: "):
            prefix, subj = subj[:4], subj[4:]
        sid = db.execute("INSERT INTO subjects (subject) VALUES (?)", (subj,)).lastrowid
        read = 1 if (kind == "sent" or m.get("read")) else 0
        flags = read | (4 if m.get("replied") else 0)
        ts = int(when.timestamp()) - offset
        if layout == "v10":
            sum_id = db.execute("INSERT INTO summaries (summary) VALUES (?)",
                                (m["content"][:120].replace("\n", " "),)).lastrowid
            db.execute("INSERT INTO messages (ROWID, sender, subject_prefix, subject, summary, date_sent, date_received,"
                       " mailbox, flags, read, flagged, deleted) VALUES (?,?,?,?,?,?,?,?,?,?,0,0)",
                       (m["id"], addr(m["sender"]), prefix, sid, sum_id, ts, ts, box_id[(acc, path)], flags, read))
        else:
            db.execute("INSERT INTO messages (ROWID, sender, subject, date_sent, date_received, mailbox, flags) "
                       "VALUES (?,?,?,?,?,?,?)", (m["id"], addr(m["sender"]), sid, ts, ts, box_id[(acc, path)], flags))
        for pos, a in enumerate(m.get("to") or []):
            db.execute("INSERT INTO recipients (message, address, type, position) VALUES (?,?,0,?)",
                       (m["id"], addr(a), pos))
        if m.get("write_emlx", True) and m["id"] not in missing_emlx_ids:
            write_emlx(emlx_file(root, acc, path, m["id"], m["id"] in partial_ids), m["sender"], m.get("to") or [],
                       m.get("subject", ""), when, m["content"], html=m["id"] in html_ids,
                       attachment=attachments.get(m["id"], ""))

    def when(m):
        return now - timedelta(days=m.get("days_ago", 0), hours=m.get("hours_ago", 0))

    for m in data["inbox"]:
        acc = COLLEGE if any(a.endswith("example.edu") for a in m.get("to") or []) else GOOGLE
        add({**m, "when": when(m)}, acc, "Inbox" if acc == COLLEGE else "INBOX", "inbox")
    for m in data["sent"]:
        college = "example.edu" in m["sender"]
        add({**m, "when": when(m)}, COLLEGE if college else GOOGLE, "Sent Items" if college else "[Gmail]/Sent Mail",
            "sent")
    # never to be read: an email in Archive (not an Inbox or Sent folder)
    add({"id": 900, "sender": "Archived <old@example.edu>", "subject": "Archived thing", "to": ["sam.test@example.edu"],
         "content": "ARCHIVE-ONLY TEXT", "when": now - timedelta(days=1), "read": True}, COLLEGE, "Archive", "inbox")
    for i in range(extra_inbox):
        add({"id": 100000 + i, "sender": f"Bulk Sender {i % 50} <bulk{i % 50}@example.edu>",
             "subject": f"Notice {i}", "to": ["sam.test@example.edu"], "content": f"Routine notice number {i}.",
             "when": now - timedelta(minutes=37 * (i + 1)), "read": i % 3 != 0, "write_emlx": i < 60},
            COLLEGE, "Inbox", "inbox")
    for i in range(extra_sent):
        add({"id": 50000 + i, "sender": "Sam Test <sam.test@example.edu>", "subject": f"Lab {i % 9 + 1} question",
             "to": ["alex.ta@example.edu"], "when": now - timedelta(days=20 + i, hours=i % 7),
             "content": f"Hi Alex,\n\nCould you check lab {i % 9 + 1} once? I uploaded it.\n\nThanks,\nSam Test"},
            COLLEGE, "Sent Items", "sent")
    db.commit()
    db.close()
    return root
