"""Local embeddings for memory search. Nothing leaves the Mac.

Default: `nomic-embed-text` through the local Ollama (274 MB, ~10 ms per question, ~0.3 GB RAM; it can stay
loaded next to the main model). Chosen in Step 3 against Apple's built-in NaturalLanguage sentence embedding:
90% vs 50% right on the first try with 20 fake memories (bench/embeddings.py).

If the model isn't downloaded, Robin falls back to a simple keyword "embedding" (no model) and says how to fix it.
"""

import hashlib
import math
import re
from typing import Literal, Protocol

import httpx
import ollama

from core.net import NetworkBlocked, request_guard
from core.privacy import is_cloud_model

Kind = Literal["query", "doc"]


class Embedder(Protocol):
    name: str  # stored with the vectors; a different name means "re-embed everything"
    min_similarity: float  # below this a memory isn't relevant to a question
    duplicate_similarity: float  # at or above this two memories say the same thing

    def embed(self, texts: list[str], kind: Kind) -> list[list[float]]: ...


class EmbedError(Exception):
    pass


class OllamaEmbedder:
    # Calibrated on 20 fake memories (Step 3): relevant questions scored 0.54–0.98, unrelated ones 0.46–0.51.
    min_similarity = 0.53
    # Same fact reworded scored 0.94–1.0; different facts about one topic can reach 0.91 (morning vs evening),
    # so duplicates also need the same subject words (store._same_subject).
    duplicate_similarity = 0.9

    def __init__(self, model: str, host: str, connected_hosts=(), timeout: float = 30.0):
        if is_cloud_model(model):
            raise EmbedError(f"{model} is an Ollama cloud model; memory embeddings must stay on this Mac")
        self.model = model
        self.name = f"ollama:{model}"
        self.client = ollama.Client(host=host, timeout=timeout,
                                    event_hooks={"request": [request_guard(connected_hosts)]})

    def embed(self, texts: list[str], kind: Kind) -> list[list[float]]:
        # nomic-embed-text was trained with these task prefixes; they improve search noticeably.
        prefix = ("search_query: " if kind == "query" else "search_document: ") if "nomic" in self.model else ""
        try:
            r = self.client.embed(model=self.model, input=[prefix + t for t in texts], keep_alive="5m")
        except (ConnectionError, httpx.HTTPError, ollama.ResponseError, NetworkBlocked) as e:
            raise EmbedError(str(e)) from None
        return [list(v) for v in r.embeddings]

    def installed(self) -> bool:
        try:
            names = {m.model for m in self.client.list().models}
        except (ConnectionError, httpx.HTTPError, ollama.ResponseError, NetworkBlocked):
            return False
        return self.model in names or f"{self.model}:latest" in names


class KeywordEmbedder:
    """No-model fallback: hashed words + character trigrams. Finds shared words, not meaning."""

    name = "keyword-v1"
    min_similarity = 0.22
    duplicate_similarity = 0.8
    DIM = 512
    _STOP = {"the", "a", "an", "is", "are", "my", "on", "at", "of", "to", "in", "and", "i", "me", "it", "its", "it's",
             "what", "when", "whats", "what's", "do", "does", "be", "for", "that", "this", "with", "you", "your"}

    def embed(self, texts: list[str], kind: Kind) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vec = [0.0] * self.DIM
        words = [w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in self._STOP]
        feats = [f"w:{w}" for w in words]
        for w in words:
            p = f" {w} "
            feats += [f"c:{p[i:i + 3]}" for i in range(len(p) - 2)]
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=4).digest(), "big")
            vec[h % self.DIM] += 2.0 if f.startswith("w:") else 0.5
        n = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / n for v in vec]


def make_embedder(settings, connected_hosts=()) -> tuple[Embedder, str]:
    """(embedder, note). The note is "" when all is well, else a plain hint for the user."""
    try:
        e = OllamaEmbedder(settings.embed_model, settings.ollama_host, connected_hosts)
    except EmbedError as err:
        return KeywordEmbedder(), f"Memory search is in simple keyword mode: {err}."
    if e.installed():
        return e, ""
    return KeywordEmbedder(), (f"Memory search is in simple keyword mode. For better recall run:  "
                               f"ollama pull {settings.embed_model}")
