import stat

import pytest

from core import db as dbmod
from core.db import DB, LATEST_VERSION


def test_db_lives_in_data_folder_private_and_migrated(isolated_home):
    d = DB()
    assert d.path.parent.parent == isolated_home.resolve() and d.path.name == "robin.db"
    assert stat.S_IMODE(d.path.stat().st_mode) == 0o600
    assert d.version == LATEST_VERSION
    for t in ["person", "course", "project", "event", "task", "deadline", "document", "message", "grade",
              "attendance", "transaction", "log_entry", "memory_fact", "action_log"]:
        assert t in d.tables()


def test_action_log_columns_and_status_check(db):
    cols = [r[1] for r in db.conn.execute("PRAGMA table_info(action_log)")]
    assert cols == ["id", "time", "tool", "arguments", "result", "status", "needed_confirmation",
                    "user_confirmed", "source", "brain"]
    with pytest.raises(ValueError):
        db.log_action("x", {}, "", "maybe")


def test_migrations_run_once_and_in_order(isolated_home, monkeypatch):
    DB().close()
    ran = []
    monkeypatch.setitem(dbmod.MIGRATIONS, 99, lambda conn: ran.append(99) or conn.execute("ALTER TABLE task ADD COLUMN tag TEXT"))
    d = DB()
    assert ran == [99] and d.version == 99
    assert "tag" in [r[1] for r in d.conn.execute("PRAGMA table_info(task)")]
    d.close()
    DB().close()
    assert ran == [99]  # not again


def test_known_recipients_and_memories(db):
    db.record_message("fake", "out", "Rahul", "hi")
    db.record_message("fake", "in", "Stranger", "hello")
    assert db.known_recipients() == {"rahul"}
    with db.conn:
        db.conn.execute("INSERT INTO memory_fact (text) VALUES ('bio exam on jan 10')")
    assert db.memory_texts() == ["bio exam on jan 10"]


def test_db_refuses_repo_location(monkeypatch):
    from core import paths

    monkeypatch.setenv("ROBIN_HOME", str(paths.REPO_ROOT / "data"))
    with pytest.raises(paths.UnsafePathError):
        DB()


def test_v2_adds_brain_column_without_losing_data(isolated_home):
    """A database from Step 2 (version 1) keeps its rows and gains action_log.brain."""
    import sqlite3

    path = dbmod.db_path()
    conn = sqlite3.connect(path)
    dbmod._v1_initial(conn)
    conn.execute("PRAGMA user_version = 1")
    conn.execute("INSERT INTO action_log (tool, status) VALUES ('get_time', 'ok')")
    conn.execute("INSERT INTO memory_fact (text) VALUES ('bio exam on jan 10')")
    conn.commit()
    conn.close()

    d = DB()
    assert d.version == LATEST_VERSION
    row = d.recent_actions(1)[0]
    assert row["tool"] == "get_time" and row["brain"] is None  # old row kept
    assert d.memory_texts() == ["bio exam on jan 10"]
    d.current_brain = "ollama:qwen3-vl:8b-instruct"
    d.log_action("system_status", {}, "ok", "ok")
    assert d.recent_actions(1)[0]["brain"] == "ollama:qwen3-vl:8b-instruct"
