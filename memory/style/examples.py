"""Example-based drafting: the few messages the user ACTUALLY sent that are most like the one being written
(same person first, then same recipient type and purpose). They go into the drafting prompt as style examples.

Samples live in the shared `message` table (channel 'email', direction 'out'; `data` holds subject + recipient
type). That table is also how the safety gate knows who the user has written to before. Pure Python similarity
(words + character trigrams), no model, microseconds.

Sent emails that look AI-written (memory/style/aiisms.judge) are picked last; short ones the user clearly typed are
preferred. Step 6 stores WhatsApp samples the same way (channel 'whatsapp') and retrieves them with channel=.
"""

import json
import math
import re
from collections import Counter

from core.mail.text import strip_quoted
from memory.style import aiisms

AI_PENALTY = 5.0  # an AI-looking email is picked only if nothing typed is left (even same person, +3, loses)
TYPED_BONUS = 0.75

PURPOSES = {
    "extension": r"\bextension|extend|more time|submit (?:it )?(?:by|late)|late submission",
    "request": r"\b(?:could|can|may) (?:i|you)|request|please (?:let|send|share|check)|need\b",
    "thanks": r"\bthank(?:s| you)\b",
    "apology": r"\bsorry|apologi",
    "meeting": r"\bmeet|office hours|appointment|call\b",
    "question": r"\?|doubt|question|confus",
    "update": r"\buploaded|submitted|done|finished|sent\b",
    "absence": r"\bunwell|sick|absent|miss(?:ed)? (?:the )?class|leave\b",
}


def purposes(text: str) -> set[str]:
    return {k for k, rx in PURPOSES.items() if re.search(rx, text or "", re.I)}


def _feats(text: str) -> Counter:
    w = re.findall(r"[a-z0-9']+", (text or "").lower())
    f = Counter(f"w:{x}" for x in w if len(x) > 2)
    for x in w:
        p = f" {x} "
        f.update(f"c:{p[i:i + 3]}" for i in range(len(p) - 2))
    return f


def _cos(a: Counter, b: Counter) -> float:
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    if not dot:
        return 0.0
    return dot / (math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values())))


def store_samples(db, samples: list[dict], source: str = "style", channel: str = "email") -> int:
    """Save sent emails / pasted samples as outgoing messages (replaces earlier style samples of that channel)."""
    with db.conn:
        db.conn.execute("DELETE FROM message WHERE channel = ? AND direction = 'out' AND source = ?", (channel, source))
        for s in samples:
            body = strip_quoted(s.get("body") or "").strip()
            if not body:
                continue
            data = {"subject": s.get("subject", ""), "type": s.get("type", "other")}
            db.conn.execute("INSERT INTO message (channel, direction, counterpart, body, sent_at, data, source) "
                            "VALUES (?, 'out', ?, ?, ?, ?, ?)",
                            (channel, (s.get("to") or "").lower(), body[:6000], s.get("date", ""), json.dumps(data),
                             source))
    return db.conn.execute("SELECT COUNT(*) FROM message WHERE channel = ? AND direction = 'out' AND source = ?",
                           (channel, source)).fetchone()[0]


def stored_samples(db, source: str = "style") -> list[dict]:
    """The saved style samples (all channels), for rebuilding the profile without reading mail again."""
    out = []
    for r in db.conn.execute("SELECT channel, counterpart, body, data FROM message WHERE direction = 'out' AND "
                             "source = ? AND body IS NOT NULL ORDER BY id", (source,)).fetchall():
        try:
            data = json.loads(r["data"] or "{}")
        except ValueError:
            data = {}
        out.append({"body": r["body"], "type": data.get("type", "other"), "subject": data.get("subject", ""),
                    "to": r["counterpart"] or "", "channel": r["channel"]})
    return out


def sample_count(db) -> int:
    return db.conn.execute("SELECT COUNT(*) FROM message WHERE channel = 'email' AND direction = 'out'").fetchone()[0]


def retrieve(db, *, to: str = "", rtype: str = "", purpose: str = "", k: int = 4, max_words: int = 120,
             channel: str = "email", tone: str = "my-typing") -> list[dict]:
    """The k most similar messages the user sent: same person +3, same recipient type +1.5, same purpose +1 each,
    text similarity up to +2; AI-looking emails -5, short ones clearly typed by the user +0.75. Bodies trimmed to
    `max_words`."""
    rows = db.conn.execute("SELECT counterpart, body, data FROM message WHERE channel = ? AND direction = 'out' "
                           "AND body IS NOT NULL ORDER BY id DESC LIMIT 400", (channel,)).fetchall()
    lengths = sorted(len(r["body"].split()) for r in rows)
    typical = lengths[len(lengths) // 2] if lengths else 0
    want = _feats(purpose)
    want_p = purposes(purpose)
    scored = []
    for r in rows:
        try:
            data = json.loads(r["data"] or "{}")
        except ValueError:
            data = {}
        text = f"{data.get('subject', '')}\n{r['body']}"
        score = 2 * _cos(want, _feats(text))
        if to and (r["counterpart"] or "").lower() == to.lower():
            score += 3
        if rtype and data.get("type") == rtype:
            score += 1.5
        score += len(want_p & purposes(text))
        kind, _ = aiisms.judge(r["body"], typical)
        if tone != "polished" or channel != "email":  # polished: AI-assisted emails ARE their email voice
            score += -AI_PENALTY if kind == "ai" else TYPED_BONUS if kind == "typed" else 0.0
        scored.append((score, r, data, kind))
    scored.sort(key=lambda x: -x[0])
    out = []
    for score, r, data, kind in scored[:k]:
        words = r["body"].split()
        body = r["body"] if len(words) <= max_words else " ".join(words[:max_words]) + " …"
        out.append({"to_type": data.get("type", "other"), "subject": data.get("subject", ""), "body": body,
                    "same_person": bool(to) and (r["counterpart"] or "").lower() == to.lower(),
                    "score": round(score, 2), "kind": kind})
    return out
