"""The real sender's logic with the Mac replaced by a FAKE environment and a FAKE Accessibility tree: no app is
opened, no key is pressed, nothing is sent. Background send, the fallbacks, the wrong-chat abort (text cleared), the
no-Accessibility path, honest results and the counts-only diagnostic."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from wa_ax import Item, diagnose, find_composer, find_send, header_texts  # noqa: E402
from wa_send import BUNDLE, RealSender, title_matches  # noqa: E402

PHONE = "+91 00000 00002"
TEXT = "on my way"


def tree(header="Riya Friend", text=TEXT, button=True, button_desc="Send", confirm=False):
    """A WhatsApp-like window: header, the message list (with a message mentioning another name), the box, Send."""
    w = ("AXWindow",)
    items = [Item(role="AXWindow", title="WhatsApp"),
             Item(role="AXStaticText", value=header, path=w + ("AXGroup",)),
             Item(role="AXStaticText", value="Mom said hi", path=w + ("AXScrollArea", "AXTable", "AXRow")),
             Item(role="AXTextArea", value=text, identifier="ComposerTextView", path=w + ("AXGroup",),
                  actions=["AXConfirm"] if confirm else [])]
    if button:
        items.append(Item(role="AXButton", description=button_desc, path=w + ("AXGroup",), actions=["AXPress"]))
    items.append(Item(role="AXButton", description="Attach", path=w + ("AXGroup",), actions=["AXPress"]))
    return items


class FakeEnv:
    def __init__(self, items, trusted=True, front="com.apple.Terminal", press_ok=True, needs_front=False,
                 running=True, hidden=False):
        self._items, self._trusted, self.front, self.press_ok = items, trusted, front, press_ok
        self.needs_front = needs_front
        self.running, self.is_hidden = running, hidden
        self.log: list[tuple] = []

    def pid(self):
        return 4242 if self.running else 0

    def launch_hidden(self):
        self.log.append(("launch_hidden",))
        self.running, self.is_hidden = True, True

    def windows(self):
        return [] if (not self.running or self.is_hidden) else ["window"]

    def hidden(self):
        return self.is_hidden

    def unhide(self):
        self.log.append(("unhide",))
        self.is_hidden = False
        return True

    def hide(self):
        self.log.append(("hide",))
        self.is_hidden = True

    def trusted(self):
        return self._trusted

    def frontmost(self):
        return self.front

    def activate(self, bundle):
        self.log.append(("activate", bundle))
        if bundle == BUNDLE:
            self.needs_front = False

    def open(self, url, background):
        self.log.append(("open", url, background))

    def items(self):
        return [] if not self.windows() else self._items

    def press(self, item):
        ok = self.press_ok and not self.needs_front
        self.log.append(("press", item.description, ok))
        return ok

    def perform(self, item, action):
        self.log.append(("perform", action))
        return action in item.actions

    def focus(self, item):
        self.log.append(("focus", item.identifier))
        return not self.needs_front

    def return_to_app(self):
        self.log.append(("return-to-whatsapp",))
        return not self.needs_front

    def set_value(self, item, value):
        item.value = value
        self.log.append(("set_value", value))
        return True


def send(env, verify=lambda: True):
    return RealSender(env=env, sleep=lambda s: None, wait=0.2).send_to_chat(PHONE, TEXT, names=["Riya Friend"],
                                                                          verify=verify)


def test_background_send_presses_the_send_button_and_restores_focus():
    env = FakeEnv(tree())
    r = send(env)
    assert r == {"status": "sent", "to": PHONE, "verified": True, "how": "button", "launched": False,
                 "front_changed": False}
    assert ("open", "whatsapp://send?phone=910000000002&text=on%20my%20way", True) in env.log  # background
    assert ("press", "Send", True) in env.log and ("activate", BUNDLE) not in env.log
    assert not any(e[0] == "activate" for e in env.log)  # nothing changed in front: nothing to restore


def test_fallbacks_confirm_then_return_to_whatsapp_only():
    env = FakeEnv(tree(button=False, confirm=True))
    assert send(env)["how"] == "confirm"
    env = FakeEnv(tree(button=False))
    assert send(env)["how"] == "return"
    assert ("focus", "ComposerTextView") in env.log and ("return-to-whatsapp",) in env.log


def test_whatsapp_is_never_activated_even_when_the_button_does_not_respond():
    env = FakeEnv(tree(confirm=True), press_ok=False)
    r = send(env)
    assert r["status"] == "sent" and r["how"] == "confirm" and ("activate", BUNDLE) not in env.log
    assert r["front_changed"] is False


def test_not_running_is_launched_hidden_and_hidden_window_is_shown_without_activating():
    env = FakeEnv(tree(), running=False)
    r = send(env)
    assert r["status"] == "sent" and r["launched"] and r.get("unhid")
    assert env.log[0] == ("launch_hidden",) and ("unhide",) in env.log and env.log[-1] == ("hide",)
    assert ("activate", BUNDLE) not in env.log and r["front_changed"] is False
    env = FakeEnv(tree(), hidden=True)  # ⌘H
    r = send(env)
    assert r["status"] == "sent" and not r["launched"] and r["unhid"] and env.is_hidden


def test_front_changes_are_measured_and_the_users_app_is_put_back():
    env = FakeEnv(tree())
    orig = env.open

    def stealing_open(url, background):
        orig(url, background)
        env.front = BUNDLE  # pretend something brought WhatsApp forward
    env.open = stealing_open
    r = send(env)
    assert r["front_changed"] is True and ("activate", "com.apple.Terminal") in env.log


def test_composer_value_is_set_and_the_send_button_that_replaces_the_voice_button_is_pressed():
    w = ("AXWindow",)
    items = [Item(role="AXWindow", title="WhatsApp"), Item(role="AXStaticText", value="Riya Friend", path=w + ("AXGroup",)),
             Item(role="AXTextArea", value="", identifier="ChatBar_ComposerTextView", path=w + ("AXGroup",)),
             Item(role="AXButton", identifier="ChatBar_VoiceMessageButton", path=w + ("AXGroup",), actions=["AXPress"]),
             Item(role="AXButton", identifier="ChatBar_AttachButton", path=w + ("AXGroup",), actions=["AXPress"])]
    env = FakeEnv(items)
    orig_set = env.set_value

    def set_value(item, value):  # typing text swaps the voice button for Send (like WhatsApp)
        orig_set(item, value)
        if value:
            items[3] = Item(role="AXButton", identifier="ChatBar_SendButton", path=w + ("AXGroup",),
                            actions=["AXPress"])
    env.set_value = set_value
    r = send(env)
    assert ("set_value", TEXT) in env.log and r["how"] == "button" and r["status"] == "sent"
    assert find_send(items).identifier == "ChatBar_SendButton"
    items[3] = Item(role="AXButton", identifier="ChatBar_VoiceMessageButton", path=w + ("AXGroup",), actions=["AXPress"])
    assert find_send(items) is None  # the voice button is never mistaken for Send


def test_wrong_chat_aborts_and_clears_the_typed_text():
    items = tree(header="Mom")
    env = FakeEnv(items)
    r = send(env)
    assert r["status"] == "not_sent" and r["reason"] == "wrong_chat" and r["cleared"]
    assert not any(e[0] == "press" for e in env.log) and ("set_value", "") in env.log
    assert find_composer(items, "") is not None and items[3].value == ""  # nothing left to send by accident


def test_without_accessibility_the_chat_opens_for_the_user():
    env = FakeEnv(tree(), trusted=False)
    r = send(env)
    assert r == {"status": "opened", "to": PHONE, "note": "Press Send in WhatsApp."}
    assert env.log == [("open", "whatsapp://send?phone=910000000002&text=on%20my%20way", False)]


def test_honest_results():
    assert send(FakeEnv(tree()), verify=lambda: False)["status"] == "unsure"  # pressed, not seen: "not sure"
    env = FakeEnv(tree(button=False), press_ok=False)
    env.return_to_app = lambda: False
    env.focus = lambda item: False
    assert send(env, verify=lambda: False)["status"] == "not_sent"  # nothing could be pressed: left typed


def test_finders_and_title_check():
    items = tree()
    assert find_send(items).description == "Send"  # not "Attach"
    assert find_composer(items, TEXT).identifier == "ComposerTextView"
    assert "Mom said hi" not in header_texts(items, find_composer(items, TEXT))  # the messages don't count
    assert title_matches(["Riya Friend"], ["Riya Friend"]) and not title_matches(["Mom"], ["Riya Friend", PHONE])
    assert title_matches(["+91 00000 00002"], ["Someone", "+910000000002"])


def test_diagnose_prints_no_text_names_or_numbers():
    lines = "\n".join(diagnose(tree(header="Riya Friend +91 00000 00002")))
    assert "Riya" not in lines and "00000" not in lines and TEXT not in lines
    assert "AXTextArea" in lines and "desc=Send" in lines and "send button found: yes" in lines
