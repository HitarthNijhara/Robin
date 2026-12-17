from pathlib import Path

from core.config import Settings
from core.paths import DEFAULT_DATA_DIR


def test_defaults_are_safe(monkeypatch):
    for var in ("ROBIN_MODEL", "ROBIN_DRY_RUN", "OLLAMA_HOST", "ROBIN_HOME", "ROBIN_KEEP_ALIVE"):
        monkeypatch.delenv(var, raising=False)
    s = Settings(_env_file=None)
    assert s.model == "qwen3-vl:8b-instruct"
    assert s.dry_run is True
    assert s.ollama_host == "http://localhost:11434"
    assert s.keep_alive == "5m"
    assert DEFAULT_DATA_DIR == Path.home() / "Library/Application Support/Robin"
    assert s.profile_path == DEFAULT_DATA_DIR / "profile.json"


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("ROBIN_MODEL", "gemma-test")
    monkeypatch.setenv("ROBIN_DRY_RUN", "0")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9999")
    s = Settings(_env_file=None)
    assert s.model == "gemma-test"
    assert s.dry_run is False
    assert s.ollama_host == "http://127.0.0.1:9999"


def test_env_example_has_dry_run_on():
    example = (Path(__file__).parent.parent / ".env.example").read_text()
    assert "ROBIN_DRY_RUN=1" in example
    assert "ROBIN_MODEL=qwen3-vl:8b-instruct" in example
