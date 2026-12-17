"""Find and hide secret-looking text, so secrets never reach prompts, logs, errors or tracebacks."""

import re

# Known token shapes (kept simple; gitleaks does the heavy lifting on the repo itself).
SECRET_PATTERNS: dict[str, re.Pattern] = {
    "github_token": re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    "slack_token": re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b"),
    "openai_like_key": re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b"),
    "aws_access_key": re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),
    "google_api_key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "telegram_bot_token": re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "bearer": re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{20,}=*"),
    "moodle_token": re.compile(r"(?i)\bwstoken=[0-9a-f]{32}\b"),
    # KEY = "value" in code/config (quoted value, so normal code like `token = get_secret()` is fine)
    "assignment_quoted": re.compile(
        r"(?i)\b[\w-]*(token|secret|passw(or)?d|api[_-]?key|client[_-]?secret|private[_-]?key)[\w-]*"
        r"\s*[:=]\s*['\"][^'\"\s]{8,}['\"]"
    ),
    # .env style: MOODLE_TOKEN=abc123...
    "assignment_env": re.compile(
        r"(?m)^\s*(export\s+)?[A-Z0-9_]*(TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|CLIENT_SECRET|PRIVATE_KEY|COOKIE)"
        r"[A-Z0-9_]*\s*=\s*[^\s#]{8,}"
    ),
    # prose / yaml: "password: hunter2..."
    "password_colon": re.compile(r"(?i)\bpass(word|wd)\s*:\s*[^\s(]{8,}"),
}

# .env keys that must never hold a value (secrets belong in the Keychain).
SECRET_KEY_NAME = re.compile(
    r"(?i)(token|secret|passw(or)?d|api[_-]?key|client[_-]?secret|cookie|private[_-]?key|credential|session)"
)

REDACTED = "[REDACTED]"

# Exact secret values Robin has loaded this run (filled by core.secrets.get), redacted everywhere.
_known_values: set[str] = set()


def remember_secret_value(value: str) -> None:
    if value and len(value) >= 6:
        _known_values.add(value)


def find_secrets(text: str) -> list[str]:
    """Names of the secret patterns found in `text` (never the values)."""
    found = [name for name, pat in SECRET_PATTERNS.items() if pat.search(text)]
    if any(v in text for v in _known_values):
        found.append("known_secret")
    return found


def looks_secret(text: str) -> bool:
    return bool(find_secrets(text))


def redact(text: str) -> str:
    if not text:
        return text
    for v in sorted(_known_values, key=len, reverse=True):
        text = text.replace(v, REDACTED)
    for pat in SECRET_PATTERNS.values():
        text = pat.sub(REDACTED, text)
    return text
