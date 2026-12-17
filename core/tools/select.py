"""Tool preselection: offer the model only the ~5 tools that fit the message (fewer tools = faster, more accurate).

No LLM call. Two cheap local signals:
  1. keyword tags (a tag appearing in the message is a strong hint)
  2. a tiny "embedding": character trigrams + words of the tool's name/description/tags, compared with
     cosine similarity. Pure Python, no model, no network, microseconds.
Step 3: when NO tool is relevant (general questions, explanations, chat), Robin calls the model without
tools in a single pass: faster, and the model can't wander into a tool it doesn't need. Personal facts
said in passing are caught by memory auto-capture instead.
"""

import math
import re
from collections import Counter

from core.tools.base import Tool

ALWAYS: tuple[str, ...] = ()

# Action words that mean "a tool may be needed" even if no tool's tags match (falls back to offering tools).
_ACTION = re.compile(
    r"\b(?:send|text|message|msg|remind|schedule|book|open|launch|delete|forget|remember|note that|save|email|"
    r"draft|reply|what time|battery|tell (?!me\b|us\b)\w+|let \w+ know)\b",
    re.I,
)


def _features(text: str) -> Counter:
    text = text.lower()
    words = re.findall(r"[a-z0-9']+", text)
    feats = Counter(f"w:{w}" for w in words if len(w) > 2)
    for w in words:
        padded = f" {w} "
        feats.update(f"c:{padded[i:i + 3]}" for i in range(len(padded) - 2))
    return feats


def _cosine(a: Counter, b: Counter) -> float:
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    if not dot:
        return 0.0
    return dot / (math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values())))


# Tool groups (Step 4). Strategy "groups": core + memory are ALWAYS offered (first, fixed order, so Ollama's
# cache of them is reused), plus whichever of these groups the message is about, each in a fixed order.
GROUP_ORDER = ["core", "memory", "calendar", "reminders", "apps", "system", "files", "email"]
ALWAYS_GROUPS = ("core", "memory")
_DAYS = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
GROUP_HINTS = {
    "calendar": re.compile(
        rf"\b(?:calendar|schedule|event|meeting|session|appointment|lecture|class|free|busy|book|block|agenda|"
        rf"what'?s on|what'?s next|cancel|reschedule|move the|{_DAYS}|tomorrow|tonight|next week|this week|"
        rf"at \d|\d\s*(?:am|pm))\b", re.I),
    "reminders": re.compile(r"\b(?:remind|reminder|reminders|to-?do|don'?t let me forget|tick (?:it )?off)\b", re.I),
    "apps": re.compile(r"\b(?:open|launch|quit|close|switch to|app|apps|vs ?code|project|folder|finder|running)\b",
                       re.I),
    "system": re.compile(r"\b(?:volume|louder|quieter|mute|unmute|focus|do not disturb|dnd|wi-?fi|internet|"
                         r"screenshot|dark mode|light mode)\b", re.I),
    "email": re.compile(r"\b(?:e-?mails?|mail|inbox|unread|reply|replied|replies|draft|forward|professors?|"
                        r"prof|TA|send it|cc)\b", re.I),
    "files": re.compile(r"\b(?:file|files|pdf|docx?|document|resume|cv|slides|spreadsheet|photo|find my|where(?:'s| is) "
                        r"my|rename|move)\b", re.I),
}


def groups_for(message: str) -> set[str]:
    return {g for g, rx in GROUP_HINTS.items() if rx.search(message)}


class ToolSelector:
    def __init__(self, tools: list[Tool]):
        self.tools = tools
        self._vecs = {t.name: _features(f"{t.name.replace('_', ' ')} {t.description} {' '.join(t.tags)}")
                      for t in tools}

    @staticmethod
    def tag_hits(message: str, tool: Tool) -> int:
        msg = message.lower()
        return sum(1 for tag in tool.tags if re.search(rf"\b{re.escape(tag.lower())}\b", msg))

    def needs_tools(self, message: str) -> bool:
        """Does any tool plausibly fit this message? (No = answer in one pass, without tools.)"""
        return bool(_ACTION.search(message)) or any(self.tag_hits(message, t) for t in self.tools)

    def score(self, message: str, tool: Tool) -> float:
        return 0.6 * min(self.tag_hits(message, tool), 3) + _cosine(_features(message), self._vecs[tool.name])

    def select(self, message: str, k: int = 5) -> list[Tool]:
        if len(self.tools) <= k:
            return list(self.tools)
        ranked = sorted(self.tools, key=lambda t: self.score(message, t), reverse=True)
        chosen = ranked[:k]
        for name in ALWAYS:
            tool = next((t for t in self.tools if t.name == name), None)
            if tool and tool not in chosen:
                chosen = chosen[: k - 1] + [tool]
        # registry order, so the same selection always produces the same prompt (Ollama's cache can reuse it)
        return [t for t in self.tools if t in chosen]
