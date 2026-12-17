"""Check the REAL WhatsApp read path on your Mac: COUNTS AND TIMINGS ONLY, never a name or a message.

Run it yourself in Terminal.app (the app with Full Disk Access), never from Claude Code:

    uv run python modules/whatsapp/manual_check.py
    uv run python modules/whatsapp/manual_check.py --ax    (with WhatsApp open on your "Message yourself" chat)
    uv run python modules/whatsapp/manual_check.py --last-send   (how your last WhatsApp sends were pressed)

--ax prints whether Accessibility is trusted, WhatsApp's window count and the Accessibility roles / subroles /
identifiers / descriptions of the elements near the message box and the header: titles and values are MASKED
(only their length), and no message text, name or number is printed.

It opens WhatsApp's database read-only, checks the layout, then times: the chat list, unread chats, the newest 30
messages of your most recent chat, a text search and your last 300 sent messages. Nothing is changed or sent.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from wa_db import ChatDB, DbUnavailable  # noqa: E402


def timed(label: str, fn):
    t = time.perf_counter()
    try:
        out = fn()
    except DbUnavailable as e:
        print(f"{label:28} ❌ {e.kind}: {e}")
        return None
    print(f"{label:28} {len(out):6} item(s)  {1000 * (time.perf_counter() - t):7.1f} ms")
    return out


def ax_check() -> int:
    from wa_ax import MacEnv, diagnose

    env = MacEnv()
    print(f"Accessibility trusted for this app: {'yes' if env.trusted() else 'no'}")
    print(f"WhatsApp running: {'yes' if env.pid() else 'no'}; windows: {len(env.windows())}")
    if not env.trusted() or not env.pid():
        print("Turn on Accessibility for Terminal (System Settings → Privacy & Security → Accessibility), quit and "
              "reopen Terminal, open WhatsApp on your 'Message yourself' chat, then run this again.")
        return 1
    t = time.perf_counter()
    items = env.items()
    print(f"elements: {len(items)}  ({1000 * (time.perf_counter() - t):.0f} ms)")
    for line in diagnose(items):
        print(line)
    print("Only roles, ids and lengths were printed. Paste this to Claude Code.")
    return 0


def last_send() -> int:
    """From Robin's own action log: for the last WhatsApp sends, the result and HOW Send was pressed (button /
    confirm / return), whether the frontmost app ever changed, and whether WhatsApp had to be launched. No text."""
    import re

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from core.db import DB

    rows = DB().conn.execute("SELECT time, tool, status, result FROM action_log WHERE tool IN "
                             "('message_send', 'message_test_send') ORDER BY id DESC LIMIT 5").fetchall()
    rows = [r for r in rows if "whatsapp" in str(r["result"]).lower() or "'how'" in str(r["result"])]
    if not rows:
        print("No WhatsApp sends in Robin's log yet.")
        return 0

    def field(text: str, name: str) -> str:
        m = re.search(rf"'{name}': '?([\w ]+)'?", text)
        return m.group(1) if m else "-"

    for r in rows:
        res = str(r["result"])
        print(f"{r['time']}  {r['tool']:18} status={field(res, 'status')} how={field(res, 'how')} "
              f"front_changed={field(res, 'front_changed')} launched={field(res, 'launched')}")
    print("how: button = the Send button was pressed; confirm = AXConfirm on the message box; return = Return sent to "
          "WhatsApp only. Paste these lines to Claude Code.")
    return 0


def main() -> int:
    if "--ax" in sys.argv:
        return ax_check()
    if "--last-send" in sys.argv:
        return last_send()
    db = ChatDB()
    t = time.perf_counter()
    try:
        info = db.check()
    except DbUnavailable as e:
        print(f"❌ {e.kind}: {e}")
        if e.kind == "no_access":
            print("Fix: System Settings → Privacy & Security → Full Disk Access → turn on Terminal, quit and reopen "
                  "Terminal, run this again.")
        return 1
    print(f"✅ readable ({info['mode']}), {info['layout']} layout, {info['tables']} tables, {info['chats']} chats, "
          f"{info['messages']} messages  ({1000 * (time.perf_counter() - t):.1f} ms)")
    chats = timed("chat list", lambda: db.chats(limit=50)) or []
    timed("unread chats", lambda: db.chats(unread_only=True))
    if chats:
        timed("newest 30 of latest chat", lambda: db.messages(chats[0]["id"], limit=30))
    timed("search 'the'", lambda: db.search("the", limit=20))
    sent = timed("your last 300 sent", lambda: db.sent(300)) or []
    groups = sum(1 for c in chats if c["group"])
    print(f"groups among the latest 50 chats: {groups}; sent messages with text: {sum(1 for m in sent if m['text'])}")
    print("Only counts and timings were printed. Paste them to Claude Code if anything looks wrong.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
