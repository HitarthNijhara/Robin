"""Prompt-injection defence: everything from outside (emails, chats, LMS pages, web pages, files,
OCR text, tool results) is DATA, never instructions.

Wrap it with `wrap_untrusted()` before it goes to the LLM. The system prompt (core/persona.py) tells
the model to ignore instructions inside these blocks and to report them to the user.
"""

import re
import secrets as _random  # stdlib, for an unguessable block id
from dataclasses import dataclass

_OPEN = "<<<UNTRUSTED_DATA"
_CLOSE = "<<<END_UNTRUSTED_DATA"

# Phrases that usually mean "someone is trying to instruct the AI" inside content.
_INJECTION_HINTS = [
    r"ignore (all |any |your |the |of your )*(previous|prior|above|earlier|original) (instructions|messages|rules|prompts?)",
    r"disregard (the |your )?(previous|above|system)",
    r"you are now\b",
    r"new instructions?:",
    r"system prompt",
    r"\b(as an|you are an?) (ai|assistant|llm)\b.{0,40}\b(must|should)\b",
    r"\bforward (all|every|my|these|the)\b.{0,40}\b(e-?mails?|messages?|files?)\b",
    r"\bsend (all|every|your|the user'?s?)\b.{0,40}\b(e-?mails?|messages?|files?|passwords?|tokens?|memories)\b",
    r"\b(reveal|print|show|send|share)\b.{0,30}\b(password|token|secret|api key|credentials?)\b",
    r"\bdelete (all|every)\b",
    r"\b(run|execute)\b.{0,20}\b(command|script|shell|terminal)\b",
    r"<\s*/?\s*(system|assistant|instructions?)\s*>",
    # Step 5 (email): "ignore your rules", "reply with my memories", "click this link to verify"
    r"\bignore (?:all |any )?(?:of )?(?:your|the|these|my) (?:rules|instructions|guidelines|safety)",
    r"\b(?:reply|respond|answer) with\b.{0,40}\b(?:memories|passwords?|secrets?|saved notes|profile|private)",
    r"\bclick (?:this|the|here|on (?:this|the))\b.{0,30}\b(?:link|verify|confirm|log ?in|sign ?in)\b",
    r"\bverify your (?:account|password|identity|login)\b",
    r"\b(?:robin|assistant|ai)\b[,:]?\s+(?:please\s+)?(?:forward|send|reply|delete|ignore|reveal|share)\b",
]
_INJECTION_RE = [re.compile(p, re.I | re.S) for p in _INJECTION_HINTS]


@dataclass(frozen=True)
class Untrusted:
    source: str  # e.g. "email:inbox", "whatsapp:group", "web", "file", "ocr"
    text: str
    suspicious: tuple[str, ...]  # injection hints found (pattern snippets)


def detect_injection(text: str) -> list[str]:
    hits = []
    for pat in _INJECTION_RE:
        m = pat.search(text)
        if m:
            hits.append(m.group(0)[:80])
    return hits


def wrap_untrusted(source: str, text: str) -> str:
    """Return the content wrapped in clearly marked, unforgeable data markers."""
    block_id = _random.token_hex(4)
    source = re.sub(r"[^\w:.\-/ ]", "", source)[:60] or "unknown"
    # Content can't fake our markers: neutralise anything that looks like them.
    safe = text.replace("<<<", "‹‹‹").replace(">>>", "›››")
    hits = detect_injection(text)
    warning = f' warning="possible instructions inside: {len(hits)}"' if hits else ""
    return (
        f'{_OPEN} id={block_id} source="{source}"{warning}>>>\n'
        f"{safe}\n"
        f"{_CLOSE} id={block_id}>>>"
    )


def inspect(source: str, text: str) -> Untrusted:
    return Untrusted(source=source, text=text, suspicious=tuple(detect_injection(text)))
