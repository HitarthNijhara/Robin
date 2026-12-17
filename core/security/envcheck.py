""".env may only hold NON-secret settings. Robin refuses to start if it finds anything secret-looking."""

from pathlib import Path

from core.security.redact import SECRET_KEY_NAME, looks_secret

# Settings that are fine in .env.
SAFE_KEYS = {"ROBIN_MODEL", "ROBIN_DRY_RUN", "OLLAMA_HOST", "ROBIN_KEEP_ALIVE", "ROBIN_TIMEOUT", "ROBIN_HOME"}


def secret_keys_in_env(path: Path) -> list[str]:
    """Return the KEY names in .env that look like secrets (never the values)."""
    if not path.exists():
        return []
    bad = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if not value:
            continue
        if key not in SAFE_KEYS and SECRET_KEY_NAME.search(key):
            bad.append(key)
        elif looks_secret(value) or looks_secret(line):
            bad.append(key)
    return bad
