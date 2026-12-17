"""Manual check against the REAL Mail app (not part of pytest). Read-only, prints counts / yes-no only (never a sender,
subject or any email text).

    uv run python modules/mail/manual_check.py            # status, inbox, unread, search, open one, sent
    uv run python modules/mail/manual_check.py --draft    # also saves ONE draft addressed to your own address
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from mail_backend import real_backend  # noqa: E402
from mail_errors import MailError  # noqa: E402
from mail_ops import MailOps  # noqa: E402


def mark(ok: bool, what: str) -> None:
    print(f"{'✅' if ok else '❌'} {what}")


def main() -> int:
    from core import paths
    from core.profile import load_profile

    profile = load_profile(paths.profile_path())
    mine = profile.mail_addresses if profile else []
    ops = MailOps(real_backend(), dry_run=True, self_addresses=mine)
    src = getattr(ops.b, "source", "mail app")
    mark(src == "index", "reading via Mail's local index (fast)" if src == "index" else
         f"reading via the Mail app (slow): index not usable ({getattr(ops.b, 'index_problem', '?')}). Full Disk "
         "Access for Terminal fixes 'no_access': uv run robin setup mail")
    try:
        st = ops.status()
    except MailError as e:
        mark(False, f"Mail: {e}")
        return 1
    mark(bool(st.get("accounts")), f"Mail accounts: {len(st.get('accounts') or [])}")
    mark(st.get("recent", 0) > 0, f"inbox, last 7 days: {st.get('recent', 0)} emails (syncing)")
    mark(True, f"Spotlight mail search: {'yes' if st.get('spotlight') else 'no (slower body search)'}")
    h = ops.headers(days=30, previews=True)
    mark(True, f"inbox, last 30 days: {h['total']} emails; previews for {sum(1 for m in h['messages'] if 'preview' in m)}")
    u = ops.headers(days=30, unread_only=True, previews=False)
    mark(True, f"unread, last 30 days: {u['total']}")
    s = ops.search("exam")
    mark(True, f"search 'exam' ({s['method']}): {s['count']} found")
    if h["messages"]:
        m = ops.message(h["messages"][0]["id"])
        mark(bool(m.get("body") is not None), f"open newest email: {len(m.get('body', ''))} characters, "
                                               f"{len(m.get('thread') or [])} earlier in its thread (text not shown)")
    sent = ops.sent(days=365, limit=200)
    mark(True, f"sent mail, last year: {sent['count']} (the style profile can learn from up to 200)")
    if "--draft" in sys.argv:
        if not mine:
            mark(False, "no own address saved: run  uv run robin setup mail  first")
            return 1
        r = ops.save_draft({"to": [mine[0]], "subject": "Robin manual check", "body": "Test draft. Safe to delete.",
                            "sender": mine[0]})
        mark(r.get("status") == "saved", "a draft to YOUR address is in Mail → Drafts (delete it there when done)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
