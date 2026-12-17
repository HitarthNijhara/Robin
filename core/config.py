"""Robin's NON-secret settings. Values come from environment variables or the repo's .env file.

Safe defaults: dry run ON, local Ollama. Secrets: core/secrets.py. Paths: core/paths.py.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from core import paths

REPO_ROOT = paths.REPO_ROOT
ENV_FILE = REPO_ROOT / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ROBIN_",
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Which brain runs Robin: "ollama" (local models) or "apple" (Apple's on-device model). Never a cloud AI.
    brain: Literal["ollama", "apple"] = "ollama"
    # Which local Ollama model is Robin's brain (when brain = ollama).
    model: str = "qwen3-vl:8b-instruct"
    # Hinglish pass 1 (translate + emotion) in the BACKGROUND chat-notes pass only, when idle; live chat keeps `model`.
    # Never loaded next to the brain: the brain is unloaded first (keep_alive 0). Missing → the brain does it.
    translate_model: str = "gemma4:e4b"
    # Small local embedding model for memory search (Step 3 benchmark: 90% top-1 vs 50% for Apple's built-in one).
    embed_model: str = "nomic-embed-text"
    # Port of Robin's own Apple helper (apple/), always on 127.0.0.1.
    apple_port: int = 11535
    # Which Apple model: only "on-device" (OS 27: AFM Core / Core Advanced, picked by the system). Private Cloud
    # Compute is refused (core/privacy.py), like Ollama :cloud models.
    apple_model: str = "on-device"
    # Hybrid (OFF by default): Apple's on-device model for short jobs (awareness judging, chat summaries, drafts),
    # the Ollama model for tool routing. Falls back to the Ollama model if the Apple helper isn't available.
    hybrid: bool = False
    # While testing, nothing is ever really sent. Keep this True until the user says otherwise.
    dry_run: bool = True
    # Where Ollama listens. Read from OLLAMA_HOST (no ROBIN_ prefix).
    ollama_host: str = Field(
        default="http://localhost:11434",
        validation_alias=AliasChoices("OLLAMA_HOST", "ROBIN_OLLAMA_HOST"),
    )
    # The model stays loaded during a session and unloads 5 minutes after the last message (16 GB of RAM).
    keep_alive: str = "5m"
    # Seconds to wait for Ollama before giving up (the first load of the model can be slow).
    timeout: float = 180.0
    # NOTE: no secrets here, ever. Secrets live in the Keychain (core/secrets.py).
    # NOTE: no paths here. All paths come from core/paths.py.

    @property
    def profile_path(self) -> Path:
        return paths.profile_path()


@lru_cache
def get_settings() -> Settings:
    return Settings()
