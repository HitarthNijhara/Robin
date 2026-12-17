"""Fake Mail backend for tests (and servers started with ROBIN_MAIL_FAKE=<state.json>): same methods as
AppleMailBackend, no Mail app, no osascript, no real email. The mailbox comes from fixtures/mail/mailbox.json
(100% fake) and every draft/send is recorded in the state file so a test can look inside the server process."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mail_errors import MailError, MailTimeout

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "mail" / "mailbox.json"


def _when(m: dict, now: datetime) -> str:
    if m.get("date"):
        return m["date"]
    delta = timedelta(hours=m.get("hours_ago", 0), days=m.get("days_ago", 0))
    return (now - delta).isoformat()


SENT_RE = ("sent", "sent items", "sent messages", "sent mail")


class FakeMailBackend:
    """Knobs to simulate a slow / stuck Mail (for the style setup):
    extra_sent      add N more (fake) sent emails to the college account
    index_timeouts  the first N Sent-folder listings time out (a large N = always)
    batch_timeouts  these batch calls (1-based) time out
    seconds_per_email  each email read advances `self.clock` (a fake clock) by this much
    not_downloaded  this many sent emails have no text yet (Mail hasn't downloaded them)
    """

    def __init__(self, state_file: str | Path | None = None, fixture: Path = FIXTURE, permission: bool = True,
                 extra_sent: int = 0, index_timeouts: int = 0, batch_timeouts: set[int] | None = None,
                 seconds_per_email: float = 0.0, not_downloaded: int = 0):
        self.state_file = Path(state_file) if state_file else None
        self.permission = permission
        self.index_timeouts = index_timeouts
        self.batch_timeouts = set(batch_timeouts or ())
        self.seconds_per_email = seconds_per_email
        self.now = 0.0
        self.batch_calls = 0
        self.touched_folders: set[tuple[str, str]] = set()
        if self.state_file and self.state_file.exists():
            self.state = json.loads(self.state_file.read_text())
        else:
            now = datetime.now(timezone.utc)
            raw = json.loads(Path(fixture).read_text())
            self.state = {"accounts": raw["accounts"], "drafts": [], "outbox": [], "next_outgoing": 1}
            for box in ("inbox", "sent"):
                self.state[box] = [{**m, "box": box, "date": _when(m, now)} for m in raw[box]]
            self._save()
        self.calls: list[tuple] = []
        now = datetime.now(timezone.utc)
        for i in range(extra_sent):
            self.state["sent"].append({
                "id": 3000 + i, "box": "sent", "sender": "Sam Test <sam.test@example.edu>",
                "subject": f"Lab {i % 9 + 1} question", "to": ["alex.ta@example.edu"],
                "date": (now - timedelta(days=20 + i, hours=i % 7)).isoformat(),
                "content": "" if i < not_downloaded else
                f"Hi Alex,\n\nCould you check lab {i % 9 + 1} once? I uploaded it to the folder.\n\nThanks,\nSam Test"})

    def clock(self) -> float:
        return self.now

    def _save(self):
        if self.state_file:
            self.state_file.write_text(json.dumps(self.state))

    def _check(self):
        if not self.permission:
            raise MailError("Robin isn't allowed to control Mail yet. Fix: System Settings → Privacy & Security → "
                            "Automation → the app you run Robin in → turn on Mail.")

    @staticmethod
    def _head(m: dict) -> dict:
        return {"id": m["id"], "box": m["box"], "subject": m.get("subject", ""), "sender": m.get("sender", ""),
                "date": m["date"], "read": bool(m.get("read", m["box"] == "sent")), "replied": bool(m.get("replied")),
                "flagged": bool(m.get("flagged")), "to": list(m.get("to") or [])}

    # ------------------------------------------------------------------ status
    def status(self, days: int = 7) -> dict:
        self._check()
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        recent = sorted(m["date"] for m in self.state["inbox"] if datetime.fromisoformat(m["date"]) > cutoff)
        return {"accounts": self.state["accounts"], "recent": len(recent), "newest": recent[-1] if recent else ""}

    # ------------------------------------------------------------------ reading
    def headers(self, box="inbox", days=30, unread=False, text="", sender="", content=False, ids=None):
        self._check()
        self.calls.append(("headers", box, days, unread, text, sender))
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        out = []
        for m in self.state[box]:
            if ids:
                if m["id"] not in ids:
                    continue
            elif datetime.fromisoformat(m["date"]) <= cutoff:
                continue
            if unread and m.get("read", box == "sent"):
                continue
            if text:
                hay = f"{m.get('subject', '')} {m.get('sender', '')}" + (f" {m.get('content', '')}" if content else "")
                if text.lower() not in hay.lower():
                    continue
            if sender and sender.lower() not in m.get("sender", "").lower():
                continue
            out.append(self._head(m))
        return out

    def contents(self, box, ids, max_chars=4000):
        self._check()
        return {str(m["id"]): m.get("content", "")[:max_chars] for m in self.state[box] if m["id"] in ids}

    def message(self, mid):
        self._check()
        for box in ("inbox", "sent"):
            for m in self.state[box]:
                if m["id"] == int(mid):
                    return {**self._head(m), "content": m.get("content", ""), "cc": m.get("cc", []),
                            "attachments": m.get("attachments", [])}
        return None

    def spotlight_ok(self) -> bool:
        return True

    def spotlight_ids(self, query, sender="", days=30, limit=40):
        self.calls.append(("spotlight", query, sender, days))
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        words = [w.lower() for w in query.split() if len(w) > 1]
        out = []
        for box in ("inbox", "sent"):
            for m in self.state[box]:
                if datetime.fromisoformat(m["date"]) <= cutoff:
                    continue
                hay = f"{m.get('subject', '')} {m.get('sender', '')} {m.get('content', '')}".lower()
                if all(w in hay for w in words) and (not sender or sender.lower() in m.get("sender", "").lower()):
                    out.append(m["id"])
        return out[:limit]

    # ------------------------------------------------------------------ own Sent folders (style profile)
    def _sent_of(self, path: str, emails: list[str]) -> list[dict]:
        return [m for m in self.state["sent"] if any(e in m.get("sender", "").lower() for e in emails)]

    def sent_boxes(self, own):
        self._check()
        out = []
        for a in self.state["accounts"]:
            emails = [e.lower() for e in a["emails"]]
            if own and not set(own) & set(emails):
                continue
            for f in a.get("folders", []):
                if f.split("/")[-1].lower() in SENT_RE:
                    out.append({"account": a["name"], "path": f, "emails": emails})
        return out

    def _box_emails(self, account, path):
        self.touched_folders.add((account, path))
        if path.split("/")[-1].lower() not in SENT_RE:
            raise AssertionError(f"read a folder that isn't a Sent folder: {path}")
        return next(a["emails"] for a in self.state["accounts"] if a["name"] == account)

    def sent_index(self, account, path, days, timeout=60):
        self._check()
        emails = self._box_emails(account, path)
        if self.index_timeouts > 0:
            self.index_timeouts -= 1
            raise MailTimeout(f"Mail didn't answer within {timeout} seconds")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        return [[m["id"], m["date"]] for m in self._sent_of(path, emails)
                if datetime.fromisoformat(m["date"]) > cutoff]

    def sent_batch(self, account, path, ids, timeout=90):
        self._check()
        emails = self._box_emails(account, path)
        self.batch_calls += 1
        if self.batch_calls in self.batch_timeouts:
            raise MailTimeout(f"Mail didn't answer within {timeout} seconds")
        rows = [m for m in self._sent_of(path, emails) if m["id"] in ids]
        self.now += self.seconds_per_email * len(rows)
        return [{"id": m["id"], "subject": m.get("subject", ""), "date": m["date"], "to": m.get("to", []),
                 "content": m.get("content", "")} for m in rows]

    # ------------------------------------------------------------------ writing
    def outgoing(self, action: str, draft: dict) -> dict:
        self._check()
        oid = int(draft.get("outgoing_id") or 0)
        rec = next((d for d in self.state["drafts"] if d["outgoing_id"] == oid), None) if oid else None
        if rec is None or draft.get("recreate"):
            oid = self.state["next_outgoing"]
            self.state["next_outgoing"] += 1
            rec = {"outgoing_id": oid}
            self.state["drafts"].append(rec)
        rec.update({k: draft.get(k) for k in ("to", "cc", "subject", "body", "sender", "reply_to", "forward_of")})
        if action == "send":
            self.state["outbox"].append(dict(rec))
            self.state["drafts"].remove(rec)
            self._save()
            return {"status": "sent", "outgoing_id": oid}
        self._save()
        return {"status": "saved", "outgoing_id": oid}
