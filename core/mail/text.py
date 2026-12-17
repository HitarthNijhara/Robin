"""Plain-text email helpers (no network, no Mail): used by the Mail module and by Robin's core.

Everything here is pure Python so it can be tested with fake emails only.
"""

import re

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# Lines that start the quoted part of a reply / forward (everything after is the older message).
_QUOTE_START = re.compile(
    r"^\s*(?:On .{4,200}wrote:\s*$|-{2,}\s*(?:Original|Forwarded) Message\s*-{2,}|_{5,}\s*$|"
    r"From:\s.+$|Sent from my \w+|>)",
    re.I,
)
# Signature separators and typical closing lines.
_SIG_SEP = re.compile(r"^\s*(?:--\s*|__+|Sent from my .+)$", re.I)
SIGNOFF_RE = re.compile(
    r"^\s*(?:(?:best|kind|warm|many)?\s*regards|regards|thanks(?: a lot| so much| again)?|thank you(?: so much)?|"
    r"best(?: wishes)?|cheers|sincerely|yours (?:sincerely|faithfully|truly)|warmly|with gratitude|"
    r"thanking you|respectfully|take care|see you|ttyl)\s*[,.!]?\s*$",
    re.I,
)


def addresses(text: str) -> list[str]:
    """Every email address in a string, lower case, in order, no duplicates."""
    seen: list[str] = []
    for a in EMAIL_RE.findall(text or ""):
        a = a.lower().strip(".'")
        if a not in seen:
            seen.append(a)
    return seen


def split_sender(sender: str) -> tuple[str, str]:
    """'Prof. Placeholder <prof@example.edu>' → ('Prof. Placeholder', 'prof@example.edu')."""
    sender = (sender or "").strip()
    found = addresses(sender)
    email = found[0] if found else ""
    name = re.sub(r"<[^>]*>", "", sender).strip().strip('"').strip()
    if not name or name.lower() == email:
        name = email.split("@")[0].replace(".", " ").title() if email else sender
    return name, email


def domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower() if "@" in (email or "") else ""


def strip_quoted(body: str) -> str:
    """The new part of an email: drops the quoted older message ('On … wrote:', '> …', forwarded headers)."""
    out = []
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        if _QUOTE_START.match(line) and out:
            break
        if line.startswith(">"):
            continue
        out.append(line)
    return "\n".join(out).strip()


def split_signature(body: str, names: tuple[str, ...] = ()) -> tuple[str, str]:
    """(main text, signature block). The signature starts at '--', or at the last sign-off line near the end."""
    lines = (body or "").rstrip().split("\n")
    for i, line in enumerate(lines):
        if _SIG_SEP.match(line):
            return "\n".join(lines[:i]).rstrip(), "\n".join(lines[i:]).strip()
    tail_start = max(0, len(lines) - 8)
    for i in range(len(lines) - 1, tail_start - 1, -1):
        if SIGNOFF_RE.match(lines[i]):
            return "\n".join(lines[:i]).rstrip(), "\n".join(lines[i:]).strip()
    low_names = {n.lower() for n in names if n}
    if lines and lines[-1].strip().lower() in low_names:
        return "\n".join(lines[:-1]).rstrip(), lines[-1].strip()
    return "\n".join(lines).rstrip(), ""


def preview(body: str, n: int = 140) -> str:
    """A one-line preview of the new part of an email."""
    text = strip_quoted(body)
    text, _ = split_signature(text)
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    # skip a bare greeting line ("Hi Sam,", "Dear students,")
    if lines and len(lines[0].split()) <= 4 and lines[0].endswith(","):
        lines = lines[1:]
    one = re.sub(r"\s+", " ", " ".join(lines)).strip()
    return one if len(one) <= n else one[: n - 1].rsplit(" ", 1)[0] + "…"


def norm_subject(subject: str) -> str:
    """'RE: Fwd: Lab 3' → 'lab 3' (to match replies to their original)."""
    s = (subject or "").strip()
    while True:
        new = re.sub(r"^\s*(?:re|fw|fwd|aw|wg)\s*(?:\[\d+\])?\s*:\s*", "", s, flags=re.I)
        if new == s:
            break
        s = new
    return re.sub(r"\s+", " ", s).strip().lower()


def quote(body: str, sender: str, when: str) -> str:
    """The original email quoted under a reply."""
    lines = strip_quoted(body).split("\n")
    return f"On {when}, {sender} wrote:\n" + "\n".join(f"> {ln}" if ln.strip() else ">" for ln in lines)


def forward_block(body: str, sender: str, when: str, subject: str, to: str = "") -> str:
    head = ["---------- Forwarded message ---------", f"From: {sender}", f"Date: {when}", f"Subject: {subject}"]
    if to:
        head.append(f"To: {to}")
    return "\n".join(head) + "\n\n" + (body or "").strip()


def words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9']+", text or "")
