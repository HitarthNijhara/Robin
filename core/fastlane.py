"""Fast lane: obvious commands skip the model entirely. Pattern → run the tool directly → short Jarvis-style reply.

Instant (milliseconds), can't hallucinate, and still goes through the executor (so it's logged).
Anything that doesn't clearly match falls through to the model.
"""

import os
import re
from dataclasses import dataclass
from functools import lru_cache

from core import persona
from core.profile import Profile
from memory.store import readable

_LEAD = r"^\s*(?:(?:hey|ok|okay|so|robin|please|quick(?:ly)?|tell me)[\s,]+)*"
_TAIL = r"(?:[\s,]+(?:please|robin|now|right now))*\s*[?.!]*\s*$"


def _rx(body: str) -> re.Pattern:
    return re.compile(_LEAD + body + _TAIL, re.I)


@dataclass(frozen=True)
class Route:
    name: str
    tool: str
    pattern: re.Pattern
    args: callable = lambda m: {}


ROUTES = [
    Route("time", "get_time", _rx(r"(?:what(?:'s| is) the time|what time is it|time|the time|current time)")),
    Route("date", "get_time", _rx(r"(?:what(?:'s| is) (?:the )?date(?: today)?|what day is it(?: today)?|today'?s date)")),
    Route("battery", "system_status", _rx(
        r"(?:how(?:'s| is) (?:my |the )?battery(?: doing| looking)?|battery(?: level| status| left)?|"
        r"how much (?:battery|charge)(?: do i have| is there| is)?(?: left)?|am i charging)")),
    Route("system", "system_status", _rx(
        r"(?:system status|how(?:'s| is) (?:my |the )?(?:mac|laptop|computer) (?:doing|holding up)|"
        r"(?:cpu|ram|memory|disk|storage)(?: usage| use| status)?)")),
    # "remember to X" is a reminder request, not a fact: it goes to the model instead
    Route("remember", "remember", _rx(r"(?:please )?(?:remember|note|keep in mind|don'?t forget)(?: that)?[\s:,]+"
                                      r"(?!to\b)(.{3,200}?)"),
          lambda m: {"text": m.group(1).strip()}),
    Route("forget", "forget", _rx(r"forget (?:that|it|this|the last (?:one|thing|memory)|what i (?:just )?said)"),
          lambda m: {}),
    # ("forget everything" is handled by the chat itself: it needs two confirmations)
    Route("forget", "forget", _rx(r"forget (?:about )?(?!everything\b|all\b)(?:my |the )?(.{3,80}?)"),
          lambda m: {"match": m.group(1).strip()}),
    Route("memories", "list_memories", _rx(
        r"(?:what (?:do|else do) you (?:know|remember)(?: about (?P<q>.{2,60}?))?|"
        r"(?:show|list)(?: me)? (?:my |your |all )?memories|what have you (?:saved|remembered|noted))"),
          lambda m: {"query": (m.group("q") or "").strip()}),
    # Sends still go through the full safety gate (preview + yes + dry run); this only skips the model's parsing.
    Route("send", "fake_send_message", _rx(r"send (?:a )?(?:message |text )?[\"']?(.{1,160}?)[\"']? to (?:my )?(\w+(?: \w+)?)"),
          lambda m: {"to": m.group(2).strip(), "text": m.group(1).strip()}),
    Route("send", "fake_send_message", _rx(
        r"(?:text|message|msg|tell) (?!me\b|us\b|the\b|a\b|about\b)(?:my )?(\w+)(?: that)?[\s,:]+(.{1,160}?)"),
          lambda m: {"to": m.group(1).strip(), "text": m.group(2).strip()}),
]


_OPEN_ALIASES = {"vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "chrome": "Google Chrome",
                 "settings": "System Settings"}
_NOT_APPS = re.compile(r"\b(?:my|the|file|folder|project|pdf|doc|document|resume|photo|link|tab|website|it|that)\b",
                       re.I)


@lru_cache(maxsize=1)
def installed_apps() -> frozenset[str]:
    """Names of installed Mac apps (lower case), for "open <app>". Cheap: a directory listing, cached."""
    names = set()
    for d in ("/Applications", "/System/Applications", "/System/Applications/Utilities",
              os.path.expanduser("~/Applications")):
        try:
            names |= {n[:-4].lower() for n in os.listdir(d) if n.endswith(".app")}
        except OSError:
            continue
    return frozenset(names)


def _is_app(name: str) -> bool:
    n = name.strip().lower()
    if not n or _NOT_APPS.search(n) or len(n.split()) > 3:
        return False
    if n in _OPEN_ALIASES:
        return True
    apps = installed_apps()
    return n in apps or any(a.startswith(n) for a in apps)


# Step 4: Mac hands (only when the macos module is loaded; the chat checks the tool exists)
MAC_ROUTES = [
    Route("volume", "volume_set", _rx(r"(?:set |turn )?(?:the )?volume (?:to |at )?(\d{1,3})(?:\s*%| percent)?"),
          lambda m: {"action": "set", "level": int(m.group(1))}),
    Route("volume", "volume_set", _rx(r"(?:turn (?:it |the volume )?up|volume up|louder|raise the volume)"),
          lambda m: {"action": "up"}),
    Route("volume", "volume_set", _rx(r"(?:turn (?:it |the volume )?down|volume down|quieter|lower the volume)"),
          lambda m: {"action": "down"}),
    Route("volume", "volume_set", _rx(r"(?:mute|mute (?:the )?(?:sound|volume|mac|audio))"), lambda m: {"action": "mute"}),
    Route("volume", "volume_set", _rx(r"(?:unmute|unmute (?:the )?(?:sound|volume|mac|audio))"),
          lambda m: {"action": "unmute"}),
    Route("focus", "focus_set", _rx(r"(?:turn on|enable|start|switch on) (?:focus|do not disturb|dnd)(?: mode)?|"
                                    r"(?:focus|do not disturb|dnd)(?: mode)? on"), lambda m: {"on": True}),
    Route("focus", "focus_set", _rx(r"(?:turn off|disable|stop|end|switch off) (?:focus|do not disturb|dnd)(?: mode)?|"
                                    r"(?:focus|do not disturb|dnd)(?: mode)? off"), lambda m: {"on": False}),
    Route("calendar", "calendar_list", _rx(
        r"(?:what(?:'s| is) on|what do i have|what(?:'s| is) on my (?:calendar|schedule))(?: my (?:calendar|schedule))?"
        r"(?: for)? (?P<r>today|tomorrow|this week|next week)|(?:my )?(?:calendar|schedule|agenda) (?:for )?"
        r"(?P<r2>today|tomorrow|this week)|what(?:'s| is) on(?: my (?:calendar|schedule))?"),
          lambda m: {"range": m.group("r") or m.group("r2") or "today"}),
    Route("calendar_next", "calendar_list", _rx(r"what(?:'s| is) next(?: on my (?:calendar|schedule))?|"
                                                r"what(?:'s| is) my next (?:event|meeting|class|lecture)"),
          lambda m: {"range": "next"}),
    Route("open_app", "app_open", _rx(r"(?:open|launch|start) (?P<app>[\w .+-]{2,40}?)"),
          lambda m: {"name": _OPEN_ALIASES.get(m.group("app").strip().lower(), m.group("app").strip())}),
]


def match(text: str) -> tuple[Route, dict] | None:
    for route in ROUTES + MAC_ROUTES:
        m = route.pattern.match(text)
        if m:
            if route.name == "open_app" and not _is_app(m.group("app")):
                continue  # "open my resume", "open the project": let the model handle it
            return route, route.args(m)
    return None


def _fmt_battery(r: dict) -> str:
    if "battery_percent" not in r:
        return "This Mac doesn't report a battery."
    pct = r["battery_percent"]
    if r.get("charging"):
        return f"Battery at {pct} percent and charging."
    left = r.get("battery_minutes_left")
    tail = f", roughly {left // 60}h {left % 60:02d}m left" if left else ""
    warn = " I'd plug in soon." if pct <= 20 else ""
    return f"Battery at {pct} percent, not charging{tail}.{warn}"


def reply(route: Route, result: dict | None, profile: Profile, status: str, note: str = "") -> str:
    """The templated answer. Plain and short; no wit needed for numbers."""
    a = profile.address_as
    if route.name == "send":
        return note or "Done."
    if status != "ok":
        detail = re.sub(r"^\w+ failed:\s*", "", note or "the tool failed").rstrip(".")
        return f"I couldn't do that, {a}: {detail}."
    r = result or {}
    if route.name == "time":
        return f"It's {r['time']}, {a}."
    if route.name == "date":
        return f"It's {r['date']}."
    if route.name == "battery":
        return _fmt_battery(r)
    if route.name == "system":
        battery = _fmt_battery(r) if "battery_percent" in r else ""
        return (f"CPU at {r['cpu_percent']:.0f} percent, memory {r['ram_used_percent']:.0f} percent used "
                f"({r['ram_available_gb']} GB free), {r['disk_free_gb']} GB of disk free. {battery}").strip()
    if route.name == "remember":
        return remember_reply(r, profile)
    if route.name == "memories":
        return memories_reply(r, profile)
    if route.name == "send":
        return note  # the safety gate's plain note: sent / dry run / cancelled / who?
    if route.name == "forget":
        return f"Done. I've forgotten: \"{r.get('forgotten', '')}\"."
    if route.name == "volume":
        if "muted" in r:
            return "Muted." if r["muted"] else f"Sound back on, at {r.get('volume')} percent."
        return f"Volume at {r.get('volume')} percent."
    if route.name == "focus":
        return f"Focus is {r.get('focus', 'on')}."
    if route.name == "open_app":
        return f"{r.get('app', 'It')} is open." if r.get("was_running") else f"Opening {r.get('app', 'it')}."
    if route.name in ("calendar", "calendar_next"):
        return calendar_reply(r, route.name == "calendar_next")
    return "Done."


def calendar_reply(r: dict, nxt: bool = False) -> str:
    events = r.get("events") or []
    label = r.get("range", "today")
    if not events:
        return "Nothing coming up in the next day." if nxt else f"Nothing on your calendar {label}."
    if nxt:
        e = events[0]
        return f"Next: {e['title']}, {e['when']}."
    head = f"{len(events)} event{'s' if len(events) != 1 else ''} {label}:"
    return head + "\n" + "\n".join(f"- {e['when']}  {e['title']}" + (f"  ({e['calendar']})" if e.get("calendar") else "")
                                    for e in events)


def remember_reply(r: dict, profile: Profile) -> str:
    a = profile.address_as
    status = r.get("status")
    if status == "refused":
        return (f"I won't keep that, {a}: {r.get('reason', 'it looks private')}. Passwords and codes belong in your "
                "Keychain or a password manager, not in my memory.")
    m = r.get("memory") or {}
    when = f" ({m['date']})" if m.get("date") else ""
    text = readable(m.get("text", ""))
    if status == "duplicate":
        return f"I already have that, {a}: {text}{when}."
    if status == "updated":
        return f"Updated: {text}{when}."
    return f"Noted: {text}{when}."


def memories_reply(r: dict, profile: Profile) -> str:
    items = r.get("memories") or []
    if not items:
        return f"I don't have anything saved about that yet, {profile.address_as}."
    lines = [f"- {m['text']}" + (f" ({m['date']})" if m.get("date") else "") for m in items]
    return "Here's what I have:\n" + "\n".join(lines) + "\n(/memories to edit or delete)"


# ---------------------------------------------------------------- direct confirmations (Step 4 speed)
# After a private write / confirmed action, the confirmation is written from the tool's REAL result instead of a
# second model call (about half the time). Only for tools that end the job; reads go back to the model, which may
# need another step ("find my resume and open it").
def tool_reply(tool: str, r: dict, profile: Profile) -> str | None:
    if not isinstance(r, dict):
        return None
    st = r.get("status")
    if tool in ("message_draft", "message_revise", "email_reply", "email_forward") and st == "drafted":
        from core.mail.tools import draft_reply

        return draft_reply(r)
    if tool == "message_send" and st == "sent":
        return f"Sent to {', '.join(r.get('to') or [])}."
    if tool == "message_test_send" and st == "sent":
        return f"Test sent to your own address ({', '.join(r.get('to') or [])}). Check your inbox."
    if tool == "calendar_create_event" and st == "created":
        where = f" (in the {r['calendar']} calendar)" if r.get("calendar") == "Robin Test" else ""
        alert = f", alert {r['alert']}" if r.get("alert") else ""
        return f"Added: {r.get('title')}, {r.get('when')}{alert}{where}."
    if tool == "calendar_edit_event" and st == "updated":
        return f"Updated: {r.get('title')}, now {r.get('when')}."
    if tool == "calendar_delete_event" and st == "deleted":
        return f"Deleted: {r.get('title')}, {r.get('when')}."
    if tool == "reminder_create" and st == "created":
        due = f", {r['due']}" if r.get("due") else ""
        where = f" (in the {r['list']} list)" if r.get("list") == "Robin Test" else ""
        return f"Reminder set: {r.get('title')}{due}{where}."
    if tool == "reminder_complete" and st == "completed":
        return f"Ticked off: {r.get('title')}."
    if tool == "reminder_delete" and st == "deleted":
        return f"Deleted the reminder: {r.get('title')}."
    if tool == "volume_set" and st == "ok":
        return reply(_ROUTE["volume"], r, profile, "ok")
    if tool == "focus_set" and st == "ok":
        return f"Focus is {r.get('focus')}."
    if tool == "app_open" and st == "ok":
        return reply(_ROUTE["open_app"], r, profile, "ok")
    if tool == "app_switch" and st == "ok":
        return f"Switched to {r.get('app')}."
    if tool == "app_quit" and st == "ok":
        return f"Quit {r.get('app')}."
    if tool == "vscode_open" and st == "ok":
        return f"Opening {r.get('project')} in VS Code."
    if tool == "folder_open" and st == "ok":
        return f"Opening {r.get('opened')} in Finder."
    if tool == "dark_mode_set" and st == "ok":
        return f"Dark mode {r.get('dark_mode')}."
    if tool == "screenshot_take" and st == "ok":
        return f"Screenshot saved to {r.get('saved')}."
    if tool in ("file_open", "file_reveal") and st == "ok":
        return f"Opening {r.get('opened') or r.get('revealed')}."
    if tool == "file_move" and st == "moved":
        return f"Moved {r.get('from')} to {r.get('to')}."
    return None


_ROUTE = {r.name: r for r in MAC_ROUTES}


# ---------------------------------------------------------------- Step 5: email (only when the mail tools are loaded)
_WHO = (r"(?P<who>professors?|profs?|tas?|teaching assistants?|admin|the office|offices|clubs?|friends?|"
        r"my professors?|my tas?)")
_NUMS = "one|two|three|four|five|six|seven|eight|nine|ten|a couple of|a few"
_WHEN = r"(?P<when>today|this week|this month|yesterday|lately|recently)"
_DAYS = {"today": 1, "yesterday": 2, "this week": 7, "this month": 30, "lately": 14, "recently": 14}
_WA = r"(?:whats ?app|wa|chats?|texts?|messages?)"
# WhatsApp (Step 6) and "anything I need to do from …" (both apps), checked BEFORE the email routes
CHAT_ROUTES = [
    Route("chat_unread", "messages_list", _rx(
        rf"(?:(?:any|check|show(?: me)?|do i have(?: any)?|what(?:'s| is| are)|read)\s+)?(?:my |the )?"
        rf"(?:(?:new|unread) (?:whats ?app|wa)(?: messages?| chats?| texts?)?|(?:whats ?app|wa) (?:unread|new|messages|"
        rf"chats)(?: messages?)?|unread (?:on )?whats ?app|whats ?app)(?: messages?)?")),
    Route("chat_todo", "messages_read", _rx(
        r"(?:(?:is there )?anything|what(?:'s| is| do)?|any (?:action items?|tasks?|to-?dos?))\s+(?:(?:i )?(?:need|have) "
        r"to do|to do|for me|i should do)?\s*(?:from|in|on) (?:my |the |that |this )?(?P<x>[\w .'&/@()-]{2,60}?) "
        r"(?P<kind>e-?mail|mail|chat|group|whats ?app(?: chat| group)?)")),
    Route("chat_did_reply", "messages_replies", _rx(
        rf"(?:did|has|have) (?P<who>[\w .'-]{{2,40}}?) (?:replied|reply|responded|respond|answered|got back)(?: to me| "
        rf"to my (?:message|text|msg))?(?: yet)? on (?:whats ?app|wa)(?: yet)?|(?:did|has|have) (?P<who2>[\w .'-]{{2,40}}?) "
        rf"(?:replied|reply|responded|got back) to my (?:message|text|msg|whats ?app)(?: yet)?")),
    # "it was read, I want the summary" / "summarise it" / "that one": the last chat mentioned
    Route("chat_followup", "messages_read", _rx(
        r"(?:(?:(?:it|that|the (?:chat|group))(?: one)? (?:was|is|has been|got) (?:already )?(?:read|opened)[,.]?\s*)?"
        r"(?:(?:i want|i wanted|i need|give me|just give me|can i (?:get|have)|show me)\s+)?(?:the |a )?summary"
        r"(?: of (?:it|that|that one|this))?(?: please)?|summari[sz]e (?:it|that|that one|this)(?: please)?|"
        r"(?:that|this) one)")),
    Route("chat_all_unread", "messages_list", _rx(
        r"(?:show(?: me)? |list )?(?:all (?:the )?unread(?: whats ?app)?(?: messages| chats)?|all whats ?app unread)")),
    # "summarise zibble zibble (group) (on whatsapp) (today)", "what's happening in X", "catch me up on X": any words
    # are a chat name (found fuzzily over ALL chats); a name that isn't a chat falls back to the model
    Route("chat_summary", "messages_read", _rx(
        r"(?:summari[sz]e|sum up|catch me up on|what did i miss in|what(?:'s| is) (?:new|happening|going on) in|"
        r"what happened in|any(?:thing)? new in)\s+(?:the |my |our )?"
        r"(?P<g>(?!(?:it|that|this|that one)\b)(?!.*\b(?:e-?mails?|mails?|inbox|messages?)\b).{2,50}?)"
        r"(?P<kind>\s+(?:whats ?app\s+)?(?:group|chat|grp))?(?P<wa>\s+on\s+whats ?app)?"
        r"(?:\s+(?P<per>today|yesterday|this week|this morning|from today))?"
        r"(?:,?\s+(?P<all>overall|in general|so far|all of it|everything|the whole (?:chat|thing)|"
        r"(?:go(?:ing)? through )?all (?:the )?(?:chats?|messages)))?")),
    # "how's it going with Sunny" / "what's the vibe with Riya": a DM read like a perceptive friend would
    Route("chat_vibe", "messages_read", _rx(
        r"(?:how(?:'s| is| are) (?:it|things?|everything|stuff) (?:going |been )?(?:going )?with|what(?:'s| is) the "
        r"(?:vibe|scene|deal|situation|mood|energy) (?:with|between me and|between us and)|how am i doing with|"
        r"what(?:'s| is) going on with|where do i stand with|read (?:the )?(?:vibe|room) with) "
        r"(?P<who>(?!(?:me|you|it|this|that|the group)\b)[\w .'()&-]{2,40}?)(?: on whats ?app| lately| these days)?")),
    # "what is this group about" / "what's the zibble zibble group about, go through all the chats": an overview
    Route("chat_about", "messages_read", _rx(
        r"what(?:'s| is) (?:this|that|the|my|our) ?(?P<g>(?!(?:group|chat)\b)[\w .'&-]{0,40}?)\s*(?:group|chat|grp) "
        r"(?:all )?about(?:,?\s+(?:go(?:ing)? through|read|check) (?:all|the whole|everything)[\w ]*)?")),
    # "what did the zibble zibble group talk about (on 14 dec)": a summary of that chat
    Route("chat_talk", "messages_read", _rx(
        r"what (?:did|has|have) (?:the |my |our )?(?P<g>(?!i\b|you\b|we\b).{2,50}?)(?P<kind>\s+(?:group|chat|grp))? "
        r"(?:talk|chat|discuss|talking|chatting)(?:ed)? about(?: (?:today|this morning))?")),
    # "what's in that photo?" (the chat being discussed) / "what's in the photo riya sent": described on demand
    Route("chat_photo", "messages_read", _rx(
        r"what(?:'s| is| was) (?:in|on) (?:that|the|this|the last|the latest) (?:photo|picture|pic|image|screenshot)"
        r"(?: (?:in|from|on) (?:the |my )?(?P<g>[\w .'&-]{2,40}?)(?: group| chat)?| (?P<who>[\w .'-]{2,30}?) sent)?|"
        r"describe (?:that|the|this|the last) (?:photo|picture|pic|image|screenshot)")),
    # "did anyone message me on whatsapp yesterday?" / "who texted me on monday?": chats with messages that day
    # (the day words are taken out first by _with_days and become real local dates)
    Route("chat_day_list", "messages_list", _rx(
        r"(?:(?:did|has|have) (?:any(?:one|body)|someone|somebody|people|anyone else)|who(?: all)?|(?:did|have) i "
        r"(?:get|got|receive)(?: any)?) (?:(?:message|messaged|text|texted|ping|pinged|write|wrote|written|contact|"
        r"contacted|whats ?app(?:ed)?)(?: to)? me|(?:whats ?app )?(?:messages?|texts?))(?: on (?:whats ?app|wa))?")),
    Route("chat_said", "messages_read", _rx(
        rf"what (?:did|has) (?P<who>(?!i\b)[\w .'-]{{2,40}}?) (?:say|said|send|sent|text|message|write|written)"
        rf"(?: me)?(?: on (?:whats ?app|wa))?(?P<today> today)?")),
]
EMAIL_ROUTES = [
    # "email / mail / write to <person> that …" with no email open: ALWAYS a new email (never a reply)
    Route("email_new", "message_draft", _rx(
        r"(?:(?:can you |please |could you )?(?:send |write |drop |shoot )?(?:an? )?(?:e-?mail|mail)(?: to)?|"
        r"write (?:an? (?:e-?mail|mail) )?to|e-?mail|mail) (?P<to>(?!(?:him|her|them|it|me|back|this|that)\b)"
        r"[\w .'&@-]{2,50}?)[,:]? (?P<how>that|saying|to say|telling (?:him|her|them)|asking(?: (?:him|her|them))?"
        r"(?: (?:to|for|if|whether))?|about|regarding|to (?=ask|tell|say|let|request|inform))\s+(?P<about>.{3,400}?)")),
    # "did my professor reply?" = INCOMING mail from them after my last email (never the waiting-on-me list)
    Route("email_did_reply", "messages_replies", _rx(
        r"(?:(?:did|has|have|hasn'?t|haven'?t) (?P<who>(?!i\b|anyone\b|anybody\b)[\w .'-]{2,50}?) (?:replied|reply|"
        r"responded|respond|answered|answer|got back|gotten back|written back|wrote back|emailed (?:me )?back)"
        r"(?: (?:to )?(?:me|my (?:e-?mail|mail|message)))?(?: yet)?|(?:any|is there a|did i get a|have i got a) "
        r"(?:reply|response|answer) from (?P<who2>[\w .'-]{2,50}?)(?: yet)?|"
        r"(?:did|has|have) (?:anyone|anybody) (?:replied|reply|responded|respond|answered|answer|got back)"
        r"(?: to me| to my e-?mails?)?(?: yet)?)")),
    # "my last 5 emails" / "summarise my latest three mails": exactly N, one line each (Step 5 fix 8)
    Route("email_last_n", "messages_list", _rx(
        rf"(?:(?:summari[sz]e|show(?: me)?|list|give me|what are|read|check|tell me about)\s+)?(?:my |the )?"
        rf"(?:last|latest|recent|newest|most recent) (?P<n>\d{{1,2}}|{_NUMS}) (?:e-?mails?|mails?|messages?)"
        rf"(?: in my inbox)?")),
    Route("email_awaiting", "messages_replies", _rx(
        r"(?:who(?:'s| is)|who are|is anyone|anyone) (?:still )?waiting (?:for|on) (?:a |my )?(?:reply|response|answer)"
        r"(?: from me)?|(?:what|which) e-?mails? (?:do i )?(?:still )?(?:need|have) to (?:reply to|answer)|"
        r"(?:what|which|any) e-?mails? (?:still )?(?:need|needing) (?:a )?(?:reply|replies|response)|"
        r"(?:any )?e-?mails? (?:i )?(?:haven'?t|have not) (?:replied to|answered)|who do i owe a reply")),
    Route("email_important", "messages_list", _rx(
        rf"(?:what(?:'s| is)|anything) important(?: in my (?:inbox|e-?mails?|mail))?(?: {_WHEN})?")),
    Route("email_important", "messages_list", _rx(
        rf"(?:(?:are there |do i have )?any |show(?: me)? |list )?important (?:e-?mails?|mails?)"
        rf"(?: from (?:my |the )?{_WHO})?(?: {_WHEN})?")),
    Route("messages_list", "messages_list", _rx(
        rf"(?:(?:are there |do i have |have i got |got )?any |check |show(?: me)? |list |what(?:'s| is| are) )?"
        rf"(?:my |the )?(?P<kind>new|unread|recent|latest)?\s*(?:e-?mails?|mails?|inbox)(?: in my inbox)?"
        rf"(?: from (?:my |the )?{_WHO})?(?: {_WHEN})?")),
    Route("messages_list", "messages_list", _rx(
        rf"(?:any )?(?P<kind>unread|new|important)(?: ones?| e-?mails?| mails?)? from (?:my |the )?{_WHO}"
        rf"(?: {_WHEN})?")),
    Route("messages_search", "messages_search", _rx(
        r"(?:(?:is there |are there |do i have )?any(?:thing| e-?mails?| mails?)?|(?:show(?: me)? |find )?"
        r"(?:e-?mails?|mails?)) (?:about|regarding|on|re) (?:the )?(?P<q>[\w .'&/-]{2,60}?)")),
    Route("messages_search", "messages_search", _rx(
        # (sender TYPES like "from professors" are caught by the list routes above, which come first)
        r"(?:(?:any|show(?: me)?|find) )?(?:e-?mails?|mails?|anything) from (?P<s>[\w .'-]{2,40}?)"
        r"(?: (?:about|regarding|on) (?:the )?(?P<q>[\w .'&/-]{2,60}?))?")),
    Route("messages_read", "messages_read", _rx(
        r"(?:read|open|show(?: me)?) (?:e-?mail |mail |number |no\.? |#)?(?P<n>\d{1,2})|"
        r"(?:read|open|show(?: me)?) the (?P<ord>first|second|third|fourth|fifth|latest|last|top) (?:one|e-?mail|mail)")),
    # "summarise my weekly digest email" / "open the placement cell email" / "read the latest email from the IT
    # helpdesk": search, then read: never depends on the model choosing a tool (Step 5 fix 9)
    Route("email_summary", "messages_read", _rx(
        r"(?:(?:summari[sz]e|sum up|tl;?dr(?: of)?|give me (?:a |the )?summary of|what(?:'s| is) in|what does)\s+)"
        r"(?:my |the |that |this )?(?:latest |last |newest |new |recent )?(?:(?P<x>[\w .'&/@()-]{2,60}?) "
        r"(?:e-?mail|mail|message)|(?:e-?mail|mail|message) (?:from|about|regarding|on) (?P<y>[\w .'&/@()-]{2,60}?))"
        r"(?: say| about)?")),
    Route("email_open", "messages_read", _rx(
        r"(?:open|read|show(?: me)?|pull up)\s+(?:my |the |that |this )?(?:latest |last |newest |new |recent )?"
        r"(?:(?P<x>[\w .'&/@()-]{2,60}?) (?:e-?mail|mail|message)|(?:e-?mail|mail|message) (?:from|about|regarding|"
        r"on) (?P<y>[\w .'&/@()-]{2,60}?)|(?P<it>it|that one|this one))")),
]
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
            "ten": 10, "a couple of": 2, "a few": 3}
_NOT_A_NAME = {"my", "the", "a", "an", "this", "that", "new", "latest", "last", "newest", "recent", "first", "next",
               "one", "an important", "important"}  # never "it": "the IT email" is the IT helpdesk
# While a draft is open: revisions, test-send and send skip the model (sends still go through the safety gate).
_ADJ = (r"shorter|longer|more formal|less formal|more casual|less casual|friendlier|politer|more polite|simpler|"
        r"warmer|more direct|less direct|clearer|briefer|crisper|more concise|more professional")
DRAFT_ROUTES = [
    # placeholders left: a TEST may go "anyway"; a real send never does ("send anyway" gets the plain refusal)
    Route("email_test_anyway", "message_test_send", _rx(
        r"(?:(?:test[- ]?send|send(?: me)? (?:a )?(?:test|copy))(?: it)?(?: to (?:me|myself))? anyway|"
        r"send (?:it )?to (?:me|myself) anyway)")),
    Route("email_send_anyway", "message_send", _rx(r"(?:send(?: it)?|go ahead and send(?: it)?) anyway")),
    Route("email_test", "message_test_send", _rx(
        r"(?:test[- ]?send(?: it)?(?: to (?:me|myself))?|send (?:it |a test |a copy |the draft )?to (?:me|myself)"
        r"(?: first)?|send me a (?:test|copy)(?: first)?)")),
    Route("message_send", "message_send", _rx(
        r"(?:ok(?:ay)?,? |yes,? |great,? |perfect,? )?(?:send it(?: now)?|send the (?:e-?mail|mail|draft|"
        r"(?:whats ?app )?(?:message|msg|text))(?: now)?|send|go ahead and send(?: it)?)")),
    Route("message_revise", "message_revise", _rx(
        rf"(?P<c>(?:make it |a (?:bit|little) |slightly |much )?(?:{_ADJ})|make it (?:more|less|sound) .{{2,40}}|"
        r"(?:add|mention|say|include) (?:that|this|a line|a sentence|a note|the fact that|in that)\b.{2,200}|"
        r"(?:add|give|put in) (?:some |more |a (?:bit|little) more )?(?:details?|context)\b.{0,80}|"
        r"(?:expand|elaborate|flesh) (?:on )?(?:it|this|that)?(?: out)?\b.{0,40}|"
        r"(?:remove|delete|drop|cut) (?:the )?(?:last|first|opening|closing|second|third)? ?(?:line|sentence|"
        r"greeting|sign-?off|paragraph|bit|part)\b.{0,80}|(?:remove|delete|drop|cut) ['\"‘“].{1,80}['\"’”]|"
        r"(?:change|replace|swap) ['\"‘“].{1,80}?['\"’”] (?:to|with|for) .{1,80}|"
        r"(?:change|set) the (?:subject|greeting|sign-?off|recipient) .{2,120}|(?:also )?cc .{3,120}|"
        r"(?:their|his|her|the|prof(?:essor)?'?s?|the (?:prof|ta)'?s) (?:e-?mail(?: address)?|address) is .{3,120}|"
        r"don'?t mention .{3,120})")),
]


# "change the subject to X and send it to me": a revision + a send in one line (Step 5 fix B6)
_AND_SEND = re.compile(
    r"^\s*(?P<change>.+?)[,;]?\s+(?:and|then|&)\s+(?:then\s+)?(?:please\s+)?(?P<send>"
    r"(?:test[- ]?send|send)(?: it| the draft| the e-?mail| this)?(?: over)?(?: to (?P<me>me|myself))?(?: first| now)?|"
    r"send me a (?P<copy>test|copy)(?: first)?|test[- ]?send(?: it)?(?: to (?:me|myself))?)\s*[.!]?\s*$", re.I)


def split_revise_and_send(text: str) -> tuple[str, str] | None:
    """(the change, 'email_test_send' or 'email_send') when one line asks for a revision AND a send."""
    m = _AND_SEND.match(text)
    if not m:
        return None
    send = m.group("send").lower()
    tool = "message_test_send" if (m.group("me") or m.group("copy") or send.startswith("test")) else "message_send"
    return m.group("change").strip(), tool


def revise_route() -> Route:
    return next(r for r in DRAFT_ROUTES if r.tool == "message_revise")


def route_for(tool: str) -> Route:
    return next(r for r in DRAFT_ROUTES + EMAIL_ROUTES if r.tool == tool)


def match_email(text: str, draft_open: bool, today=None) -> tuple[Route, dict] | None:
    """Email and WhatsApp commands that skip the model. A message that names WhatsApp always means WhatsApp.
    Past days in a chat request ("yesterday's", "on Monday", "last 3 days", "14 Dec") become real local dates."""
    hit = _with_days(text, draft_open, today)
    if hit is None:
        return None
    route, args = hit
    if (re.search(r"(?i)\bwhats ?app\b", text) and route.tool.startswith("messages_") and "channel" not in args):
        args = {**args, "channel": "whatsapp"}
        if "email" in args and route.tool == "messages_read":
            args["chat"] = args.pop("email")
    return route, args


_DAY_ROUTES = ("chat_summary", "chat_said", "chat_talk", "chat_day_list")


def _with_days(text: str, draft_open: bool, today=None) -> tuple[Route, dict] | None:
    from core import days as daysmod
    from core.when import now_local

    today = today or now_local().date()
    found, rest = daysmod.extract(text, today)
    if found and found != [today] and rest and rest != text:
        hit = _match_email(rest, draft_open, only=_DAY_ROUTES)
        if hit is not None:
            route, args = hit
            args = {k: v for k, v in args.items() if k not in ("period", "since_hours", "limit", "plain")}
            if route.name == "chat_day_list" and not re.search(r"(?i)\b(?:whats ?app|wa|text(?:ed)?)\b", text):
                args["loose"] = True  # no app named: only when WhatsApp is connected
            if route.name == "chat_said":
                args["summary"] = False  # what they said: the messages themselves
            return route, {**args, "days": [d.isoformat() for d in found]}
    return _match_email(text, draft_open)


def _match_email(text: str, draft_open: bool, only: tuple[str, ...] = ()) -> tuple[Route, dict] | None:
    """Email commands that skip the model. Draft routes only while a draft is open."""
    routes = (DRAFT_ROUTES if draft_open else []) + CHAT_ROUTES + EMAIL_ROUTES
    if only:
        routes = [r for r in routes if r.name in only]
    for route in routes:
        m = route.pattern.match(text)
        if not m:
            continue
        g = m.groupdict()
        wa = {"channel": "whatsapp"}
        if route.name == "chat_unread":
            return route, {**wa, "which": "unread"}
        if route.name == "chat_day_list":
            return route, {**wa, "which": "recent", "who_wrote": True}
        if route.name == "chat_photo":
            return route, {**wa, "chat": (g.get("g") or g.get("who") or "it").strip(), "photo": True}
        if route.name == "email_new":
            to = g["to"].strip()
            if re.search(r"(?i)\b(?:on|via|over) whats ?app\b", text):
                return None  # a WhatsApp message: the chat draft path handles it
            how = g["how"].lower()
            about = g["about"].strip().rstrip(".!")
            if how.startswith("asking"):
                about = how + " " + about
            return route, {"channel": "email", "to": to, "about": about}
        if route.name == "chat_todo":
            kind = g["kind"].lower()
            if "mail" in kind:
                return route, {"email": g["x"].strip()}
            return route, {**wa, "chat": g["x"].strip(), "since_hours": 72}
        if route.name == "chat_did_reply":
            return route, {**wa, "direction": "did_they_reply", "person": (g.get("who") or g.get("who2")).strip()}
        if route.name == "chat_followup":
            return route, {**wa, "chat": "it", "period": "today", "summary": True}
        if route.name == "chat_all_unread":
            return route, {**wa, "which": "unread", "all": True}
        if route.name == "chat_summary":
            per = (g.get("per") or "today").replace("from today", "today").replace("this morning", "today")
            name = re.sub(r"(?i)\s+(?:on\s+)?whats ?app$", "", g["g"].strip())
            out = {**wa, "chat": name, "period": per, "summary": True}
            if not g.get("per") and not g.get("all"):
                out["plain"] = True  # "summarise Sunny": a DM gets the perceptive-friend reading (groups: today)
            if g.get("all"):  # "overall": the last 7 days, not just today
                out = {**wa, "chat": name, "when": "last 7 days", "summary": True, "overall": True}
            if not g.get("kind") and not g.get("wa"):
                out["loose"] = True  # no "group"/"chat"/"WhatsApp": only if such a chat exists
            return route, out
        if route.name == "chat_vibe":
            return route, {**wa, "chat": g["who"].strip(), "vibe": True, "summary": True, "loose": True}
        if route.name == "chat_about":
            name = (g.get("g") or "").strip()
            return route, {**wa, "chat": name or "it", "when": "last 7 days", "summary": True, "overall": True}
        if route.name == "chat_talk":
            return route, {**wa, "chat": g["g"].strip(), "period": "today", "summary": True, "loose": True}
        if route.name == "chat_said":
            return route, {**wa, "chat": g["who"].strip(), "limit": 8, **({"since_hours": 24} if g.get("today") else {})}
        if route.name == "message_revise":
            return route, {"change": (g.get("c") or text).strip()}
        if route.name in ("email_test_anyway", "email_send_anyway"):
            return route, {"anyway": True}
        if route.name == "email_last_n":
            n = g["n"].lower()
            return route, {"which": "recent", "limit": int(n) if n.isdigit() else _NUMBERS[n]}
        if route.name in ("email_summary", "email_open"):
            x = (g.get("x") or g.get("y") or g.get("it") or "").strip()
            if g.get("it"):
                x = "it"  # the email just shown
            elif x.lower() in _NOT_A_NAME:
                x = "latest"
            return route, {"email": x}
        if route.name == "email_did_reply":
            return route, {"direction": "did_they_reply", "person": (g.get("who") or g.get("who2") or "").strip()}
        if route.name == "email_awaiting":
            return route, {"direction": "waiting_on_me"}
        if route.name == "messages_read":
            return route, {"email": g.get("n") or g.get("ord") or "1"}
        if route.name == "messages_search":
            if re.fullmatch(r"(?i)(?:this |next |on )?(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|today|tomorrow|"
                            r"tonight|the weekend|this weekend|next week|this week)", (g.get("q") or "").strip()):
                return None  # "do I have anything on friday?" is about the calendar, not an email search
            args = {"query": (g.get("q") or "").strip()}
            if g.get("s"):
                args["sender"] = g["s"].strip()
            return route, args
        if route.tool != "messages_list":
            return route, {}
        from core.mail.people import norm_category

        who = norm_category(re.sub(r"^(?:my|the) ", "", (g.get("who") or "").lower()))
        kind = (g.get("kind") or "").lower()
        which = "important" if route.name == "email_important" or kind == "important" else (
            "recent" if kind in ("recent", "latest") or (who and not kind) else "unread")
        args = {"which": which}
        if who:
            args["sender_type"] = who
        if g.get("when"):
            args["days"] = _DAYS[g["when"].lower()]
        return route, args
    return None


_WHO_LABEL = {"professor": "from professors", "TA": "from TAs", "admin": "from offices", "club": "from clubs",
              "friend": "from friends"}


def _span(days: int) -> str:
    return {1: "today", 2: "since yesterday", 7: "this week", 14: "in the last two weeks"}.get(days,
                                                                                            f"in the last {days} days")


def _email_lines(emails: list[dict]) -> list[str]:
    out = []
    for e in emails:
        flags = [f for f in e.get("flags") or [] if f != "question for you"]
        if "question for you" in (e.get("flags") or []):
            flags.append("asks you something")
        tag = f"  [{', '.join(flags)}]" if flags else ""
        warn = "  WARNING: suspicious, not acted on" if e.get("warning") else ""
        new = "new · " if e.get("unread") else ""
        out.append(f"{e['n']}. {e['from']} ({e['who']}) · {new}{e['subject'] or '(no subject)'} · {e['when']}{tag}{warn}")
        if e.get("preview"):
            out.append(f"   {e['preview']}")
    return out


def email_reply(route: Route, r: dict | None, profile: Profile, status: str, note: str = "") -> str:
    """Plain, exact replies for the email (and WhatsApp) fast lane (the draft itself is shown by the chat)."""
    a = profile.address_as
    if status == "ok" and (r or {}).get("ask"):  # "Which chat do you mean? …"
        return r["ask"]
    if status == "ok" and route.name == "chat_todo":
        return todo_text(r or {})
    if status == "ok" and (r or {}).get("channel") == "whatsapp" and route.tool not in (
            "message_send", "message_test_send", "message_draft", "message_revise"):
        return chat_text(route, r)
    if route.tool in ("message_send", "message_test_send"):
        if status != "ok":
            return note or "Nothing was sent."
        r = r or {}
        if r.get("user_note"):  # WhatsApp: the honest result ("Sent ✓", "Not sent: …", "I'm not sure…")
            return r["user_note"]
        to = r.get("to") if isinstance(r.get("to"), str) else ", ".join(r.get("to") or [])
        if r.get("status") == "opened":  # no Accessibility: the chat is open with the text typed in
            return f"The chat with {to} is open in WhatsApp with your text typed in. Press Send in WhatsApp."
        if r.get("verified") is False:
            return f"Sent to {to}. " + (r.get("note") or "")
        if r.get("status") == "picker_opened":
            return r.get("note") or "WhatsApp's chat picker is open with your text: pick the group and press Send."
        if r.get("test"):
            where = "number" if r.get("channel") == "whatsapp" else "address"
            check = "your Message yourself chat" if r.get("channel") == "whatsapp" else "your inbox"
            return f"Test sent to your own {where} ({to}). Check {check}."
        return f"Sent to {to}."
    if status != "ok":
        detail = re.sub(r"^\w+ failed:\s*", "", note or "the tool failed").rstrip(".")
        return f"I couldn't do that, {a}: {detail}."
    r = r or {}
    if route.tool in ("message_revise", "message_draft"):
        from core.mail.tools import draft_reply

        return draft_reply(r)
    if route.name == "email_summary":
        return email_summary_text(r)
    if route.tool == "messages_read":
        return email_read_text(r)
    if route.tool == "messages_list" and r.get("exact"):
        from core.mail import summary

        emails = r.get("emails") or []
        if not emails:
            return "Your inbox has no emails in that window."
        lines = [f"Your last {len(emails)} email{'s' if len(emails) != 1 else ''}:" if len(emails) == r["exact"] else
                 f"Only {len(emails)} email{'s' if len(emails) != 1 else ''} in that window:"]
        lines += [summary.line(e) for e in emails]
        if any(e.get("warning") for e in emails):
            lines.append(persona.INJECTION_NOTE)
        return "\n".join(lines)
    emails = r.get("emails") or []
    days = r.get("days", 30)
    who = _WHO_LABEL.get(r.get("sender_type", ""), "")
    who = f" {who}" if who else ""
    if route.tool == "messages_search":
        what = " ".join(x for x in (f"about '{r.get('query')}'" if r.get("query") else "",
                                    f"from {r.get('sender')}" if r.get("sender") else "") if x)
        if not emails:
            return f"No email {what} {_span(days)}."
        head = f"{r.get('count', len(emails))} email{'s' if r.get('count', len(emails)) != 1 else ''} {what} {_span(days)}:"
    elif route.tool == "messages_replies" and r.get("direction") == "did_they_reply":
        return did_they_reply_text(r)
    elif route.tool == "messages_replies":
        if not emails:
            return f"No one is waiting on you: nothing unanswered {_span(days)}."
        head = (f"{len(emails)} email{'s' if len(emails) != 1 else ''} asked you something and "
                f"{'have' if len(emails) != 1 else 'has'} no reply yet:")
    else:
        which = r.get("which", "unread")
        label = {"unread": "unread", "important": "important", "recent": "recent"}[which]
        if not emails:
            return f"No {label} email{who} {_span(days)}." if which != "important" else \
                f"Nothing important{who} {_span(days)}."
        head = f"{r.get('count', len(emails))} {label} email{'s' if r.get('count', len(emails)) != 1 else ''}{who} " \
               f"{_span(days)}:"
    lines = [head, *_email_lines(emails)]
    if r.get("more"):
        lines.append(f"(+{r['more']} more)")
    lines.append('Say "read 1", "reply to 2 saying …" or "draft an email to …".')
    if r.get("warning") or any(e.get("warning") for e in emails):
        lines.append(persona.INJECTION_NOTE)  # Robin's own line, every time (Step 5 fix A1)
    return "\n".join(lines)


def did_they_reply_text(r: dict) -> str:
    """'Did X reply?': incoming mail from them after the user's last email to them."""
    if r.get("ask"):  # several professors match: ask which
        return r["ask"]
    replied, waiting = r.get("replied") or [], r.get("no_reply_yet") or []
    who = r.get("person") or "anyone"
    if not replied and not waiting:
        return (r.get("note") or "").split(" Email text")[0] or f"You haven't emailed {who} recently."
    lines = []
    for x in replied:
        rep = x["reply"]
        lines.append(f"{rep['n']}. {x['person']} replied {rep['when']}: {rep['subject'] or '(no subject)'} "
                     f"(you wrote \"{x['you_wrote']}\" {x['sent']})")
    for x in waiting:
        lines.append(f"   No reply yet from {x['person']} to \"{x['you_wrote']}\" (sent {x['sent']}).")
    if len(replied) + len(waiting) == 1:
        head = "Yes." if replied else "Not yet."
    else:
        head = f"{len(replied)} replied, {len(waiting)} not yet:"
    tail = ['Say "read 1" to open the reply.'] if replied else []
    return "\n".join([head, *lines, *tail])


from core.mail.triage import DEADLINE as _DEADLINE  # noqa: E402


# ---------------------------------------------------------------- WhatsApp replies (Step 6), no model
def _chat_note(r: dict) -> list[str]:
    return [persona.CHAT_INJECTION_NOTE] if r.get("warning") or any(
        x.get("warning") for x in r.get("chats") or []) else []


def day_list_lines(r: dict) -> list[str]:
    """'Who messaged me on WhatsApp yesterday?': the chats with messages from others on those local days."""
    chats, period = r.get("chats") or [], r.get("period") or "that day"
    if not chats:
        return [f"No one messaged you on WhatsApp on {period}." + (f" (+{r['hidden']} muted/big groups not counted.)"
                                                                   if r.get("hidden") else "")]
    total = sum(c.get("incoming", 0) for c in chats)
    lines = [f"Yes: {total} message{'s' if total != 1 else ''} in {len(chats)} chat{'s' if len(chats) != 1 else ''} "
             f"on {period}:"]
    for c in chats:
        grp = " (group)" if c.get("group") else ""
        lines.append(f"{c['n']}. {c['chat']}{grp} · {c['incoming']} from them · {c.get('when', '')}")
        if c.get("last"):
            lines.append(f"   {c['last']}")
    if r.get("hidden"):
        lines.append(f"+{r['hidden']} muted/big groups not counted.")
    lines.append('Say "read 1" or "summarise <chat> yesterday".')
    return lines


def chat_text(route: Route, r: dict) -> str:
    from core.mail import summary

    if r.get("ask"):  # several chats match: which one?
        return r["ask"]
    if r.get("days") is not None:
        return "\n".join(day_blocks(r) + _chat_note(r))
    if r.get("summary") is not None:
        grp = f" (group, {r.get('members', 0)} members)" if r.get("group") else ""
        head = f"{r.get('chat')}{grp}, {r.get('period') or 'recently'}:"
        body = r["summary"] or ["Nothing in that period."]
        return "\n".join([head, *body] + _chat_note(r))
    if r.get("photo") is not None:
        p = r["photo"]
        head = f"The latest photo in {r.get('chat')}" + (f" (from {p['from']}, {p['when']})" if p.get("from") else "")
        if p.get("description"):
            return "\n".join([f"{head}: {p['description']}"] + _chat_note(r))
        return f"{head}: {p.get('note') or 'nothing to show'}" if p.get("from") else p.get("note", "")
    if route.tool == "messages_list" and r.get("dates"):
        return "\n".join(day_list_lines(r) + _chat_note(r))
    if route.tool == "messages_list":
        chats = r.get("chats") or []
        if not chats:
            hidden = f" (+{r['hidden']} muted/big groups hidden. Say 'all unread' to see them.)" if r.get("hidden") else ""
            return ("No unread WhatsApp messages." if r.get("which") == "unread" else "No WhatsApp chats yet.") + hidden
        lines = [f"{len(chats)} WhatsApp chat{'s' if len(chats) != 1 else ''} with unread messages:"
                 if r.get("which") == "unread" else f"Your latest {len(chats)} WhatsApp chats:"]
        for c in chats:
            grp = f" (group, {c.get('members', 0)} members)" if c.get("group") else ""
            unread = f" · {c['unread']} unread" if c.get("unread") else ""
            warn = "  WARNING: suspicious, not acted on" if c.get("warning") else ""
            lines.append(f"{c['n']}. {c['chat']}{grp}{unread} · {c.get('when', '')}{warn}")
            if c.get("last"):
                lines.append(f"   {c['last']}")
        if r.get("hidden"):
            lines.append(f"+{r['hidden']} muted/big groups hidden. Say 'all unread' to see them.")
        lines.append('Say "read 1", "what did Riya say" or "summarise the class group chat today".')
        return "\n".join(lines + _chat_note(r))
    if route.tool == "messages_replies":
        if r.get("direction") == "waiting_on_me":
            items = r.get("chats") or []
            if not items:
                return "Nobody on WhatsApp is waiting on you."
            return "\n".join([f"{len(items)} WhatsApp chat(s) where they wrote last:"] +
                              [f"- {x['person']} ({x['when']}): {x['last']}" for x in items] + _chat_note(r))
        replied, waiting = r.get("replied") or [], r.get("no_reply_yet") or []
        if not replied and not waiting:
            return f"You haven't messaged {r.get('person') or 'anyone'} on WhatsApp recently."
        lines = [("Yes." if replied else "Not yet.") if len(replied) + len(waiting) == 1 else
                 f"{len(replied)} replied, {len(waiting)} not yet:"]
        lines += [f"- {x['person']} replied {x['reply']['when']}: {x['reply']['text']}" for x in replied]
        lines += [f"- No reply yet from {x['person']} to \"{x['you_wrote']}\" ({x['sent']})." for x in waiting]
        return "\n".join(lines + _chat_note(r))
    msgs = r.get("messages") or []
    grp = f" (group, {r.get('members', 0)} members)" if r.get("group") else ""
    span = " in the last 24 hours" if r.get("since_hours") == 24 else (
        f" in the last {r['since_hours']:g} hours" if r.get("since_hours") else "")
    if not msgs:
        return f"Nothing in {r.get('chat', 'that chat')}{grp}{span}."
    if route.name == "chat_summary":
        from core.whatsapp.summary import counts_line

        text = "\n".join(m["text"] for m in msgs if not m.get("kind"))
        lines = [f"{r.get('chat')}{grp}{span}: {counts_line(msgs)}"]
        dated = [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if _DEADLINE.search(s) or re.search(
            r"(?i)\b(?:moved|postponed|cancel+ed|rescheduled|on (?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", s)]
        for s in dated[:4]:  # a real deadline as a date; other dated news as it was said
            lines.append(f"- {(summary.due(s) if _DEADLINE.search(s) else '') or s}")
        asks = [m for m in msgs if not m.get("kind") and m["from"] != "you" and m["text"].rstrip().endswith("?")]
        for m in asks[-2:]:
            lines.append(f"- {m['from']} asked: {m['text']}")
        media = [m["kind"] for m in msgs if m.get("kind")]
        if media:
            lines.append(f"- Shared: {', '.join(f'{media.count(k)} {k}' for k in dict.fromkeys(media))} (not opened)")
        lines.append(f"Latest: {msgs[-1]['from']}: {msgs[-1]['text']}")
        return "\n".join(lines + _chat_note(r))
    lines = [f"{r.get('chat')}{grp}{span}, last {len(msgs)}:"]
    lines += [f"- {m['from']} ({m['when']}): {m['text']}" for m in msgs]
    return "\n".join(lines + _chat_note(r))


def day_blocks(r: dict) -> list[str]:
    """One short block per local day, each headed with its real date ("Tue 15 Dec: …"), from real reads."""
    grp = f" (group, {r.get('members', 0)} members)" if r.get("group") else ""
    out = [f"{r.get('chat')}{grp}:"]
    for b in r.get("days") or []:
        if not b.get("count"):
            out.append(f"{b['label']}: nothing.")
            continue
        if b.get("summary") is not None:
            lines = b["summary"]
            out.append(f"{b['label']}: {lines[0] if lines else ''}")
            out += [f"  {x}" for x in lines[1:]]
        else:
            msgs = b.get("messages") or []
            out.append(f"{b['label']}: {b['count']} message{'' if b['count'] == 1 else 's'}.")
            out += [f"  - {m['from']} ({m['when']}): {m['text']}" for m in msgs]
    return out


def todo_text(r: dict) -> str:
    """"Anything I need to do from the X email/chat?": the asks and the deadlines in it, nothing else (no model)."""
    from core.mail import summary

    if r.get("channel") == "whatsapp":
        source = f"the {r.get('chat', '')} chat"
        text = "\n".join(m["text"] for m in r.get("messages") or [] if m.get("from") != "you" and not m.get("kind"))
        asks = [f"{m['from']}: {m['text']}" for m in r.get("messages") or [] if m.get("from") != "you"
                and not m.get("kind") and (m["text"].rstrip().endswith("?") or summary.action(m["text"]))]
        note = persona.CHAT_INJECTION_NOTE
    else:
        source = f"{r.get('from', '')}'s email \"{r.get('subject', '')}\""
        text = r.get("body") or ""
        a = summary.action(text)
        asks = [a] if a else []
        note = persona.INJECTION_NOTE
    due = [summary.due(s, r.get("subject", ""), r.get("date_iso", "")) or s
           for s in re.split(r"(?<=[.!?])\s+|\n+", text) if _DEADLINE.search(s)]
    lines = [f"From {source}:"]
    lines += [f"- Due: {d}" for d in dict.fromkeys(due)][:4]
    lines += [f"- Asks you: {x}" for x in asks][:4]
    if len(lines) == 1:
        lines = [f"Nothing you need to do from {source}: no deadline or request in it."]
    if r.get("warning"):
        lines.append(note)
    return "\n".join(lines)


def email_summary_text(r: dict) -> str:
    """'Summarise my X email': who, the point in one sentence, any deadline / date / action (no model)."""
    from core.mail import summary

    body = r.get("body") or ""
    who = "contact" if r.get("who") == "other" else r.get("who", "")
    lines = [f"{r.get('from', '')} ({who}), {r.get('date', '')}: {summary.point(body, r.get('subject', ''))}"]
    due = summary.due(next((s for s in re.split(r"(?<=[.!?])\s+|\n+", body) if _DEADLINE.search(s)), ""),
                      r.get("subject", ""), r.get("date_iso", ""))
    if due:
        lines.append(f"Due: {due}.")
    asks = summary.action(body)
    if asks:
        lines.append(f"Asks you: {asks}")
    if r.get("rest_summary"):
        lines.append(f"Later in the email: {r['rest_summary']}")
    if r.get("attachments"):
        lines.append("Attachments: " + ", ".join(a for a in r["attachments"] if not a.startswith("(")))
    if r.get("warning"):
        lines.append(persona.INJECTION_NOTE)
    lines.append('Say "read it" for the whole email.')
    return "\n".join(lines)


def email_read_text(r: dict) -> str:
    lines = [f"From: {r.get('from', '')} <{r.get('address', '')}> ({r.get('who', '')}) · {r.get('date', '')}",
             f"Subject: {r.get('subject', '')}"]
    if r.get("cc"):
        lines.append(f"Cc: {r['cc']}")
    lines += ["", (r.get("body") or "").strip()]
    if r.get("rest_summary"):
        lines.append(f"(rest, summarised: {r['rest_summary']})")
    if r.get("attachments"):
        lines.append("Attachments: " + ", ".join(r["attachments"]))
    for e in r.get("earlier") or []:
        lines.append(f"  Earlier, {e.get('from', '')} ({e.get('date', '')}): "
                     f"{(e.get('summary') or e.get('body') or '')[:300]}")
    if r.get("warning"):
        lines.append(persona.INJECTION_NOTE)  # Robin's own line, every time (Step 5 fix A1)
    return "\n".join(lines)


# ---------------------------------------------------------------- "message <name> that <text>" (Step 6 fix)
CHAT_SEND = re.compile(r"^\s*(?:please\s+|robin[, ]+)?(?:text|message|msg|tell|whats ?app|ping)\s+(?P<rest>.+?)\s*$",
                       re.I)
_CONNECTOR = re.compile(r"\s+(?:that|saying|to say|ke liye|bolo ki|ki)\s+|\s*:\s+|\s+-\s+", re.I)
_ON_WA = re.compile(r"(?i)\s+on\s+whats ?app\b|\s+(?:on|via)\s+wa\b")


def split_message(rest: str, score) -> tuple[str, str] | None:
    """'agra ka petha that i am testing' → ('agra ka petha', 'i am testing'): EVERY split (at a connector,
    or after 1-6 words) is tried, and the one whose name really matches someone (`score(name)` 0-1) wins; ties go to
    a connector split, then the longer name. The whole name and the connector are removed from the text."""
    rest = rest.strip()
    tries: list[tuple[str, str, bool]] = []
    for m in _CONNECTOR.finditer(rest):
        tries.append((rest[:m.start()], rest[m.end():], True))
    words = rest.split()
    for n in range(1, min(6, len(words) - 1) + 1):
        tries.append((" ".join(words[:n]), " ".join(words[n:]), False))
    best = None
    for name, body, connector in tries:
        name = _ON_WA.sub("", name).strip(" ,")
        body = re.sub(r"^(?:on\s+whats ?app\s+)?(?:that\s+)?", "", body.strip(), flags=re.I).strip()
        if not name or not body:
            continue
        sc = score(name)
        key = (round(sc, 2), connector, len(name))
        if sc >= 0.85 and (best is None or key > best[0]):
            best = (key, name, body)
    return (best[1], best[2]) if best else None
