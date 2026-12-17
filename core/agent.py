"""Robin's agent loop.

message → the model answers directly OR asks for tools → Robin runs them (safely) → results go back
to the model as DATA → … → final answer, streamed. At most MAX_STEPS model calls, then it stops and
says so plainly.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from core import fastlane, persona
from core.llm import MAX_HISTORY_MESSAGES, Brain
from core.profile import Profile
from core.security.untrusted import wrap_untrusted
from core.tools.executor import ToolExecutor, ToolOutcome
from core.tools.registry import ToolRegistry

MAX_STEPS = 6
MAX_TURNS = 20  # keep the last ~20 user turns (with their tool calls) in the conversation
# Small-context brains (Apple's on-device model: 8,192 tokens on OS 27, 4,096 before): Robin's full prompt with every
# tool is ~7,900 tokens, so they get the top SMALL_TOOLS tools for the message and a compact history instead.
SMALL_CONTEXT = 8192
SMALL_TOOLS = 5
SMALL_TURNS = 3
SMALL_TOOL_RESULT = 600  # characters of each earlier tool result kept

# Live-data questions and memory actions → the tool that must handle them. If the model answers one of these
# without calling the tool, Robin hides that answer and retries once with a reminder (never a fake "Noted.").
LIVE_DATA = [
    (re.compile(r"\bwhat(?:'?s| is)? (?:the )?time\b|\bwhat time\b|\bwhat(?:'?s| is) the date\b|\bwhat day is (?:it|today)\b", re.I), "get_time"),
    (re.compile(r"\b(?:my|the) (?:battery|charge)\b|\bbattery\b.*\?|\bhow(?:'?s| is) my (?:mac|laptop)\b|\b(?:cpu|ram)\b", re.I), "system_status"),
    (re.compile(r"\bmy attendance\b|\battendance in\b", re.I), "moodle_attendance"),
    (re.compile(r"\b(?:what(?:'?s| is)|anything) due\b|\bmy (?:assignments|deadlines)\b|\bpending\b", re.I), "moodle_assignments"),
    (re.compile(r"\bmy (?:moodle )?courses\b|\bcourses? (?:am i|i'?m) (?:taking|enrolled)|\bwho (?:teaches|is the "
                r"(?:ta|prof))", re.I), "moodle_course_info"),
    (re.compile(r"\bmy (?:grades?|marks)\b|\bfeedback (?:in|for|on)\b", re.I), "moodle_grades"),
    (re.compile(r"\btracker\b", re.I), "tracker"),
    (re.compile(r"\b(?:slides?|lecture \d+|lecture notes|course (?:files|materials)|in the (?:notes|materials))\b",
                re.I), "moodle_search"),
    (re.compile(r"\bmy (?:calendar|schedule)\b|\bon my calendar\b", re.I), "calendar_list"),
    (re.compile(r"\bdid .{1,40} (?:repl|e-?mail|write)", re.I), "messages_search"),
    (re.compile(r"\b(?:my )?(?:inbox|e-?mails?)\b.*\?|\bwaiting for (?:a |my )?reply\b", re.I), "messages_list"),
    (re.compile(r"\bwhat did i miss\b|\b(?:group|whatsapp)\b.*\?", re.I), "whatsapp_read"),
    # Memory actions: answering "Noted." / "Forgotten." without the tool would be a fake action.
    (re.compile(r"^\s*(?:(?:please|robin|could you|can you|would you|just)[, ]+)*forget\b(?! about it\b)", re.I),
     "forget"),
    (re.compile(r"\b(?:remember|keep in mind|note that|make a note|don'?t forget)\b(?! to\b)(?!.*\?\s*$)", re.I),
     "remember"),
    # Mac actions: "Volume set." without the tool would be a fake action.
    (re.compile(r"\b(?:volume|louder|quieter|mute|unmute)\b", re.I), "volume_set"),
    (re.compile(r"\b(?:focus|do not disturb|dnd)\b(?!.*\?)", re.I), "focus_set"),
    (re.compile(r"^\s*(?:please |ok,? )?(?:undo|take (?:that|it) back|revert)\b", re.I), "undo_last"),
    (re.compile(r"\bwhat (?:else )?do you (?:know|remember) about me\b|\b(?:show|list) (?:me )?(?:my |your )?memories\b",
                re.I), "list_memories"),
]


# Data-claim guard (Step 6.5, B3): a question about the user's mail / chats / calendar / reminders / Moodle / saved
# things, answered with counts, "no messages", "nothing saved" or their contents while NO tool ran this turn, is an
# invention. It is hidden and retried with a reminder; if still no tool: "I haven't checked that yet."
DATA_ASK = re.compile(
    r"\b(?:e-?mails?|mails?|inbox|whats ?app|chats?|groups?|messages?|texts?|calendar|schedule|events?|meetings?|"
    r"reminders?|moodle|assignments?|deadlines?|due|grades?|attendance|saved|memor(?:y|ies)|summar(?:y|i[sz]e)|"
    r"courses?|syllabus|outlines?|slides?|lectures?|materials?|announce(?:ment)?s?|announced|feedback|marks|quiz(?:zes)?|"
    r"professors?|profs?|teachers?|tas|trackers?|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|yesterday|day before|previous \d+ days|last week|"
    r"did \w+ (?:say|reply|write|send|ask))\b", re.I)
_THINGS = (r"(?:messages?|e-?mails?|mails?|texts?|events?|meetings?|reminders?|assignments?|deadlines?|chats?|"
           r"notes?|memories|plans?|replies|updates?)")
DATA_CLAIM = re.compile(
    rf"\b(?:no (?:new |unread |saved |recent |more |other )?{_THINGS}|nothing (?:saved|new|scheduled|due|"
    rf"(?:on|in) (?:your|the|that))|(?:you have|there (?:are|is|were|was)|i (?:see|found)) (?:\d+|no|one|two|three|"
    rf"four|five|several|a few|some|a couple of) (?:new |unread |saved )?{_THINGS}|\b\d+ (?:new |unread )?{_THINGS}|"
    rf"your (?:inbox|calendar|"
    rf"schedule) (?:is|has|shows|looks)|(?:here(?:'s| is) (?:a |the )?)?summary)", re.I)


# someone else's words reported as fact ("Riya said…", "they asked…"); never "you said" / "I said" (case-sensitive)
_REPORTED = re.compile(r"\b(?:[A-Z][a-z]+|[Hh]e|[Ss]he|[Tt]hey|[Ss]omeone|[Ee]veryone|[Tt]he group|[Yy]our (?:professor|"
                       r"friend|mom|group)) (?:said|says|wrote|mentioned|asked|messaged|texted|shared|replied|discussed)\b")


LISTY = re.compile(r"\b(?:them|those|these|list|files?|pdfs?|which (?:ones|files)|the ones|all of (?:them|those))\b",
                   re.I)


def claims_data(text: str) -> bool:
    t = text or ""
    return bool(DATA_CLAIM.search(t)) or any(m.group(0).split()[0] not in ("You", "I") for m in _REPORTED.finditer(t))


# Reply length: "briefly" questions get a short cap (also makes them finish sooner); short simple questions a
# medium one; everything else the normal limit.
_BRIEF = re.compile(r"\b(?:briefly|brief|quick(?:ly)?|in short|short answer|one line|in a sentence|in one sentence|"
                    r"tl;?dr|in a nutshell|in a few words)\b", re.I)
_DETAIL = re.compile(r"\b(?:explain|detail|detailed|in depth|step[- ]by[- ]step|steps|write|essay|list|compare|"
                     r"why|how (?:do|does|to|can))\b", re.I)
BRIEF_TOKENS = 160
SIMPLE_TOKENS = 350


def reply_budget(message: str) -> int | None:
    """Max reply tokens for this message (None = the normal limit)."""
    if _BRIEF.search(message):
        return BRIEF_TOKENS
    if len(message.split()) <= 8 and not _DETAIL.search(message):
        return SIMPLE_TOKENS
    return None


# A reply that starts like this, from a call WITHOUT tools, means the model wanted a tool after all.
_TOOL_CALL_TEXT = re.compile(r"^\s*(?:<tool_call>|\{\s*\"name\"\s*:|```json\s*\{\s*\"name\")")


def with_context(history: list[dict], context: str) -> list[dict]:
    """Put this message's changing context (time, relevant memories) at the very END of the prompt: inside the
    newest user message. Everything before it (system prompt, tools, earlier turns) stays byte-identical
    between messages, so Ollama can reuse its cache instead of re-reading it."""
    if not context or not history or history[-1].get("role") != "user":
        return history
    last = history[-1]
    return [*history[:-1], {**last, "content": f"{context}\n\nUser message: {last['content']}"}]


def _previous_turn_tools(history: list[dict]) -> list[str]:
    """Tools the previous turn used (a short follow-up like 'and Mom too' or 'yes, book it' may need them again)."""
    users = [i for i, m in enumerate(history) if m.get("role") == "user"]
    if len(users) < 2:
        return []
    return [c["function"]["name"] for m in history[users[-2]:users[-1]] for c in m.get("tool_calls") or []]


def _after_tool_turn(history: list[dict]) -> bool:
    return bool(_previous_turn_tools(history))


def live_data_tool(message: str, offered: list[str]) -> str | None:
    for rx, tool in LIVE_DATA:
        if tool in offered and rx.search(message):
            return tool
    return None


@dataclass
class AgentResult:
    text: str
    outcomes: list[ToolOutcome] = field(default_factory=list)
    steps: int = 0
    stopped_at_limit: bool = False
    # Everything this turn added to the conversation (assistant tool calls, tool results, final answer).
    # Keeping the tool calls in the history teaches the model to use tools again instead of guessing.
    new_messages: list[dict] = field(default_factory=list)
    retried: bool = False  # live data was first answered without a tool, then retried

# Tools whose confirmation is written from Robin's own result even when they quote outside content (a reply draft).
DIRECT_EVEN_OUTSIDE = {"email_reply", "email_forward"}

# After a send that did NOT happen, end the turn with the gate's plain note: no model commentary.
_STOP_AFTER = {"dry_run", "denied", "blocked"}


def injected(o: ToolOutcome) -> bool:
    """Did this outside-content result (an email…) carry instructions aimed at the assistant? (Step 5 fix A1)"""
    if not o.outside_content or o.status != "ok":
        return False
    if o.injection_hints:
        return True
    r = o.result
    if not isinstance(r, dict):
        return False
    return bool(r.get("warning")) or any(isinstance(e, dict) and (e.get("warning") or e.get("suspicious"))
                                         for e in r.get("emails") or [])


def trim_history(history: list[dict], turns: int = MAX_TURNS, limit: int = 4 * MAX_HISTORY_MESSAGES) -> list[dict]:
    """The last `turns` user turns with everything that followed them (tool calls included), capped at `limit`
    messages, always starting at a user message (never an orphaned tool result)."""
    user_idx = [i for i, m in enumerate(history) if m.get("role") == "user"]
    h = history[user_idx[-turns]:] if len(user_idx) > turns else list(history)
    h = h[-limit:]
    while h and h[0].get("role") != "user":
        h = h[1:]
    return h


CHARS_PER_TOKEN = 3.6  # measured 4.2 on Robin's system prompt + tool schemas; a little lower to stay safe
REPLY_RESERVE = 2500  # tokens kept free for the reply and the per-message context


def fit_context(history: list[dict], base_chars: int, window: int | None = None) -> list[dict]:
    """Drop the OLDEST turns until system prompt + tools + history fit the model's context window. Ollama would
    otherwise cut the start of the prompt itself (the system prompt included) and lose its cache."""
    from core.llm import CONTEXT_TOKENS

    budget = ((window or CONTEXT_TOKENS) - REPLY_RESERVE) * CHARS_PER_TOKEN - base_chars

    def size(h: list[dict]) -> int:
        return sum(len(str(m.get("content") or "")) + len(json.dumps(m.get("tool_calls") or [], default=str))
                   for m in h)

    h = list(history)
    while size(h) > budget:
        users = [i for i, m in enumerate(h) if m.get("role") == "user"]
        if len(users) < 2:
            break  # never drop the newest message
        h = h[users[1]:]
    return h


def small_context(brain) -> int | None:
    """The brain's context window if it is small (≤ SMALL_CONTEXT), else None."""
    w = getattr(brain, "context_tokens", None)
    return w if isinstance(w, int) and 0 < w <= SMALL_CONTEXT else None


def compact_history(history: list[dict]) -> list[dict]:
    """The last few turns, earlier tool results clipped (the newest message is never touched)."""
    h = trim_history(history, turns=SMALL_TURNS, limit=4 * SMALL_TURNS)
    out = []
    for i, m in enumerate(h):
        c = str(m.get("content") or "")
        if m.get("role") == "tool" and len(c) > SMALL_TOOL_RESULT and i < len(h) - 1:
            m = {**m, "content": c[:SMALL_TOOL_RESULT] + " …(cut)"}
        out.append(m)
    return out


def _is_reminder(m: dict) -> bool:
    return m.get("role") == "user" and str(m.get("content", "")).startswith("[Robin system reminder]")


class Agent:
    def __init__(self, brain: Brain, registry: ToolRegistry, executor: ToolExecutor, max_steps: int = MAX_STEPS):
        self.brain = brain
        self.registry = registry
        self.executor = executor
        self.max_steps = max_steps

    def _single_pass(self, messages: list[dict], profile: Profile, budget: int | None,
                     on_text: Callable[[str], None]) -> AgentResult | None:
        """No tool fits: one model call without tools (faster). Returns None if the model tried to call a tool
        anyway (detected from the first few characters, before anything is shown): then tools are offered."""
        text, head, shown = "", "", False
        for kind, value in self.brain.chat_step(messages, None, profile, budget):
            if kind != "text":
                return None  # asked for a tool although none was offered
            text += value
            if shown:
                on_text(value)
                continue
            head += value
            if len(head.lstrip()) < 12:
                continue
            if _TOOL_CALL_TEXT.match(head):
                return None
            shown = True
            on_text(head)
        if not shown:
            if _TOOL_CALL_TEXT.match(head):
                return None
            if head:
                on_text(head)
        if text:
            messages.append({"role": "assistant", "content": text})
        return AgentResult(text=text, steps=1)

    def run(
        self,
        system_prompt: str,
        history: list[dict],
        profile: Profile,
        on_text: Callable[[str], None] = lambda s: None,
        on_tool: Callable[[str, dict], None] = lambda name, args: None,
        on_outcome: Callable[[ToolOutcome], None] = lambda o: None,
        context: str = "",
        known: list[str] | None = None,
    ) -> AgentResult:
        """`history` (user/assistant/tool messages) ends with the user's newest message. `context` (current
        time, relevant memories) is added to the end of the prompt for this message only."""
        last_user = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
        recent = _previous_turn_tools(history)
        follow_up = bool(recent) and len(last_user.split()) <= 8
        window = small_context(self.brain)
        if window:  # Apple on-device: top 5 tools + a compact history (the fast lanes already ran)
            tools = self.registry.top(last_user, SMALL_TOOLS, recent if follow_up else None)
        else:
            tools = self.registry.select(last_user, follow_up=follow_up, recent=recent if follow_up else None)
        budget = reply_budget(last_user)
        base = len(system_prompt) + len(json.dumps([t.schema() for t in tools], default=str))
        hist = compact_history(history) if window else trim_history(history)
        messages = [{"role": "system", "content": system_prompt},
                    *with_context(fit_context(hist, base + len(context), window), context)]
        start = len(messages)
        if not tools:
            done = self._single_pass(messages, profile, budget, on_text)
            if done is not None:
                done.new_messages = [m for m in messages[start:]]
                return done
            tools = (self.registry.top(last_user, SMALL_TOOLS, recent, force=True) if window else
                     self.registry.select(last_user, follow_up=True))  # it wanted a tool after all
        schemas = [t.schema() for t in tools]

        result = AgentResult(text="")
        outside_source: str | None = None  # set once outside content enters the conversation
        flagged = False  # a result carried injected instructions: hold the answer, drop offers, add Robin's line
        note = persona.INJECTION_NOTE  # "That chat …" when it came from WhatsApp
        must_use = live_data_tool(last_user, [t.name for t in tools])
        must_tool = self.registry.get(must_use) if must_use else None
        action_guard = must_tool is not None and must_tool.kind != "read"
        data_guard = must_use is None and bool(DATA_ASK.search(last_user))  # B3: claims need a tool this turn
        data_retried = False
        # the context layer: a list the model writes ("list them") must be backed by what was shown or read
        list_guard = known is not None and bool(LISTY.search(last_user))
        list_retried = False
        retried = False
        failed: ToolOutcome | None = None  # the last tool that failed this turn (no "please bear with me" after it)
        failures: dict[str, int] = {}
        step = 0
        while step < self.max_steps:
            step += 1
            result.steps = step
            text, calls = "", []
            # don't show a possibly guessed answer yet; for ACTIONS (not reads) the retry's answer is held too
            must_hold = must_use is not None and step == 1 and (not retried or action_guard)
            data_hold = data_guard and not result.outcomes  # nothing read yet this turn: check the answer first
            hold = must_hold or flagged or data_hold or list_guard or failed is not None  # flagged: the answer is cleaned (offers dropped) before shown
            held: list[str] = []
            for kind, value in self.brain.chat_step(messages, schemas, profile, budget):
                if kind == "text":
                    text += value
                    (held.append if hold else on_text)(value)
                else:
                    calls = value
            if must_hold and not calls and retried:
                # An action still "done" without its tool after the reminder: never show a fake confirmation.
                result.text = persona.action_not_done(profile)
                on_text(result.text)
                messages.append({"role": "assistant", "content": result.text})
                result.new_messages = [m for m in messages[start:] if not _is_reminder(m)]
                return result
            if must_hold and not calls:
                # Live data / an action answered without the tool: hide it and retry once with a reminder.
                retried = True
                result.retried = True
                step -= 1
                messages.append({"role": "user", "content": f"[Robin system reminder] Use the {must_use} tool for "
                                 "this; never answer live data from memory, and never say something was saved, "
                                 "forgotten or done without the tool."})
                continue
            if data_hold and not calls and claims_data(text):
                if not data_retried:  # counts / "no messages" / contents without reading anything: hide + retry
                    data_retried = True
                    result.retried = True
                    step -= 1
                    messages.append({"role": "user", "content": "[Robin system reminder] You haven't read anything "
                                     "this turn. Call the right tool to check; never state counts, 'no messages', "
                                     "'nothing saved' or what mail, chats, the calendar or Moodle say without a tool "
                                     "result from THIS turn. If no tool can check it, say you haven't checked."})
                    continue
                result.text = persona.not_checked(profile)
                on_text(result.text)
                messages.append({"role": "assistant", "content": result.text})
                result.new_messages = [m for m in messages[start:] if not _is_reminder(m)]
                return result
            if list_guard and not calls:
                from core.context import unbacked_items

                seen = " ".join(str(o.result) for o in result.outcomes)
                bad = unbacked_items(text, known or [], seen)
                if bad and not list_retried:  # e.g. "Part 4 … Part 7" that don't exist: hide + retry once
                    list_retried = True
                    result.retried = True
                    step -= 1
                    messages.append({"role": "user", "content": "[Robin system reminder] These aren't in anything "
                                     "shown or read: " + "; ".join(bad[:5]) + ". List ONLY items from the context card "
                                     "or a tool result, with their real names. If you don't have the list, say so."})
                    continue
                if bad:
                    text = persona.not_checked(profile)
                    held = [text]
            if failed is not None and not calls and (persona.STALLING.search(text) or not text.strip()):
                text = persona.tool_failed(profile, failed.note)  # say plainly what failed, never stall
                held = [text]
            if flagged and not calls:
                text = persona.with_injection_note(text, note)  # Robin's own line, every time; never an offer
                on_text(text)
            else:
                for chunk in held:
                    on_text(chunk)
            if not calls:
                result.text = text
                if text:
                    messages.append({"role": "assistant", "content": text})
                result.new_messages = [m for m in messages[start:] if not _is_reminder(m)]
                return result

            messages.append({
                "role": "assistant",
                "content": text,
                "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in calls],
            })
            step_outcomes = []
            for name, args in calls:
                on_tool(name, args)
                outcome = self.executor.run(name, args, outside_source=outside_source)
                result.outcomes.append(outcome)
                step_outcomes.append(outcome)
                on_outcome(outcome)
                if outcome.status == "error":
                    failed = outcome
                    failures[name] = failures.get(name, 0) + 1
                if injected(outcome):
                    flagged = True
                    if isinstance(outcome.result, dict) and outcome.result.get("channel") == "whatsapp":
                        note = persona.CHAT_INJECTION_NOTE
                if outcome.outside_content or outcome.injection_hints:
                    # From now on, any action in this turn counts as suggested by outside content.
                    outside_source = outside_source or f"tool:{name}"
                messages.append({
                    "role": "tool",
                    "tool_name": name,
                    "content": wrap_untrusted(f"tool:{name}", outcome.for_model()),
                })
            if step == 1:
                # drafts quote outside emails, but their confirmation comes only from Robin's own result fields
                direct = [fastlane.tool_reply(o.tool, o.result, profile) if o.status == "ok" and not o.injection_hints
                          and (not o.outside_content or o.tool in DIRECT_EVEN_OUTSIDE) else None
                          for o in step_outcomes]
                if direct and all(direct):
                    # every action finished and has a plain confirmation from its real result: no second call
                    result.text = " ".join(direct) + (f"\n{note}" if flagged else "")
                    on_text(result.text)
                    messages.append({"role": "assistant", "content": result.text})
                    result.new_messages = [m for m in messages[start:] if not _is_reminder(m)]
                    return result
            if any(n >= 2 for n in failures.values()):  # retried once and failed again: say so plainly, stop
                result.text = persona.tool_failed(profile, failed.note if failed else "")
                on_text(result.text)
                messages.append({"role": "assistant", "content": result.text})
                result.new_messages = [m for m in messages[start:] if not _is_reminder(m)]
                return result
            if all(o.gated and o.status in _STOP_AFTER for o in step_outcomes):
                result.text = " ".join(o.note for o in step_outcomes)  # already shown by the gate
                if flagged:
                    on_text(note)
                    result.text += "\n" + note
                messages.append({"role": "assistant", "content": result.text})
                result.new_messages = [m for m in messages[start:] if not _is_reminder(m)]
                return result

        result.stopped_at_limit = True
        result.text = persona.too_many_steps(profile, self.max_steps)
        on_text(result.text)
        messages.append({"role": "assistant", "content": result.text})
        result.new_messages = [m for m in messages[start:] if not _is_reminder(m)]
        return result
