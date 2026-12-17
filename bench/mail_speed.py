"""How fast is reading mail? Prints ONLY counts and timings (never a sender, subject, address or a word of any email).
Read-only: nothing is drafted, sent, moved or marked as read; Mail's index is opened read-only.

    uv run python bench/mail_speed.py              # your real Mail (run in Terminal, the app with Full Disk Access)
    uv run python bench/mail_speed.py lab          # use "lab" as the search word (default "exam")
    uv run python bench/mail_speed.py --fake       # a FAKE 20,000-email index built from fixtures (no real mail)
    uv run python bench/mail_speed.py --app        # also time the old Mail-app path (7 days only: it's slow)
"""

import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

FAKE = "--fake" in sys.argv
if FAKE:  # before anything reads ROBIN_MAIL_DIR: the fake folder, never ~/Library/Mail
    os.environ["ROBIN_MAIL_DIR"] = tempfile.mkdtemp(prefix="robin-fake-mail-")
    os.environ["ROBIN_HOME"] = tempfile.mkdtemp(prefix="robin-fake-home-")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "modules" / "mail"))

from mail_errors import MailError  # noqa: E402
from mail_index import EnvelopeIndex, IndexMailBackend, IndexUnavailable  # noqa: E402
from mail_ops import MailOps, SentReader  # noqa: E402

TARGET = 0.5


def timed(fn, runs: int = 3):
    times, result = [], None
    for _ in range(runs):
        t0 = time.monotonic()
        result = fn()
        times.append(time.monotonic() - t0)
    return statistics.median(times), times[0], result


def main(word: str) -> int:
    if FAKE:
        from mail_fake_index import build

        t0 = time.monotonic()
        build(Path(os.environ["ROBIN_MAIL_DIR"]), extra_inbox=20000, extra_sent=200)
        print(f"FAKE index: 20,000+ inbox emails, 200+ sent (built in {time.monotonic() - t0:.1f}s)")
    app = None
    if not FAKE:
        from mail_backend import AppleMailBackend

        app = AppleMailBackend()
    ix = EnvelopeIndex()
    try:
        info = ix.check()
    except IndexUnavailable as e:
        print(f"Mail's index can't be used ({e.kind}): {e}")
        if e.kind == "no_access":
            print("Fix: System Settings → Privacy & Security → Full Disk Access → + → Applications → Utilities → "
                  "Terminal → on → quit and reopen Terminal. Then run this again IN TERMINAL.")
        return 1
    boxes = ix.boxes()
    print(f"index: {info['version']}, {info['tables']} tables, opened {info['mode']}; {len(boxes)} mailboxes "
          f"({sum(b['kind'] == 'inbox' for b in boxes)} inbox, {sum(b['kind'] == 'sent' for b in boxes)} sent); "
          f"{len(ix.own_addresses())} account(s) with sent mail")
    b = IndexMailBackend(ix, app)
    rows = []

    def add(name, fn, count=len, runs=3, fresh=None):
        try:
            if fresh:
                fresh()
            med, cold, res = timed(fn, runs)
            rows.append((name, count(res), cold, med))
        except MailError as e:
            rows.append((name, f"error: {type(e).__name__}", 0.0, 0.0))

    ops = MailOps(b)
    clear = ops._cache.clear

    def nocache(fn):
        return lambda: (clear(), fn())[1]

    add("list inbox, 30 days (index)", nocache(lambda: ops.headers(previews=False)["messages"]),
        count=lambda r: f"{len(r)}")
    add("list unread, 30 days (index)", nocache(lambda: ops.headers(unread_only=True, previews=False)["messages"]))
    add("list inbox + 15 previews (index + .emlx)", nocache(lambda: ops.headers(limit=15)["messages"]))
    add(f"search '{word}' in subjects/senders (index)", nocache(lambda: ops.search(word)["messages"]))
    add("search by sender 'prof' (index)", nocache(lambda: ops.search("", sender="prof")["messages"]))
    newest = ops.headers(previews=False)["messages"]
    if newest:
        add("open the newest email (one .emlx)", lambda: ops.message(newest[0]["id"], thread=False),
            count=lambda m: f"{len(m.get('body', ''))} chars")
    reader = SentReader(b, [], [])
    add("style: find own Sent folders + list them", lambda: sum(len(i) for _, i in SentReader(b, [], []).plan()),
        count=lambda n: n, runs=1)
    add("style: read the first 25 sent bodies", lambda: next(iter(reader.read()))[0], runs=1)
    if app is not None and "--app" in sys.argv:
        add("OLD: Mail app, inbox headers 7 days", lambda: app.headers("inbox", 7), runs=1)

    print(f"\n{'what':46} {'result':>12} {'cold':>7} {'median':>7}")
    for name, n, cold, med in rows:
        flag = "" if "OLD" in name or "style" in name or med < TARGET else "  (over 0.5 s)"
        print(f"{name:46} {str(n):>12} {cold:6.3f}s {med:6.3f}s{flag}")
    print(f"\nTarget: listing and search under {TARGET} s. Only counts and timings are shown. "
          + ("This was the FAKE index." if FAKE else "Paste this table back to Claude Code."))
    return 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sys.exit(main(args[0] if args else "exam"))
