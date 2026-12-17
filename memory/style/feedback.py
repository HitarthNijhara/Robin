"""Learn from the user's edits: what they changed in Robin's draft before sending becomes style feedback
("shortened", "removed greeting", "changed 'Dear' to 'Hi'") that the next drafts follow.

Two sources: the revisions they asked for in chat ("make it shorter", "more formal") and, at send time, the
difference between Robin's first version and the version they actually sent.
"""

import re

from memory.style.profile import StyleProfile, parts

# chat revision → the lasting lesson (only the ones that say something about the user's style)
_REQUESTS = [
    (r"\bshort(?:er)?\b|\bless (?:long|wordy)\b|\bconcise\b|\btrim\b|\bcut (?:it )?down\b", "shortened"),
    (r"\blonger\b|\bmore detail", "made longer"),
    (r"\bmore formal\b|\bless casual\b|\bpolite(?:r)?\b|\bprofessional\b", "made more formal"),
    (r"\bless formal\b|\bmore casual\b|\bcasual\b|\bfriendlier\b|\brelaxed\b", "made more casual"),
    (r"\bremove the greeting\b|\bno greeting\b|\bdrop the greeting\b", "removed greeting"),
]

# what each lesson means for the next draft (shown to the drafting model)
GUIDANCE = {
    "shortened": "the user often shortens drafts: write shorter than you think",
    "made longer": "the user often adds detail: don't be too brief",
    "made more formal": "the user often makes drafts more formal",
    "made more casual": "the user often makes drafts more casual",
    "removed greeting": "the user often removes the greeting",
    "removed sign-off": "the user often removes the sign-off",
}


def from_request(change: str) -> list[str]:
    return [note for rx, note in _REQUESTS if re.search(rx, change or "", re.I)]


def _first_word(line: str) -> str:
    m = re.match(r"\s*([A-Za-z']+)", line or "")
    return m.group(1) if m else ""


def from_diff(first: str, final: str, names: tuple[str, ...] = ()) -> tuple[list[str], dict[str, str]]:
    """Compare Robin's first draft with what the user sent. Returns (notes, swaps like {'Dear': 'Hi'})."""
    if not first or not final or first.strip() == final.strip():
        return [], {}
    a, b = parts(first, names), parts(final, names)
    notes: list[str] = []
    swaps: dict[str, str] = {}
    wa, wb = len(a["main"].split()), len(b["main"].split())
    if wa and wb < 0.8 * wa:
        notes.append("shortened")
    elif wa and wb > 1.25 * wa:
        notes.append("made longer")
    if a["greeting"] and not b["greeting"]:
        notes.append("removed greeting")
    elif a["greeting"] and b["greeting"]:
        x, y = _first_word(a["greeting"]), _first_word(b["greeting"])
        if x and y and x.lower() != y.lower():
            notes.append(f"changed '{x}' to '{y}'")
            swaps[x] = y
    if a["signoff"] and not b["signoff"]:
        notes.append("removed sign-off")
    elif a["signoff"] and b["signoff"] and a["signoff"].strip(",. ").lower() != b["signoff"].strip(",. ").lower():
        x, y = a["signoff"].strip(",. "), b["signoff"].strip(",. ")
        notes.append(f"changed '{x}' to '{y}'")
        swaps[x] = y
    return notes, swaps


def apply(profile: StyleProfile, notes: list[str], swaps: dict[str, str] | None = None) -> StyleProfile:
    p = profile.model_copy(deep=True)
    for n in notes:
        p.feedback[n] = p.feedback.get(n, 0) + 1
    for x, y in (swaps or {}).items():
        p.replacements[x] = y
    return p


def guidance(profile: StyleProfile | None) -> list[str]:
    if profile is None:
        return []
    out = []
    for note, count in sorted(profile.feedback.items(), key=lambda kv: -kv[1]):
        if note in GUIDANCE:
            out.append(GUIDANCE[note] + (f" ({count}×)" if count > 1 else ""))
        elif note.startswith("changed "):
            out.append(f"the user {note} before")
    return out[:6]
