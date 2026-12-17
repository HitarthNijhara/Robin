"""The message tools the model sees, shared by email and WhatsApp (Step 6): ONE set of tools with a `channel`
argument instead of a second set per app, so the prompt (and RAM) doesn't grow with every messenger.

    messages_list · messages_search · messages_read · messages_replies     (read: outside content)
    message_draft · message_revise                                         (local: a draft, never sent)
    email_reply · email_forward                                            (email only)
    message_send · message_test_send                                       (external_write: preview + strict yes)

`MessagingTools` routes each call to core/mail/tools.MailTools (channel "email", the default) or
core/whatsapp/tools.ChatTools (channel "whatsapp"). Drafts live in ONE drafter, so "make it shorter", "send it" and
"test-send it to me" always act on the current draft, whichever app it is for.
"""

from collections.abc import Callable

from core.tools.base import Tool, ToolError, params

S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}
N = {"type": "number"}
CH = {"type": "string", "enum": ["email", "whatsapp"],
      "description": "email (default) or whatsapp (WhatsApp chats, groups, texts)"}
CHANNELS = ("email", "whatsapp")

# name, kind, description, parameters, tags, outside_content
SPECS = [
    ("messages_list", "read",
     "List new or recent messages, newest first. channel='email' (default): unread, recent or important emails, "
     "optionally only from professors, TAs, admin, clubs or friends; limit = exactly how many the user asked for. "
     "channel='whatsapp': WhatsApp chats with unread messages (which='unread') or the latest chats. Examples: 'any "
     "important emails from professors this week?' → which='important', sender_type='professor', days=7; 'unread "
     "WhatsApp?' → channel='whatsapp', which='unread'",
     params({"channel": CH, "which": {**S, "enum": ["unread", "recent", "important"]},
             "sender_type": {**S, "description": "email: professor, TA, admin, club, friend or empty for everyone"},
             "days": {**I, "description": "how far back; default 30"},
             "limit": {**I, "description": "exactly how many the user asked for ('my last 5 emails' → 5)"},
             "all": {**B, "description": "whatsapp: also muted, archived and big groups"}}),
     ["email", "emails", "inbox", "mail", "unread", "important", "new emails", "professors", "whatsapp", "chats",
      "messages"], True),
    ("messages_search", "read",
     "Search messages by words and/or person (last 30 days unless they say otherwise). channel email (default) or "
     "whatsapp. Examples: 'emails from Prof Rao about the lab' → query='lab', sender='Prof Rao'; 'what did Riya say "
     "about the library on WhatsApp?' → channel='whatsapp', query='library', sender='Riya'",
     params({"channel": CH, "query": {**S, "description": "topic words, e.g. 'end-sem'"},
             "sender": {**S, "description": "a person as the user said it, or an address/number"}, "days": I}),
     ["email", "emails", "mail", "about", "from", "search", "anything about", "said", "say", "whatsapp"], True),
    ("messages_read", "read",
     "Open one email (with its thread) or one WhatsApp chat (its latest messages) to read or summarise it. Email: "
     "email = its number from the last list, or words from its subject or sender. WhatsApp: channel='whatsapp', "
     "chat = the person or group, as the user said it (any words are a name, never a placeholder); period='today' / "
     "'yesterday' / 'this week'. Examples: 'read the second one' → email='2'; 'what did "
     "the class group say today?' → channel='whatsapp', chat='class group', period='today'",
     params({"channel": CH, "email": S, "chat": {**S, "description": "whatsapp: person or group name"},
             "since_hours": {**N, "description": "whatsapp: only messages from the last N hours"},
             "period": {**S, "enum": ["today", "yesterday", "this week"], "description": "whatsapp: that period"},
             "when": {**S, "description": "whatsapp: other days in the user's words ('Monday', '14 Dec', 'last 3 "
                      "days', 'the day before Tue 15 Dec'); Robin works out the dates"},
             "limit": {**I, "description": "whatsapp: how many messages; default 15"}}),
     ["read", "open", "summarise", "summarize", "what does", "say", "said", "group", "chat", "missed", "miss"], True),
    ("messages_replies", "read",
     "Replies, in either direction. direction='did_they_reply': did someone answer the USER's message? (their "
     "messages after the user's last one to them). direction='waiting_on_me': messages someone sent the user that "
     "the USER hasn't answered yet. channel email (default) or whatsapp. Examples: 'did my professor reply?' → "
     "direction='did_they_reply', person='my professor'; 'did Riya reply on WhatsApp?' → channel='whatsapp', "
     "direction='did_they_reply', person='Riya'; 'who's waiting for a reply from me?' → direction='waiting_on_me'",
     params({"channel": CH, "direction": {**S, "enum": ["did_they_reply", "waiting_on_me"]},
             "person": {**S, "description": "did_they_reply only: who, as the user said it; empty = everyone"},
             "days": {**I, "description": "how far back; default 30 (did_they_reply) or 14 (waiting_on_me)"}},
            ["direction"]),
     ["waiting", "reply", "replied", "answer", "answered", "respond", "responded", "owe", "got back"], True),
    ("message_draft", "local",
     "Write a NEW message in the user's own voice as a draft (never sends). channel='email' (default) saves it in "
     "Mail's Drafts; channel='whatsapp' for a WhatsApp message or text (the user's casual chat voice). to: the person "
     "or group as the user said it. about: what it should say, with every fact the user gave. Never write the text "
     "yourself. Examples: 'draft an email to Prof Rao asking for an extension on Friday's assignment' → to='Prof Rao', "
     "about='ask for an extension on Friday's assignment'; 'message Riya on WhatsApp that I'll be late' → "
     "channel='whatsapp', to='Riya', about=\"I'll be late\"",
     params({"channel": CH, "to": S, "about": S, "details": {**S, "description": "extra facts the user gave, if any"}},
            ["to", "about"]),
     ["draft", "email", "write", "mail", "compose", "message", "text", "tell", "whatsapp"], False),
    ("message_revise", "local",
     "Change the current draft (email or WhatsApp). change: the user's instruction as they said it. Use this for "
     "'shorter', 'more formal', 'add that I was sick', 'remove the last line', 'cc someone', 'their address is …'. "
     "Example: 'make it shorter' → change='make it shorter'",
     params({"change": S}, ["change"]),
     ["shorter", "longer", "formal", "casual", "add", "remove", "change", "revise", "edit"], False),
    ("email_reply", "local",
     "Draft an EMAIL reply in the user's voice with the original quoted (never sends). email: its number from the last "
     "list or words from its subject or sender. about: what the user wants to say. Example: 'reply to the TA saying "
     "I'll submit by Monday' → email='TA', about='I'll submit by Monday'",
     params({"email": S, "about": S, "reply_all": B}, ["email", "about"]),
     ["reply", "respond", "answer", "write back"], True),
    ("email_forward", "local",
     "Draft a forward of an EMAIL to someone (never sends; the preview names the recipient). email: its number or "
     "words from its subject/sender. to: who it goes to. note: a short message to add, if any. Example: 'forward the "
     "lab schedule email to Riya' → email='lab schedule', to='Riya'",
     params({"email": S, "to": S, "note": S}, ["email", "to"]),
     ["forward", "fwd", "pass on"], True),
    ("message_send", "external_write",
     "Send the current draft (email or WhatsApp). Robin shows the full preview and the user must type yes. Use this "
     "only when the user clearly says to send the draft. Example: 'send it'",
     params({"anyway": B}), ["send it", "send the email", "send the draft", "send", "send the message"], False),
    ("message_test_send", "external_write",
     "Send the current draft as a TEST to the user's OWN address or number only (their 'Message yourself' chat for "
     "WhatsApp). Use this when the user says test-send, send it to me first or send me a copy. anyway=true only when "
     "the user says to test it with the [placeholders] still in. Example: 'test-send it to myself'",
     params({"anyway": B}), ["test", "test-send", "to myself", "to me first", "copy to me"], False),
]
NAMES = [s[0] for s in SPECS]
READ_TOOLS = ("messages_list", "messages_search", "messages_read", "messages_replies")
DRAFT_TOOLS = ("message_draft", "message_revise", "email_reply", "email_forward")
# tool → MailTools method (channel "email")
MAIL_METHOD = {"messages_list": "email_list", "messages_search": "email_search", "messages_read": "email_read",
               "messages_replies": "email_replies", "message_draft": "email_draft", "message_revise": "email_revise",
               "email_reply": "email_reply", "email_forward": "email_forward", "message_send": "email_send",
               "message_test_send": "email_test_send"}
# tool → ChatTools method (channel "whatsapp")
CHAT_METHOD = {"messages_list": "list", "messages_search": "search", "messages_read": "read",
               "messages_replies": "replies", "message_draft": "draft", "message_revise": "revise",
               "message_send": "send", "message_test_send": "test_send"}


def channel_of(a: dict) -> str:
    c = str((a or {}).get("channel") or "email").strip().lower()
    return "whatsapp" if c in ("whatsapp", "wa", "chat", "text", "sms", "whats app") else "email"


def spec_tools(func_for: Callable[[str], Callable[[dict], object]] | None = None) -> list[Tool]:
    """The message tools with their real names/descriptions/parameters (benchmarks attach mocked functions)."""
    out = []
    for name, kind, desc, prm, tags, outside in SPECS:
        out.append(Tool(name=name, description=desc, parameters=prm, kind=kind,
                        func=(func_for(name) if func_for else (lambda a: {"status": "ok"})), source="messaging",
                        outside_content=outside, tags=list(tags), group="email",
                        sandboxed=name == "message_test_send"))
    return out


class MessagingTools:
    """Routes the shared message tools to email or WhatsApp."""

    def __init__(self, mail=None, chats=None):
        self.mail = mail
        self.chats = chats
        self.drafter = (mail or chats).drafter if (mail or chats) else None

    def _target(self, name: str, a: dict):
        """(object, method name) for this call: the draft's channel for revise/send, else the `channel` argument."""
        if name in ("email_reply", "email_forward"):
            channel = "email"
        elif name in ("message_revise", "message_send", "message_test_send"):
            d = self.drafter.current if self.drafter else None
            channel = getattr(d, "channel", "email") if d is not None else channel_of(a)
        else:
            channel = channel_of(a)
        if channel == "whatsapp":
            if self.chats is None:
                raise ToolError("WhatsApp isn't set up yet. Fix: run  uv run robin setup whatsapp  and restart me")
            return self.chats, CHAT_METHOD[name]
        if self.mail is None:
            raise ToolError("email isn't set up yet. Fix: run  uv run robin setup mail  and restart me")
        return self.mail, MAIL_METHOD[name]

    def call(self, name: str, a: dict):
        obj, method = self._target(name, a)
        return getattr(obj, method)(a)

    def _precheck(self, name: str) -> Callable[[dict], str | None]:
        def check(a: dict) -> str | None:
            if self.drafter is None or self.drafter.current is None:
                return ("There's no draft to test yet. Ask me to draft it first." if name == "message_test_send"
                        else "There's no draft to send yet. Ask me to draft it first.")
            obj, _ = self._target(name, a)
            return (obj.test_precheck if name == "message_test_send" else obj.send_precheck)(a)
        return check

    def _action(self, name: str):
        def action(a: dict):
            obj, _ = self._target(name, a)
            return (obj.test_action if name == "message_test_send" else obj.send_action)(a)
        return action

    def tools(self) -> list[Tool]:
        out = spec_tools(lambda n: (lambda a, n=n: self.call(n, a)))
        for t in out:
            if t.name in ("message_send", "message_test_send"):
                t.precheck, t.to_action = self._precheck(t.name), self._action(t.name)
        return out
