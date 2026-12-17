"""Name matching shared with the WhatsApp module (one scorer: modules/whatsapp/wa_ops.name_score)."""

import sys
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[2] / "modules" / "whatsapp"
if str(_MODULE) not in sys.path:
    sys.path.insert(0, str(_MODULE))

from wa_ops import name_score, norm_name  # noqa: E402

__all__ = ["name_score", "norm_name", "score"]


def score(said: str, name: str) -> float:
    """0-1: how well what the user said matches a name (fuzzy, case-insensitive, multi-word)."""
    return name_score(norm_name(said), norm_name(name))
