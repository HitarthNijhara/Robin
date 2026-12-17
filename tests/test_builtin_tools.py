from core.tools.builtin import builtin_tools, get_time, system_status


def test_get_time_has_date_and_time():
    t = get_time({})
    assert set(t) >= {"date", "time", "timezone", "iso"} and ":" in t["time"]


def test_system_status_reads_real_numbers():
    s = system_status({})
    assert 0 <= s["cpu_percent"] <= 100 and s["ram_available_gb"] > 0 and s["disk_free_gb"] >= 0
    assert "battery_percent" in s or s.get("battery") == "no battery found"  # Linux CI has no battery


def test_demo_tool_kinds(db):
    from tests.conftest import make_memory

    kinds = {t.name: t.kind for t in builtin_tools(db, make_memory(db))}
    assert kinds == {"get_time": "read", "system_status": "read", "remember": "local", "recall": "read",
                     "forget": "local", "update_memory": "local", "list_memories": "read",
                     "fake_send_message": "external_write"}
