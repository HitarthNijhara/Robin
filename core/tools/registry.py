"""The tool registry: built-in Python tools + tools from MCP modules in modules/."""

from core.logs import get_logger
from core.tools.base import Tool
from core.tools.select import ToolSelector

log = get_logger("robin.tools")


class ToolRegistry:
    def __init__(self, tools: list[Tool] | None = None):
        self._tools: dict[str, Tool] = {}
        for t in tools or []:
            self.register(t)

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"two tools are called {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        """Every tool the MODEL may see (hidden helpers like undo/preview excluded)."""
        return [t for t in self._tools.values() if not t.hidden]

    def names(self) -> list[str]:
        return [t.name for t in self.all()]

    # How many tools the model sees per message with the "top5" strategy.
    TOOLS_PER_MESSAGE = 5
    # Up to this many tools, ALL of them are offered on EVERY message, in a fixed order: the tool block in the
    # prompt then never changes and Ollama reuses its cache of it (Step 3, bench/cache_check.py).
    STABLE_MAX = 12
    # Above STABLE_MAX: "all" (Step 4 winner: every tool, fixed order, so the tool block is read once and cached:
    # first word 1.36 s vs 3.10 s for "groups" in bench/cache_check.py), "groups" or "top5".
    STRATEGY = "all"

    def ordered(self, tools: list[Tool]) -> list[Tool]:
        """Group order first (core, memory, calendar…), registry order inside a group: same picks → same prompt."""
        from core.tools.select import GROUP_ORDER

        pos = {t.name: i for i, t in enumerate(self.all())}
        rank = {g: i for i, g in enumerate(GROUP_ORDER)}
        return sorted(tools, key=lambda t: (rank.get(t.group, len(rank)), t.group, pos.get(t.name, 0)))

    def select(self, message: str, *, follow_up: bool = False, recent: list[str] | None = None) -> list[Tool]:
        """Tools for this message. Few tools: all of them, always. Many: by STRATEGY. `follow_up` = a short reply
        right after a tool turn; `recent` = tools used in that turn (their groups stay offered). Logged."""
        from core.tools.select import ALWAYS_GROUPS, groups_for

        tools = self.all()
        if len(tools) <= self.STABLE_MAX or self.STRATEGY == "all":
            chosen = self.ordered(tools)
        elif self.STRATEGY == "groups":
            want = set(ALWAYS_GROUPS) | groups_for(message)
            want |= {t.group for t in tools if t.name in (recent or [])}
            # groups without a built-in hint (future modules: email, whatsapp…) come in on their tools' keywords;
            # known groups also on a strong (multi-word) keyword like "what's on"
            from core.tools.select import GROUP_HINTS

            want |= {t.group for t in tools if t.group not in GROUP_HINTS and t.group not in ALWAYS_GROUPS
                     and ToolSelector.tag_hits(message, t)}
            want |= {t.group for t in tools if t.group in GROUP_HINTS and self._strong_tag(message, t)}
            chosen = self.ordered([t for t in tools if t.group in want])
        else:
            selector = ToolSelector(tools)
            if not follow_up and not selector.needs_tools(message):
                log.info("tools offered: none")
                return []
            chosen = self.ordered(selector.select(message, self.TOOLS_PER_MESSAGE))
        log.info("tools offered: %s", ", ".join(t.name for t in chosen))
        return chosen

    def top(self, message: str, k: int = 5, recent: list[str] | None = None, force: bool = False) -> list[Tool]:
        """Small-context brains (Apple on-device): only the k best tools for this message (+ the ones just used).
        [] when the message needs no tool at all."""
        tools = self.all()
        selector = ToolSelector(tools)
        if not recent and not force and not selector.needs_tools(message):
            log.info("tools offered (small context): none")
            return []
        chosen = selector.select(message, k)
        names = {t.name for t in chosen}
        chosen += [t for t in tools if t.name in (recent or []) and t.name not in names]
        chosen = self.ordered(chosen)
        log.info("tools offered (small context): %s", ", ".join(t.name for t in chosen))
        return chosen

    @staticmethod
    def _strong_tag(message: str, tool: Tool) -> bool:
        """A multi-word tag hit ('what's on', 'vs code') is a strong hint; single common words aren't."""
        import re

        return any(" " in tag and re.search(rf"\b{re.escape(tag.lower())}\b", message.lower()) for tag in tool.tags)


def build_registry(db, *, memory=None, include_modules: bool = True) -> ToolRegistry:
    """Built-in tools (+ memory tools when a MemoryStore is given) + enabled MCP modules."""
    from core.tools.builtin import builtin_tools
    from core.tools.mcp_modules import load_all_modules

    tools = builtin_tools(db, memory)
    if include_modules:
        tools += load_all_modules()
    return ToolRegistry(tools)
