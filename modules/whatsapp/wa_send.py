"""Sending through the official WhatsApp Mac app (no unofficial libraries, ever). Only ever called AFTER the user's
full "yes" in Robin's preview (core/actions/confirm.strict_yes).

1:1 chat, Accessibility ON (fully in the background: WhatsApp is NEVER activated):
  1. remember the frontmost app (and sample it at every step: `front_changed` in the result)
  2. WhatsApp not running → launch it hidden (`open -g -j`); hidden with ⌘H → its window is shown without activating
     it (and hidden again afterwards); on another Space → nothing special, Accessibility reaches it there
  3. open the chat in the BACKGROUND: `open -g whatsapp://send?phone=…&text=…`
  4. check the open chat's title matches the recipient; if not: clear the text, abort, nothing is pressed
  5. make sure ChatBar_ComposerTextView's AXValue is the text (set it if the link didn't)
  6. press the Send button that replaces ChatBar_VoiceMessageButton once text exists (AXPress) → else AXConfirm on
     the composer → else Return posted to WhatsApp's PROCESS only. Never a keystroke into whatever app has focus.
  7. verify the message now shows as sent in WhatsApp's database (`how` says which method did it)
1:1 chat, Accessibility OFF: the chat opens with the text typed in and the user presses Send ("Press Send in WhatsApp.").
group: the link can't name a group, so WhatsApp's own picker opens with the text; the user picks the group and sends.
media: never.

FakeSender (tests, benchmarks) records what would have happened; nothing is opened.
"""

import json
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

from wa_errors import WaError  # noqa: F401

BUNDLE = "net.whatsapp.WhatsApp"

def digits(phone: str) -> str:
    return "".join(ch for ch in phone or "" if ch.isdigit())


def chat_link(phone: str, text: str) -> str:
    return f"whatsapp://send?phone={digits(phone)}&text={quote(text, safe='')}"


def picker_link(text: str) -> str:
    return f"whatsapp://send?text={quote(text, safe='')}"


def title_matches(texts: list[str], names: list[str]) -> bool:
    """Does the open chat show the recipient (a name, or the number in any spacing)?"""
    shown = [" ".join(str(t).split()).lower() for t in texts if str(t).strip()]
    for n in names:
        n2 = " ".join((n or "").split()).lower()
        if n2 and any(n2 == t or t.startswith(n2) for t in shown):
            return True
        d = digits(n)
        if len(d) >= 7 and any(digits(t).endswith(d[-10:]) for t in shown if len(digits(t)) >= 7):
            return True
    return False


class FrontWatch:
    """Samples which app is in front at every step of a send, so Robin can say whether the user's screen ever
    changed (A1: "measure whether the frontmost app ever changed")."""

    def __init__(self, env):
        self.env = env
        self.first = self._now()
        self.seen: list[str] = [self.first]

    def _now(self) -> str:
        try:
            return self.env.frontmost() or ""
        except Exception:
            return ""

    def sample(self) -> None:
        f = self._now()
        if f and f != self.seen[-1]:
            self.seen.append(f)

    @property
    def changed(self) -> bool:
        return any(f != self.first for f in self.seen)


class RealSender:
    """The real app through `env` (wa_ax.MacEnv; tests pass a fake with a fake AX tree). WhatsApp is NEVER activated:
    it may be hidden (⌘H), on another Space or not running (then it is launched hidden). Returns one honest status:
    sent (seen in WhatsApp's database) / not_sent (left typed, or cleared after a wrong chat) / unsure / opened, plus
    `how` (button / confirm / return), `front_changed` (did the frontmost app ever change) and `launched`."""

    def __init__(self, env=None, sleep: Callable[[float], None] = time.sleep, wait: float = 6.0):
        if env is None:
            from wa_ax import MacEnv

            env = MacEnv()
        self.env = env
        self._sleep = sleep
        self.wait = wait
        self.watch: FrontWatch | None = None

    def sleep(self, s: float) -> None:
        self._sleep(s)
        if self.watch is not None:
            self.watch.sample()

    def _wait_for(self, check: Callable[[], object], seconds: float, step: float = 0.15):
        deadline = time.monotonic() + seconds
        out = check()
        while not out and time.monotonic() < deadline:
            self.sleep(step)
            out = check()
        return out

    def send_to_chat(self, phone: str, text: str, names: list[str] | None = None,
                     verify: Callable[[], bool] | None = None) -> dict:
        from wa_ax import find_composer, find_send, header_texts, press_send

        names = [n for n in (names or []) if n] + [phone]
        if not self.env.trusted():  # no Accessibility: the chat opens with the text typed in; the user sends
            self.env.open(chat_link(phone, text), background=False)
            return {"status": "opened", "to": phone, "note": "Press Send in WhatsApp."}
        self.watch = watch = FrontWatch(self.env)
        front = watch.first
        launched = False
        if not self.env.pid():  # not running: launch it HIDDEN (open -g -j), never in front
            self.env.launch_hidden()
            launched = True
            self._wait_for(self.env.pid, self.wait)
        self.env.open(chat_link(phone, text), background=True)  # WhatsApp is not activated
        watch.sample()
        unhid = False
        if not self._wait_for(self.env.windows, self.wait / 2) and self.env.hidden():
            unhid = self.env.unhide()  # ⌘H hides every window from Accessibility: show it WITHOUT activating
            self._wait_for(self.env.windows, self.wait / 2)
        extra = {"launched": launched, **({"unhid": True} if unhid else {})}

        def done(out: dict) -> dict:
            if unhid:
                self.env.hide()
            self._restore(front)
            watch.sample()
            return {**out, **extra, "front_changed": watch.changed}

        state = {"items": [], "box": None}

        def composer_ready():
            state["items"] = items = self.env.items()
            state["box"] = box = find_composer(items, text)
            return box

        box = self._wait_for(composer_ready, self.wait, 0.4)
        if box is None:
            return done({"status": "not_sent", "to": phone, "reason": "no_box",
                         "note": "I couldn't reach WhatsApp's message box, so I didn't press Send."})
        items = state["items"]
        if not title_matches(header_texts(items, box), names):
            self.env.set_value(box, "")  # never leave a message that could go to the wrong chat
            return done({"status": "not_sent", "to": phone, "reason": "wrong_chat", "cleared": True,
                         "note": f"The chat that opened in WhatsApp wasn't {names[0]}, so I didn't press Send and "
                                 "cleared the text I typed there."})
        if " ".join(str(box.value).split()) != " ".join(text.split()):
            self.env.set_value(box, text)  # the link didn't fill it (or a draft was there): set the box's AXValue
        # once text exists, WhatsApp swaps the voice-message button for Send: wait briefly for it to appear
        if self._wait_for(lambda: find_send(composer_ready() and state["items"]), 2.0):
            items = state["items"]
        how = press_send(self.env, items, text)
        if verify is not None and how:
            for _ in range(12):
                self.sleep(0.5)
                if verify():
                    return done({"status": "sent", "to": phone, "verified": True, "how": how})
        if not how:
            return done({"status": "not_sent", "to": phone, "reason": "no_button"})
        return done({"status": "unsure", "to": phone, "how": how})

    def _restore(self, front: str) -> None:
        """Only if something else came forward (it shouldn't): put the user's app back. WhatsApp is never activated."""
        try:
            now = self.env.frontmost()
        except Exception:
            return
        if front and now and now != front:
            try:
                self.env.activate(front)
            except Exception:
                pass

    def open_picker(self, text: str) -> dict:
        self.env.open(picker_link(text), background=False)
        return {"status": "picker_opened"}


class FakeSender:
    """Records sends in a JSON file instead of opening anything (tests, benchmarks)."""

    def __init__(self, state: str | Path):
        self.state = Path(state)

    def _load(self) -> dict:
        try:
            return json.loads(self.state.read_text())
        except (OSError, ValueError):
            return {"sent": [], "pickers": []}

    def _save(self, s: dict) -> None:
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps(s))

    def send_to_chat(self, phone: str, text: str, names: list[str] | None = None,
                     verify: Callable[[], bool] | None = None) -> dict:
        s = self._load()
        s["sent"].append({"phone": phone, "text": text, "link": chat_link(phone, text)})
        self._save(s)
        return {"status": "sent", "to": phone}

    def open_picker(self, text: str) -> dict:
        s = self._load()
        s["pickers"].append({"text": text, "link": picker_link(text)})
        self._save(s)
        return {"status": "picker_opened"}
