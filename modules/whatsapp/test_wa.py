"""modules/whatsapp tests: the FAKE database only (wa_fake.py from fixtures/whatsapp) and the FAKE sender.
The real WhatsApp data is never read; nothing is ever opened or sent.

The MCP-level test starts the real server process with ROBIN_WA_DB / ROBIN_WA_FAKE pointing at fakes.
"""

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import wa_fake  # noqa: E402
from wa_db import ChatDB  # noqa: E402
from wa_errors import WaError  # noqa: E402
from wa_ops import WaOps  # noqa: E402
from wa_send import FakeSender, chat_link, picker_link  # noqa: E402

from core.security.manifest import load_manifest  # noqa: E402

OWN = "+91 00000 00001"


@pytest.fixture
def ops(tmp_path):
    return WaOps(ChatDB(wa_fake.build(tmp_path / "x.sqlite")), FakeSender(tmp_path / "sent.json"), dry_run=True,
                 self_phones=[OWN])


def test_manifest_every_tool_hidden_and_send_is_external_write():
    m = load_manifest(HERE / "manifest.toml")
    assert m.enabled and m.hosts == [] and m.secrets == []
    assert all(t.hidden for t in m.tools)  # the model only sees the shared message tools
    assert m.tool("wa_send").kind == "external_write"
    assert all(m.tool(n).outside_content for n in ("wa_chats", "wa_messages", "wa_search", "wa_sent"))


def test_server_process_reads_the_fake_and_refuses_sends_in_dry_run(tmp_path_factory):
    from core.tools.mcp_modules import close_all_sessions, load_module

    close_all_sessions()  # a fresh server process that sees THIS test's fake database
    folder = tmp_path_factory.mktemp("wa")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("ROBIN_HOME", str(tmp_path_factory.mktemp("RobinHomeWa")))
        mp.setenv("ROBIN_WA_DB", str(wa_fake.build(folder / "fake.sqlite")))
        mp.setenv("ROBIN_WA_FAKE", str(folder / "sent.json"))
        tools = {t.name: t for t in load_module(HERE, force=True)}
        assert set(tools) == {t.name for t in load_manifest(HERE / "manifest.toml").tools}
        assert tools["wa_status"].func({})["access"] == "granted"
        assert tools["wa_chats"].func({"unread_only": True})["count"] == 8  # all unread (Robin hides muted/big)
        assert tools["wa_find"].func({"chat": "zibble zibble group"})["matches"][0]["name"] == "zibble zibble 🌸"
        with pytest.raises(Exception, match="dry run"):
            tools["wa_send"].func({"text": "hi", "phone": "+91 00000 00002"})
    close_all_sessions()  # later tests get their own server with their own settings
    assert not (folder / "sent.json").exists()  # nothing was sent


def test_send_rules(ops, tmp_path):
    with pytest.raises(WaError, match="dry run"):
        ops.send("hi", phone="+91 00000 00002")
    with pytest.raises(WaError, match="dry run"):
        ops.send("hi", group="CS101 Class Group")
    with pytest.raises(WaError, match="only go to your own number"):
        ops.send("hi", phone="+91 00000 00002", test_to_self=True)
    assert ops.send("test", phone=OWN, test_to_self=True)["status"] == "sent"
    live = WaOps(ops.db, FakeSender(tmp_path / "live.json"), dry_run=False, self_phones=[OWN])
    assert live.send("hi", group="CS101 Class Group")["status"] == "picker_opened"  # the user picks and sends
    state = json.loads((tmp_path / "live.json").read_text())
    assert state["sent"] == [] and state["pickers"][0]["link"].startswith("whatsapp://send?text=")
    with pytest.raises(WaError, match="no text"):
        live.send("  ", phone="+91 00000 00002")


def test_links_are_the_official_url_scheme():
    assert chat_link("+91 00000 00002", "on my way") == "whatsapp://send?phone=910000000002&text=on%20my%20way"
    assert picker_link("a&b") == "whatsapp://send?text=a%26b"


def test_find_chat_by_name_number_and_id(ops):
    assert ops.find_chat("class")["name"] == "CS101 Class Group"
    assert ops.find_chat("+91 00000 00003")["name"] == "Alex Example"
    first = ops.chats()["chats"][0]
    assert ops.find_chat(str(first["id"]))["id"] == first["id"]
    with pytest.raises(WaError):
        ops.find_chat("nobody like this")
