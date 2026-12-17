"""WhatsApp's window through the macOS Accessibility API (no screen scraping, no keystrokes into other apps).

- `Item`: one element of WhatsApp's window (role, subrole, identifier, description, title, value, actions, path).
- finders: the message box (the editable text that holds OUR text), the Send button, the chat header texts.
- `press_send`: the fallbacks in order: AXPress on the Send button → AXConfirm on WhatsApp's message box → focus that
  box and post Return to WhatsApp's PROCESS only (CGEventPostToPid). Never a keystroke to whatever app has focus.
- `diagnose`: counts-only description of the window for `manual_check.py --ax` (no text, names or numbers).

`MacEnv` talks to the real Mac (pyobjc); tests use a fake environment with a fake tree (test_send.py).
"""

import re
import time
from dataclasses import dataclass, field

BUNDLE = "net.whatsapp.WhatsApp"
LIST_ROLES = {"AXTable", "AXList", "AXOutline", "AXCollection", "AXScrollArea", "AXRow", "AXCell"}
TEXT_ROLES = {"AXTextArea", "AXTextField"}
_SEND = re.compile(r"^\s*send(?:\s+message)?\s*$|^(?:send|sendbutton|send_button|composersendbutton)$", re.I)
_NOT_SEND = re.compile(r"attach|media|voice|sticker|emoji|record|gif|camera|photo", re.I)
SAFE_WORDS = re.compile(r"^(?:send|attach|emoji|voice message|record|search|back|call|video call|voice call|menu|more|"
                        r"chats?|settings|new chat|archived|starred|sticker|gif|camera|close|minimize|zoom|"
                        r"message|type a message|reply|cancel|done)$", re.I)


@dataclass
class Item:
    role: str = ""
    subrole: str = ""
    identifier: str = ""
    description: str = ""
    title: str = ""
    value: str = ""
    actions: list[str] = field(default_factory=list)
    path: tuple[str, ...] = ()  # roles of the ancestors (window first)
    ref: object = None  # the real AX element (or a fake handle)

    @property
    def in_list(self) -> bool:
        return bool(LIST_ROLES & set(self.path))


COMPOSER_ID = "ChatBar_ComposerTextView"  # WhatsApp's message box (from the user's --ax output)
VOICE_ID = "ChatBar_VoiceMessageButton"  # replaced by the Send button once the box holds text
_CHATBAR_OTHER = re.compile(r"voice|attach|emoji|sticker|camera|plus|more|gif|record|media|menu", re.I)


def find_composer(items: list[Item], text: str) -> Item | None:
    """The message box: ChatBar_ComposerTextView if present, else the editable text holding exactly our text, else
    the last editable text outside lists."""
    named = [i for i in items if i.identifier == COMPOSER_ID]
    if named:
        return named[-1]
    want = " ".join((text or "").split())
    boxes = [i for i in items if i.role in TEXT_ROLES]
    exact = [i for i in boxes if " ".join(str(i.value).split()) == want]
    if exact:
        return exact[-1]
    outside = [i for i in boxes if not i.in_list]
    return outside[-1] if outside else None


def find_send(items: list[Item]) -> Item | None:
    """The Send button: a ChatBar button named Send, or (with the voice button gone, i.e. text is in the box) the
    ChatBar button that took its place; else any button labelled Send outside the message list."""
    bar = [i for i in items if i.identifier.startswith("ChatBar_") and (i.role == "AXButton" or "AXPress" in i.actions)]
    for i in bar:
        if re.search(r"send", i.identifier, re.I) and not _NOT_SEND.search(i.identifier):
            return i
    if bar and not any(i.identifier == VOICE_ID for i in bar):
        new = [i for i in bar if not _CHATBAR_OTHER.search(i.identifier)]
        if len(new) == 1:
            return new[0]
    for i in items:
        if i.in_list:
            continue
        if i.role != "AXButton" and "AXPress" not in i.actions:
            continue
        label = " ".join(x for x in (i.description, i.identifier, i.title) if x)
        if _NOT_SEND.search(label):
            continue
        if any(_SEND.match(x) for x in (i.description, i.identifier, i.title) if x):
            return i
    return None


def header_texts(items: list[Item], composer: Item | None) -> list[str]:
    """Texts of the chat header: static texts / headings / buttons NOT inside the message list, not the message box."""
    out = []
    for i in items:
        if i is composer or i.in_list or i.role in TEXT_ROLES:
            continue
        if i.role in ("AXStaticText", "AXHeading", "AXButton", "AXGroup", "AXWindow"):
            out += [x for x in (i.value, i.title, i.description) if x and str(x).strip()]
    return out


def press_send(env, items: list[Item], text: str) -> str:
    """Try the fallbacks in order. Returns how it was pressed ('button' / 'confirm' / 'return') or '' if nothing
    could be pressed. Every action goes to WhatsApp's own window/process only."""
    btn = find_send(items)
    if btn is not None and env.press(btn):
        return "button"
    box = find_composer(items, text)
    if box is not None and "AXConfirm" in box.actions and env.perform(box, "AXConfirm"):
        return "confirm"
    if box is not None and env.focus(box) and env.return_to_app():
        return "return"
    return ""


def _mask(s: str) -> str:
    s = str(s or "")
    if not s:
        return ""
    if SAFE_WORDS.match(s.strip()):
        return s.strip()
    return f"‹{len(s)} chars›"


def _ident(s: str) -> str:
    return re.sub(r"\d", "#", str(s or ""))[:60]


def diagnose(items: list[Item], limit: int = 250) -> list[str]:
    """Counts-only lines for the elements near the message box and the header (no text, names or numbers)."""
    rows = []
    for n, i in enumerate(items):
        if i.in_list and i.role not in TEXT_ROLES:
            continue  # the messages themselves: skipped
        rows.append(f"{n:4} depth={len(i.path):2} {i.role or '-'}/{i.subrole or '-'} id={_ident(i.identifier) or '-'} "
                    f"desc={_mask(i.description) or '-'} title={_mask(i.title) or '-'} "
                    f"value={'‹' + str(len(str(i.value))) + ' chars›' if i.value else '-'} "
                    f"actions={','.join(a for a in i.actions if a.startswith('AX')) or '-'}")
        if len(rows) >= limit:
            rows.append("… (more elements not shown)")
            break
    send = find_send(items)
    rows.append(f"send button found: {'yes' if send else 'no'}" + (f" (id={_ident(send.identifier) or '-'}, "
                                                                  f"desc={_mask(send.description) or '-'})" if send else ""))
    rows.append(f"editable text fields outside the message list: {sum(1 for i in items if i.role in TEXT_ROLES and not i.in_list)}")
    return rows


class MacEnv:
    """The real Mac (pyobjc: ApplicationServices for AX, Quartz for process-targeted Return, AppKit for apps)."""

    def __init__(self):
        import ApplicationServices as AS  # noqa: N814
        import AppKit
        import Quartz

        self.AS, self.AppKit, self.Q = AS, AppKit, Quartz

    def trusted(self) -> bool:
        return bool(self.AS.AXIsProcessTrusted())

    def _app(self):
        apps = self.AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE)
        return apps[0] if apps else None

    def pid(self) -> int:
        app = self._app()
        return int(app.processIdentifier()) if app else 0

    def frontmost(self) -> str:
        app = self.AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        return str(app.bundleIdentifier() or "") if app else ""

    def activate(self, bundle: str) -> None:
        """Only ever used to put the USER's previous app back; WhatsApp itself is never activated."""
        if bundle == BUNDLE:
            return
        apps = self.AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
        if apps:
            apps[0].activateWithOptions_(0)

    def launch_hidden(self) -> None:
        """Start WhatsApp without bringing it forward: open -g (background) -j (hidden)."""
        import subprocess

        subprocess.run(["open", "-g", "-j", "-b", BUNDLE], check=False, timeout=10, stdin=subprocess.DEVNULL,
                       capture_output=True)

    def hidden(self) -> bool:
        app = self._app()
        return bool(app and app.isHidden())

    def unhide(self) -> bool:
        """Show WhatsApp's window again (after ⌘H) WITHOUT activating it, so Accessibility can reach it."""
        app = self._app()
        return bool(app and app.unhide())

    def hide(self) -> None:
        app = self._app()
        if app:
            app.hide()

    def _get(self, el, attr):
        err, value = self.AS.AXUIElementCopyAttributeValue(el, attr, None)
        return value if err == 0 else None

    def windows(self) -> list:
        pid = self.pid()
        if not pid:
            return []
        return list(self._get(self.AS.AXUIElementCreateApplication(pid), "AXWindows") or [])

    def items(self, max_depth: int = 40, limit: int = 6000) -> list[Item]:
        wins = self.windows()
        if not wins:
            return []
        out: list[Item] = []

        def walk(el, path):
            if len(out) >= limit or len(path) > max_depth:
                return
            err, actions = self.AS.AXUIElementCopyActionNames(el, None)
            item = Item(role=str(self._get(el, "AXRole") or ""), subrole=str(self._get(el, "AXSubrole") or ""),
                        identifier=str(self._get(el, "AXIdentifier") or ""),
                        description=str(self._get(el, "AXDescription") or ""), title=str(self._get(el, "AXTitle") or ""),
                        value=self._get(el, "AXValue") if isinstance(self._get(el, "AXValue"), str) else "",
                        actions=[str(a) for a in (actions or [])] if err == 0 else [], path=path, ref=el)
            out.append(item)
            for ch in self._get(el, "AXChildren") or []:
                walk(ch, path + (item.role,))

        walk(wins[0], ())
        return out

    def press(self, item: Item) -> bool:
        return self.AS.AXUIElementPerformAction(item.ref, "AXPress") == 0

    def perform(self, item: Item, action: str) -> bool:
        return self.AS.AXUIElementPerformAction(item.ref, action) == 0

    def focus(self, item: Item) -> bool:
        return self.AS.AXUIElementSetAttributeValue(item.ref, "AXFocused", True) == 0

    def set_value(self, item: Item, value: str) -> bool:
        return self.AS.AXUIElementSetAttributeValue(item.ref, "AXValue", value) == 0

    def return_to_app(self) -> bool:
        """Return posted to WhatsApp's PROCESS only (never to the frontmost app)."""
        pid = self.pid()
        if not pid:
            return False
        for down in (True, False):
            ev = self.Q.CGEventCreateKeyboardEvent(None, 36, down)
            self.Q.CGEventPostToPid(pid, ev)
            time.sleep(0.02)
        return True

    def open(self, url: str, background: bool) -> None:
        import subprocess

        subprocess.run(["open", *(["-g"] if background else []), url], check=True, timeout=10,
                       stdin=subprocess.DEVNULL, capture_output=True)
