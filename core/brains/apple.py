"""Apple's on-device model as a Robin brain, via Robin's own Swift helper on 127.0.0.1 (see apple/README.md).

On-device only: the helper uses SystemLanguageModel.default (OS 27: "AFM 3 Core" / "AFM 3 Core Advanced", picked by
the system) and never Private Cloud Compute; it refuses to listen anywhere but localhost. This client only ever talks
to 127.0.0.1 through the network allowlist, and refuses a helper whose /health doesn't say on_device / not pcc, or
whose source uses the Private Cloud Compute model (core/privacy.py).

Small context (8,192 tokens on OS 27, measured): Robin's full prompt with every tool is ~7,900 tokens, so with this
brain the agent offers only the top 5 tools for the message and a compact history (core/agent.py, SMALL_CONTEXT). The
fast lanes run before any brain, as always.
"""

import json
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx

from core import paths, persona
from core.config import Settings
from core.llm import BrainError
from core.net import NetworkBlocked, guarded_client
from core.privacy import PrivacyViolation, check_apple_health, check_apple_model, check_apple_source
from core.profile import Profile
from core.security.redact import redact

HELPER_BINARY = paths.REPO_ROOT / "apple" / "build" / "robin-apple-helper"
HELPER_SOURCE = paths.REPO_ROOT / "apple" / "RobinAppleHelper.swift"
DEFAULT_CONTEXT = 4096  # until the helper says (macOS 26: 4,096; OS 27: 8,192)
_helper_proc: subprocess.Popen | None = None


def render_prompt(messages: list[dict]) -> tuple[str, str]:
    """Ollama-style messages → (instructions, conversation prompt) for the on-device model."""
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    lines = []
    for m in messages:
        role = m["role"]
        if role == "user":
            lines.append(f"User: {m.get('content', '')}")
        elif role == "assistant":
            calls = m.get("tool_calls") or []
            if calls:
                lines.append("Robin called: " + ", ".join(
                    f"{c['function']['name']}({json.dumps(c['function'].get('arguments', {}))})" for c in calls))
            if m.get("content"):
                lines.append(f"Robin: {m['content']}")
        elif role == "tool":
            lines.append(f"Tool result ({m.get('tool_name', 'tool')}): {m.get('content', '')}")
    lines.append("Robin's next turn (answer the last User message; if a tool result is shown, answer from it):")
    return system, "\n".join(lines)


class AppleBrain:
    name = "apple"

    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        check_apple_model(settings.apple_model)
        self.settings = settings
        self.url = f"http://127.0.0.1:{settings.apple_port}"
        self.label = "apple:on-device"
        self.client = client or guarded_client(timeout=settings.timeout)
        self.info: dict = {}  # the helper's last /health answer (variant, context size …)

    @property
    def context_tokens(self) -> int:
        """The on-device model's real context window, as the helper reports it."""
        return int(self.info.get("context_size") or DEFAULT_CONTEXT)

    def verify(self) -> dict:
        """The helper's /health, checked: on-device model only (never Private Cloud Compute). Raises PrivacyViolation."""
        if HELPER_SOURCE.exists():
            check_apple_source(HELPER_SOURCE.read_text(encoding="utf-8"))
        h = self._health() or {}
        check_apple_health(h)
        if h:
            self.info = h
        return h

    # ---------------------------------------------------------------- helper process
    def ensure_helper(self) -> bool:
        """Start the helper on 127.0.0.1 if it isn't running. Returns True when it answers."""
        global _helper_proc
        if self._health() is not None:
            return True
        if not HELPER_BINARY.exists():
            return False
        if _helper_proc is None or _helper_proc.poll() is not None:
            log = open(paths.logs_dir() / "apple-helper.log", "a", encoding="utf-8")
            _helper_proc = subprocess.Popen(
                [str(HELPER_BINARY), "--host", "127.0.0.1", "--port", str(self.settings.apple_port)],
                stdout=log, stderr=log,
            )
        for _ in range(30):
            if self._health() is not None:
                return True
            time.sleep(0.2)
        return False

    def _health(self) -> dict | None:
        try:
            return self.client.get(f"{self.url}/health", timeout=2).json()
        except (httpx.HTTPError, NetworkBlocked, ValueError):
            return None

    def count_tokens(self, text: str) -> int:
        return int(self.client.post(f"{self.url}/count", json={"text": text}).json().get("tokens", -1))

    # ---------------------------------------------------------------- brain interface
    def chat_step(
        self, messages: list[dict], tools: list[dict] | None, profile: Profile, max_tokens: int | None = None
    ) -> Iterator[tuple]:
        messages = [{**m, "content": redact(m.get("content") or "")} for m in messages]
        system, prompt = render_prompt(messages)
        if not self.ensure_helper():
            raise BrainError("offline", persona.apple_unavailable(profile))
        if not self.info:
            try:
                self.verify()
            except PrivacyViolation as e:
                raise BrainError("other", str(e)) from None
        try:
            with self.client.stream("POST", f"{self.url}/chat",
                                    json={"system": system, "prompt": prompt, "tools": tools or []}) as r:
                for line in r.iter_lines():
                    if not line.strip():
                        continue
                    ev = json.loads(line)
                    if ev["type"] == "text" and ev.get("content"):
                        yield ("text", ev["content"])
                    elif ev["type"] == "tool_calls":
                        yield ("tool_calls", [(c["name"], dict(c.get("arguments") or {})) for c in ev["calls"]])
                    elif ev["type"] == "error":
                        raise BrainError("other", persona.ollama_other_error(profile, redact(ev.get("message", ""))))
        except (httpx.HTTPError, NetworkBlocked) as e:
            raise BrainError("other", persona.ollama_other_error(profile, redact(str(e)))) from None

    def stream_reply(self, system_prompt: str, history: list[dict], profile: Profile) -> Iterator[str]:
        for kind, value in self.chat_step([{"role": "system", "content": system_prompt}, *history], None, profile):
            if kind == "text":
                yield value

    def warm_up(self, system_prompt: str, tools: list[dict] | None = None) -> float | None:
        t0 = time.monotonic()
        return (time.monotonic() - t0) if self.ensure_helper() else None

    def warm_up_in_background(self, system_prompt: str, tools: list[dict] | None = None) -> threading.Thread:
        t = threading.Thread(target=self.warm_up, args=(system_prompt, tools), daemon=True, name="robin-warmup")
        t.start()
        return t

    def installed_models(self) -> list[str] | None:
        h = self._health()
        if not h or not h.get("available"):
            return None
        check_apple_health(h)
        return [f"apple {h.get('variant') or 'on-device'}"]


def stop_helper() -> None:
    if _helper_proc is not None and _helper_proc.poll() is None:
        _helper_proc.terminate()
