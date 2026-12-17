"""Awareness sync speed on FAKE WhatsApp data (Step 6.5): first sync (14 days) and the incremental one after it.

    uv run python bench/sync_speed.py            nomic-embed-text embeddings (keyword fallback if not pulled)
    uv run python bench/sync_speed.py --keyword  no embedding model (rules + keyword vectors only)
    uv run python bench/sync_speed.py --big      + a generated fake: 40 chats × 150 messages over 14 days

Counts and times only. Temporary data folder; never the real WhatsApp database or Robin's real data.
"""

import json
import os
import random
import sys
import tempfile
import time
from pathlib import Path

os.environ["ROBIN_HOME"] = tempfile.mkdtemp(prefix="robin-sync-")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "modules" / "whatsapp"))

import wa_fake  # noqa: E402
from wa_db import ChatDB  # noqa: E402
from wa_ops import WaOps  # noqa: E402
from wa_send import FakeSender  # noqa: E402

from core.awareness import Awareness  # noqa: E402
from core.config import Settings  # noqa: E402
from core.db import DB  # noqa: E402
from core.tools.base import Tool, params  # noqa: E402
from core.tools.registry import ToolRegistry  # noqa: E402
from memory.embed import KeywordEmbedder, make_embedder  # noqa: E402

LINES = ["assignment {n} due friday 5 pm", "kal movie chalein? 7 baje", "Sam can you send the notes?",
         "i'll send it tomorrow", "ok", "haha", "anyone has the lab manual?", "meeting moved to monday 10 am",
         "good night", "quiz on thursday", "lunch at 1?", "check this https://example.com/x", "done", "👍"]


def big_fixture(path: Path, chats: int = 40, per_chat: int = 150) -> Path:
    """A generated FAKE fixture (+91 00000 0xxxx numbers only)."""
    rnd = random.Random(7)
    contacts = [{"name": f"Person {i}", "phone": f"+91 00000 {10000 + i:05d}"} for i in range(30)]
    out = {"me": {"name": "Sam Test", "phone": "+91 00000 00001"}, "contacts": contacts, "chats": []}
    for c in range(chats):
        group = c % 3 == 0
        members = rnd.sample(contacts, 5) if group else [contacts[c % 30]]
        msgs = []
        for k in range(per_chat):
            who = rnd.choice(members)
            mine = rnd.random() < 0.2
            m = {"mins_ago": rnd.randint(1, 14 * 24 * 60), "text": rnd.choice(LINES).format(n=k)}
            if mine:
                m["from_me"] = True
            elif group:
                m["from"] = who["phone"]
            msgs.append(m)
        chat = {"key": f"c{c}", "name": f"Fake chat {c}", "unread": 0, "messages": msgs}
        if group:
            chat.update(group=True, members=[m["phone"] for m in members])
        else:
            chat["phone"] = members[0]["phone"]
        out["chats"].append(chat)
    path.write_text(json.dumps(out))
    return path


def run(fixture: Path, label: str, keyword: bool) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="robin-sync-wa-"))
    ops = WaOps(ChatDB(wa_fake.build(tmp / "wa.sqlite", now=time.time(), fixture=fixture)), FakeSender(tmp / "s.json"))
    funcs = {"wa_chats": lambda a: ops.chats(**a), "wa_messages": lambda a: ops.messages(**a)}
    reg = ToolRegistry([Tool(n, n, params(), "read", f, hidden=True) for n, f in funcs.items()])
    db = DB(tmp / "robin.db")
    emb = KeywordEmbedder() if keyword else make_embedder(Settings())[0]
    aw = Awareness(db, reg, emb, me=("Sam", "Sammy"))
    first = aw.sync()
    again = aw.sync()
    print(f"{label:28} first sync {first.seconds:6.2f} s · {first.read.get('whatsapp', 0):5} messages → "
          f"{first.added.get('whatsapp', 0):4} items ({first.skipped_chats} chats skipped) · incremental "
          f"{again.seconds * 1000:6.1f} ms, {again.read.get('whatsapp', 0)} new · embedder: {emb.name}")
    db.close()


def main() -> None:
    keyword = "--keyword" in sys.argv
    run(ROOT / "fixtures" / "whatsapp" / "chats.json", "fixtures/whatsapp/chats.json", keyword)
    if "--big" in sys.argv:
        big = big_fixture(Path(tempfile.mkdtemp()) / "big.json")
        run(big, "generated 40 × 150 messages", keyword)


if __name__ == "__main__":
    main()
