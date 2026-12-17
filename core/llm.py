"""Robin's brain: a small wrapper around the local Ollama model.

Message + history in, reply streamed out piece by piece.
On problems (Ollama down, model missing, timeout) it raises BrainError with a friendly,
in-character message that includes the exact fix. It never crashes the app.
"""

import threading
import time
from collections.abc import Iterator

import httpx
import ollama

from core import persona
from core.config import Settings
from core.net import NetworkBlocked, request_guard
from core.profile import Profile
from core.security.redact import redact

# Keep the last ~20 turns (user + assistant = 2 messages each) so the prompt stays small and fast.
MAX_HISTORY_MESSAGES = 40
# Hard cap on one reply (~2000 words). Long "explain in detail" answers fit; runaway loops don't.
MAX_REPLY_TOKENS = 3000
# Context window. Step 5: 48 tools + the system prompt are ~6,800 tokens, so 8,192 overflowed after a few turns and
# Ollama then cut the START of the prompt (cache lost, every message re-read: 6-11 s). 16,384 leaves room for history;
# measured cost: about +1 GB of RAM (`ollama ps`). core/agent.py fit_context keeps every prompt inside it.
CONTEXT_TOKENS = 16384
RETRY_WAIT = 3.0  # seconds to wait after Ollama drops the connection, before checking it and retrying once
DISCONNECTS = (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError, ConnectionResetError, BrokenPipeError)
OPTIONS = {"num_ctx": CONTEXT_TOKENS, "num_predict": MAX_REPLY_TOKENS}


class BrainError(Exception):
    """A problem talking to Ollama. str(err) is the friendly message to show the user."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind  # "offline" | "missing_model" | "timeout" | "other"


class Brain:
    """The Ollama brain (local models on 127.0.0.1)."""

    name = "ollama"

    def __init__(self, settings: Settings, client: ollama.Client | None = None, connected_hosts=()):
        self.settings = settings
        self.label = f"ollama:{settings.model}"
        self.last_stats: dict = {}
        # Network allowlist: Ollama must be on localhost unless the user connected another host.
        self.client = client or ollama.Client(
            host=settings.ollama_host,
            timeout=settings.timeout,
            event_hooks={"request": [request_guard(connected_hosts)]},
        )

    def stream_reply(self, system_prompt: str, history: list[dict], profile: Profile) -> Iterator[str]:
        """Yield the reply text piece by piece (no tools). `history` ends with the user's newest message."""
        messages = [{"role": "system", "content": system_prompt}, *history[-MAX_HISTORY_MESSAGES:]]
        for kind, value in self.chat_step(messages, None, profile):
            if kind == "text":
                yield value

    def unload(self) -> None:
        """Free this model's memory now (Ollama keep_alive 0): one LLM in RAM at a time on a 16 GB Mac."""
        try:
            self.client.generate(model=self.settings.model, prompt="", keep_alive=0)
        except Exception:
            pass

    def server_up(self) -> bool:
        """Is Ollama answering on 127.0.0.1 right now?"""
        try:
            self.client.list()
            return True
        except Exception:
            return False

    def chat_step(
        self, messages: list[dict], tools: list[dict] | None, profile: Profile, max_tokens: int | None = None
    ) -> Iterator[tuple]:
        """One model call with native tool calling, streamed.

        Yields ("text", chunk) as the answer streams, then ("tool_calls", [(name, args), ...]) if the model
        wants tools. Problems become BrainError with a friendly message. `max_tokens` caps the reply length
        (short for "briefly" questions). Afterwards `self.last_stats` holds Ollama's timing numbers
        (prompt tokens actually processed: low = the prompt cache was reused).
        """
        # Secrets never go into a prompt, even if the user pastes one by accident.
        messages = [{**m, "content": redact(m.get("content") or "")} for m in messages]
        calls: list[tuple[str, dict]] = []
        for attempt in (1, 2):
            started, calls = False, []
            try:
                stream = self.client.chat(
                    model=self.settings.model,
                    messages=messages,
                    tools=tools or None,
                    stream=True,
                    think=False,  # no "thinking" pass: much faster (thinking-only models ignore this)
                    keep_alive=self.settings.keep_alive,
                    options={**OPTIONS, "num_predict": max_tokens or MAX_REPLY_TOKENS},  # capped length
                )
                for part in stream:
                    if getattr(part, "done", False):
                        self.last_stats = {k: getattr(part, k, None) for k in (
                            "prompt_eval_count", "prompt_eval_duration", "eval_count", "eval_duration",
                            "load_duration")}
                    msg = part.message
                    text = msg.content or ""
                    if text:
                        started = True
                        yield ("text", text)
                    for tc in getattr(msg, "tool_calls", None) or []:
                        calls.append((tc.function.name, dict(tc.function.arguments or {})))
                break
            except DISCONNECTS:
                # "Server disconnected without sending a response": Ollama crashed or restarted mid-reply. Wait,
                # check the server, retry ONCE (only if nothing was shown yet); still down → say so once, stop.
                if attempt == 2 or started:
                    raise BrainError("offline", persona.ollama_disconnected(profile)) from None
                time.sleep(RETRY_WAIT)
                if not self.server_up():
                    raise BrainError("offline", persona.ollama_disconnected(profile)) from None
            except (ConnectionError, httpx.ConnectError):
                raise BrainError("offline", persona.ollama_offline(profile, self.settings.ollama_host)) from None
            except httpx.TimeoutException:
                raise BrainError("timeout", persona.ollama_timeout(profile)) from None
            except ollama.ResponseError as e:
                if e.status_code == 404 or "not found" in str(e.error).lower():
                    raise BrainError("missing_model", persona.model_missing(profile, self.settings.model)) from None
                raise BrainError("other", persona.ollama_other_error(profile, redact(str(e.error)))) from None
            except NetworkBlocked as e:
                raise BrainError("blocked", persona.ollama_other_error(profile, str(e))) from None
            except httpx.HTTPError as e:
                raise BrainError("other", persona.ollama_other_error(profile, redact(str(e)))) from None
        if calls:
            yield ("tool_calls", calls)

    def warm_up(self, system_prompt: str, tools: list[dict] | None = None) -> float | None:
        """Load the model and pre-read the system prompt (Ollama caches it). Returns seconds, or None on failure."""
        t0 = time.monotonic()
        try:
            self.client.chat(
                model=self.settings.model,
                messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": "hi"}],
                tools=tools or None,  # same tools as real calls, so the cached prompt matches
                stream=False,
                think=False,
                keep_alive=self.settings.keep_alive,
                options={**OPTIONS, "num_predict": 1},
            )
        except Exception:  # warm-up is best effort; a real error shows up on the first message
            return None
        return time.monotonic() - t0

    def prefill(self, messages: list[dict], tools: list[dict] | None = None) -> None:
        """Re-read a prompt into Ollama's cache without answering (1 token). Used after a draft: the drafting call has
        its own prompt, which pushes the conversation out of the cache; re-reading it while the user reads the draft
        keeps the next reply fast. Best effort."""
        try:
            self.client.chat(
                model=self.settings.model,
                messages=[{**m, "content": redact(m.get("content") or "")} for m in messages],
                tools=tools or None, stream=False, think=False, keep_alive=self.settings.keep_alive,
                options={**OPTIONS, "num_predict": 1},
            )
        except Exception:
            pass

    def warm_up_in_background(self, system_prompt: str, tools: list[dict] | None = None) -> threading.Thread:
        t = threading.Thread(target=self.warm_up, args=(system_prompt, tools), daemon=True, name="robin-warmup")
        t.start()
        return t

    def installed_models(self) -> list[str] | None:
        """Names of models Ollama has downloaded, or None if Ollama isn't reachable."""
        try:
            return [m.model for m in self.client.list().models if m.model]
        except (ConnectionError, httpx.HTTPError, ollama.ResponseError, NetworkBlocked):
            return None
