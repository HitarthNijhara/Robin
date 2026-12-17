"""Calculators: plain Python, no model, always exact (Step 7).

- attendance %, how many classes you can still miss for a target %, how many in a row you must attend to get back
- SGPA / CGPA from credits + grades, on the grade scale the user gave in setup (never guessed)
- what you need in the end-sem for a target overall % (from the course outline's weights), and for a target CGPA

Every function returns plain numbers; core/moodle/answers.py turns them into sentences.
"""

import math
from dataclasses import dataclass


class CalcError(ValueError):
    """Missing or impossible input, in plain words (shown to the user)."""


def attendance_pct(attended: float, total: float) -> float:
    if total <= 0:
        raise CalcError("there are no classes recorded yet")
    return 100.0 * attended / total


def can_miss(attended: int, total: int, target: float = 75.0, remaining: int | None = None) -> int:
    """How many more classes you can miss and stay at or above `target` %.
    remaining = classes still to come this semester (then: misses among those); None = missing the very next ones
    in a row (the safe, pessimistic reading)."""
    t = _pct(target)
    if remaining is None:
        # attended / (total + n) >= t  →  n <= attended / t - total
        return max(0, math.floor(attended / t - total + 1e-9))
    if remaining < 0:
        raise CalcError("remaining classes can't be negative")
    # (attended + remaining - n) / (total + remaining) >= t
    return max(0, min(remaining, math.floor(attended + remaining - t * (total + remaining) + 1e-9)))


def must_attend(attended: int, total: int, target: float = 75.0) -> int:
    """Classes in a row you must attend to reach `target` % (0 if you're already there)."""
    t = _pct(target)
    if t >= 1:
        return 0 if attended >= total else -1  # 100 %: impossible once you've missed one
    return max(0, math.ceil((t * total - attended) / (1 - t) - 1e-9))


def _pct(target: float) -> float:
    if not 0 < target <= 100:
        raise CalcError("the attendance target must be between 0 and 100 %")
    return target / 100.0


# ---------------------------------------------------------------- grade points
def points(grade: str, scale: dict[str, float]) -> float:
    if not scale:
        raise CalcError("your college's grade scale isn't set yet: run  uv run robin setup moodle  and enter it")
    g = (grade or "").strip().upper()
    norm = {k.strip().upper(): v for k, v in scale.items()}
    if g not in norm:
        raise CalcError(f"\"{grade}\" isn't on your grade scale ({', '.join(scale)})")
    return float(norm[g])


def sgpa(courses: list[tuple[float, str]], scale: dict[str, float]) -> float:
    """[(credits, letter grade)] → SGPA on your scale."""
    credits = sum(c for c, _ in courses)
    if credits <= 0:
        raise CalcError("no credits given")
    return sum(c * points(g, scale) for c, g in courses) / credits


def cgpa(prev_cgpa: float, prev_credits: float, sem_sgpa: float, sem_credits: float) -> float:
    total = prev_credits + sem_credits
    if total <= 0:
        raise CalcError("no credits given")
    return (prev_cgpa * prev_credits + sem_sgpa * sem_credits) / total


def required_sgpa(target_cgpa: float, prev_cgpa: float, prev_credits: float, sem_credits: float) -> float:
    """The SGPA this semester needed for `target_cgpa` overall."""
    if sem_credits <= 0:
        raise CalcError("this semester's credits aren't set yet: run  uv run robin setup moodle")
    return (target_cgpa * (prev_credits + sem_credits) - prev_cgpa * prev_credits) / sem_credits


def lowest_grade_for(points_needed: float, scale: dict[str, float]) -> str | None:
    """The lowest letter on the scale worth at least `points_needed` (None if even the top isn't enough)."""
    ok = [(v, k) for k, v in scale.items() if v >= points_needed - 1e-9]
    return min(ok)[1] if ok else None


# ---------------------------------------------------------------- end-sem
@dataclass
class EndSem:
    needed_pct: float  # % you need in the end-sem (may be > 100 = impossible, < 0 = already safe)
    end_weight: float  # the end-sem's weight in the course, %
    have: float  # weighted % already earned from the other parts
    missing: list[str]  # parts with a weight but no score yet (counted as 0)


def endsem_needed(weights: dict[str, float], scores: dict[str, tuple[float, float]], target_pct: float,
                  end_key: str = "end-sem") -> EndSem:
    """weights: {"Labs": 20, "Mid-sem": 30, "End-sem": 40, …} (%); scores: {"Mid-sem": (24, 30), …} (got, out of).
    → the end-sem % needed for `target_pct` overall."""
    w = {k.strip().lower(): float(v) for k, v in weights.items()}
    end = next((k for k in w if k.replace(" ", "").replace("-", "") in ("endsem", "endsemester", "final",
                                                                        "finalexam", "endterm")), None)
    if end is None:
        raise CalcError("the course outline doesn't give an end-sem weight")
    have, missing = 0.0, []
    s = {k.strip().lower(): v for k, v in scores.items()}
    for part, weight in w.items():
        if part == end:
            continue
        got = s.get(part)
        if got is None or not got[1]:
            missing.append(part)
            continue
        have += weight * got[0] / got[1]
    need = 100.0 * (target_pct - have) / w[end]
    return EndSem(round(need, 1), w[end], round(have, 1), missing)
