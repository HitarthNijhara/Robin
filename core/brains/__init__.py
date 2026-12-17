"""Robin's brains: one common interface, two LOCAL implementations. No cloud AI, ever.

    ollama  local models through Ollama on 127.0.0.1 (default)
    apple   Apple's on-device Foundation Model through Robin's own helper on 127.0.0.1 (apple/)

Every brain offers: name, label, chat_step(messages, tools, profile), stream_reply(...), warm_up(...),
warm_up_in_background(...), installed_models().

Hybrid (ROBIN_HYBRID=1, off by default): `short_job_brain` gives Apple's on-device model for short jobs (awareness
judging, chat summaries, drafts) while the Ollama model keeps tool routing; it falls back to the main brain whenever
the Apple helper fails. Both stay on the Mac.
"""

from core.config import Settings
from core.privacy import check_brain_settings


def make_brain(settings: Settings, connected_hosts=()):
    check_brain_settings(settings.brain, settings.model, settings.ollama_host, settings.apple_model, settings.hybrid)
    if settings.brain == "apple":
        from core.brains.apple import AppleBrain

        return AppleBrain(settings)
    from core.llm import Brain

    return Brain(settings, connected_hosts=connected_hosts)


class FallbackBrain:
    """Short jobs on `first` (Apple on-device); if it fails before writing anything, the same job on `second`."""

    def __init__(self, first, second):
        self.first, self.second = first, second
        self.name = "hybrid"
        self.label = f"{first.label}+{second.label}"

    def chat_step(self, messages, tools, profile, max_tokens=None):
        from core.llm import BrainError

        started = False
        try:
            for part in self.first.chat_step(messages, tools, profile, max_tokens):
                started = True
                yield part
            return
        except BrainError:
            if started:
                raise
        yield from self.second.chat_step(messages, tools, profile, max_tokens)

    def __getattr__(self, name):  # everything else (warm_up, installed_models …) is the main brain's
        return getattr(self.second, name)


def short_job_brain(settings: Settings, main):
    """The brain for short jobs: Apple's on-device model in hybrid mode (with the main brain as fallback), else the
    main brain itself."""
    if not settings.hybrid or settings.brain == "apple":
        return main
    check_brain_settings("apple", settings.model, settings.ollama_host, settings.apple_model)
    from core.brains.apple import AppleBrain

    return FallbackBrain(AppleBrain(settings), main)


class TranslateBrain:
    """gemma4:e4b (ROBIN_TRANSLATE_MODEL) for the Hinglish translate-with-emotion pass in the background notes pass.
    `begin()` unloads the main brain first and `end()` unloads this one, so the two are never loaded together."""

    name = "ollama"

    def __init__(self, settings: Settings, main):
        from core.llm import Brain

        self.main = main
        self.brain = Brain(settings.model_copy(update={"model": settings.translate_model, "keep_alive": "2m"}))
        self.label = f"ollama:{settings.translate_model}"

    def available(self) -> bool:
        return bool(self.brain.installed())

    def begin(self) -> None:
        getattr(self.main, "unload", lambda: None)()

    def end(self) -> None:
        self.brain.unload()

    def chat_step(self, messages, tools, profile, max_tokens=None):
        yield from self.brain.chat_step(messages, tools, profile, max_tokens)


def translate_brain(settings: Settings, main):
    """The background Hinglish reader: TranslateBrain if the model is installed (local, never :cloud), else None
    (the main brain does it)."""
    from core.privacy import is_cloud_model

    main = getattr(main, "second", main)  # hybrid: the Ollama brain behind the Apple one
    model = (settings.translate_model or "").strip()
    if not model or model == settings.model or is_cloud_model(model) or getattr(main, "name", "") != "ollama":
        return None
    tb = TranslateBrain(settings, main)
    return tb if tb.available() else None
