"""THE list of AI-isms (one file, so it can grow): phrases that make a draft sound written by an AI, and how each is
fixed. Every draft written in the user's name goes through `clean()` before the user sees it.

An entry is NEVER exempted just because it appears in the user's sent mail (part of it may have been written with an
AI tool). It is kept only if the user allows it explicitly (`robin style` → allow 'Additionally'; the profile's
`allowed_ai_isms`). Add new entries at the end of AI_ISMS.

`judge()` spots sent emails that look AI-written (several AI phrases, unusually long or polished for the user), so
they count less when the profile is built and are picked last as drafting examples.

    action "drop"      remove the whole sentence it's in
    action "replace"   replace the match with `replace` (a string, or a function of the match)
"""

import re
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class AIism:
    name: str  # the phrase as people know it (also used for "keep it, the user writes this")
    pattern: str  # regex, case-insensitive
    action: str = "replace"  # "replace" or "drop"
    replace: str | Callable[[re.Match], str] = ""


def _also(m: re.Match) -> str:
    return "Also, " if m.group(0)[0].isupper() else "also "


def _delve(m: re.Match) -> str:
    return {"e": "look", "es": "looks", "ed": "looked", "ing": "looking"}[m.group(1).lower()] + (m.group(2) or "")


AI_ISMS: list[AIism] = [
    AIism("I hope this email finds you well",
          r"\bI hope (?:this|my) (?:e-?mail|mail|message|note|letter) finds you (?:well|in good health)\b", "drop"),
    AIism("I hope you are doing well", r"\bI hope you(?: are|'re| have been)? (?:doing )?(?:well|great|good)\b", "drop"),
    AIism("I wanted to reach out", r"\bI (?:just )?wanted to reach out (?:to you )?to\s+", replace="I wanted to "),
    AIism("I wanted to reach out", r"\bI (?:just )?wanted to reach out (?:to you )?(?:regarding|about|concerning|"
                                   r"with regard to)\s+", replace="This is about "),
    AIism("I wanted to reach out", r"\bI (?:just )?wanted to reach out\b", "drop"),
    AIism("I am writing to", r"\bI(?: am|'m) writing (?:to you )?(?:in order )?to\s+", replace="I would like to "),
    AIism("I am writing to", r"\bI(?: am|'m) writing (?:this (?:e-?mail|mail) )?(?:to you )?(?:regarding|about|"
                             r"concerning|with regard to|in regards? to)\s+", replace="This is about "),
    AIism("I am writing to", r"\bI(?: am|'m) writing (?:this (?:e-?mail|mail) |to you )?(?:because|as)\s+", replace=""),
    AIism("I am writing to", r"\bI(?: am|'m) writing (?:this|to you)\b", "drop"),
    AIism("Furthermore", r"\bfurthermore\b,?\s*", replace=_also),
    AIism("Moreover", r"\bmoreover\b,?\s*", replace=_also),
    AIism("Additionally", r"\badditionally\b,?\s*", replace=_also),
    AIism("delve", r"\bdelv(e|es|ed|ing)\b(\s+into)?", replace=_delve),
    AIism("please do not hesitate", r"\b(?:please )?(?:do not|don't) hesitate to (?:contact|reach out to|get in touch "
                                    r"with|email|write to|ask)\b", "drop"),
    AIism("please do not hesitate", r"\b(?:please )?(?:do not|don't) hesitate to\s+", replace="please "),
    AIism("I truly appreciate", r"\bI (?:truly|really truly|deeply|sincerely|genuinely) appreciate\b",
          replace="I appreciate"),
    AIism("kindly do the needful", r"\b(?:kindly |please )?do the needful\b", "drop"),
    AIism("at your earliest convenience", r"\bat your earliest convenience\b", replace="when you can"),
    AIism("Thank you for your time and consideration", r"\bthank you (?:so much )?for your time and consideration\b",
          replace="Thank you for your time"),
    AIism("I sincerely apologize for any inconvenience", r"\bI (?:sincerely |deeply )?apologi[sz]e for any "
                                                         r"inconvenience(?: (?:this|that) (?:may|might) (?:have )?"
                                                         r"cause[d]?| caused)?", replace="Sorry for the trouble"),
    AIism("rest assured", r"\brest assured,?\s*", replace=""),
    AIism("em-dash", r"\s*[—]\s*|\s+–\s+", replace=", "),
]

# "valuable, insightful, and engaging" style padding: three soft adjectives in a row → keep the first.
PAD_ADJECTIVES = ("valuable", "insightful", "helpful", "kind", "generous", "thoughtful", "comprehensive", "detailed",
                  "clear", "engaging", "informative", "wonderful", "amazing", "incredible", "invaluable", "prompt",
                  "timely", "continued", "unwavering", "tremendous", "constant", "patient", "excellent", "great",
                  "fantastic", "supportive", "encouraging", "meaningful", "enriching", "rewarding", "thorough")
_ADJ = "|".join(PAD_ADJECTIVES)
TRIPLE_ADJECTIVES = re.compile(rf"\b({_ADJ}),\s+(?:{_ADJ}),?\s+and\s+(?:{_ADJ})\b", re.I)
APOLOGY = re.compile(r"\b(?:i(?:'m| am)? (?:so |very |really |truly |deeply |sincerely |extremely )?(?:sorry|"
                     r"apologi[sz]e)|apologies|sorry (?:for|about)|(?:please )?(?:excuse|forgive) (?:me|my))\b", re.I)


def _at_sentence_start(text: str, pos: int) -> bool:
    before = text[:pos].rstrip(" \t")
    return not before or before[-1] in ".!?\n:"


def _drop_sentences(rx: re.Pattern, text: str) -> str:
    """Remove every sentence that contains a match (the sentence ends at . ! ? or a line break)."""
    for m in reversed(list(rx.finditer(text))):
        s = max(text.rfind(c, 0, m.start()) for c in ".!?\n") + 1
        while s < m.start() and text[s] in " \t":
            s += 1
        ends = [i for i in (text.find(c, m.end()) for c in ".!?\n") if i != -1]
        e = min(ends) if ends else len(text)
        while e < len(text) and text[e] in ".!?":
            e += 1
        while e < len(text) and text[e] in " \t":
            e += 1
        text = text[:s] + text[e:]
    return text


def _apply(entry: AIism, text: str) -> tuple[str, bool]:
    rx = re.compile(entry.pattern, re.I)
    if not rx.search(text):
        return text, False
    if entry.action == "drop":
        return _drop_sentences(rx, text), True

    def repl(m: re.Match) -> str:
        rep = entry.replace(m) if callable(entry.replace) else entry.replace
        if _at_sentence_start(m.string, m.start()):
            return rep[0].upper() + rep[1:] if rep else "\x00"  # marker: capitalise what follows
        return rep

    text = rx.sub(repl, text)
    return re.sub(r"\x00[ \t]*([a-z]?)", lambda m: m.group(1).upper(), text), True


def _over_apologising(text: str) -> tuple[str, bool]:
    """Keep the first apology; drop later sentences that are only there to apologise again."""
    sentences = re.split(r"(?<=[.!?])[ \t]+", text)
    seen, out, changed = False, [], False
    for s in sentences:
        if APOLOGY.search(s):
            if seen and len(s.split()) <= 18:
                changed = True
                continue
            seen = True
        out.append(s)
    return " ".join(out) if changed else text, changed


def tidy(text: str) -> str:
    text = re.sub(r"[ \t]+([,.!?;:])", r"\1", text)
    text = re.sub(r",\s*,", ",", text)
    text = re.sub(r"([.!?])\s*,", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"^[ \t]+", "", text, flags=re.M)
    lines = text.split("\n")
    return "\n".join(ln for ln in lines if ln.strip() not in (",", ".")).strip()


def clean(text: str, *, keep: set[str] | frozenset = frozenset(), never: list[str] | tuple = (),
          replacements: dict[str, str] | None = None) -> tuple[str, list[str]]:
    """Fix every AI-ism in `text`. `keep` = entry names the user really writes (left alone); `never` = phrases the
    user's profile says they never write (removed); `replacements` = their own swaps ("Dear" → "Hi").
    Returns (clean text, names of what was fixed)."""
    keep_low = {k.lower() for k in keep}
    fixed: list[str] = []
    for src, dst in (replacements or {}).items():
        rx = re.compile(rf"(?<![\w]){re.escape(src)}(?![\w])", re.I)
        if rx.search(text):
            text = rx.sub(dst, text)
            fixed.append(f"{src} → {dst}")
    for entry in AI_ISMS:
        if entry.name.lower() in keep_low:
            continue
        text, hit = _apply(entry, text)
        if hit and entry.name not in fixed:
            fixed.append(entry.name)
    if "triple adjectives" not in keep_low and TRIPLE_ADJECTIVES.search(text):
        text = TRIPLE_ADJECTIVES.sub(lambda m: m.group(1), text)
        fixed.append("triple adjectives")
    if "over-apologising" not in keep_low:
        new_lines = []
        hit_any = False
        for para in text.split("\n"):
            para, hit = _over_apologising(para)
            hit_any |= hit
            new_lines.append(para)
        text = "\n".join(new_lines)
        if hit_any:
            fixed.append("over-apologising")
        # also across paragraphs: a second apology paragraph is dropped
    for phrase in never:
        phrase = phrase.strip()
        if not phrase or phrase in (replacements or {}):
            continue
        rx = re.compile(rf"(?<![\w]){re.escape(phrase)}(?![\w])[,!]?", re.I)
        if rx.search(text):
            text = rx.sub("", text)
            fixed.append(f"never: {phrase}")
    return tidy(text), fixed


def found(text: str, keep: set[str] | frozenset = frozenset()) -> list[str]:
    """Names of AI-isms still present (for checks and tests)."""
    keep_low = {k.lower() for k in keep}
    hits = [e.name for e in AI_ISMS if e.name.lower() not in keep_low and re.search(e.pattern, text, re.I)]
    if TRIPLE_ADJECTIVES.search(text):
        hits.append("triple adjectives")
    return sorted(set(hits))


# The phrases shown to the drafting model ("never use these"): one per name.
PROMPT_LIST = list(dict.fromkeys(e.name for e in AI_ISMS if e.name != "em-dash")) + [
    "em-dashes (—)", "three adjectives in a row", "apologising more than once"]


# Email tone "polished" (the user's real email voice is AI-assisted, clean and professional): these entries are fine
# there. The worst clichés ("I hope this email finds you well", "I am writing to", "Thank you for your time and
# consideration", "delve", "please do not hesitate", em-dashes…) are still removed in every tone.
POLISHED_OK = frozenset({"Furthermore", "Moreover", "Additionally", "I truly appreciate", "at your earliest convenience"})
TONES = ("polished", "my-typing")


# ---------------------------------------------------------------- spotting AI-written sent emails
# Signs that are typical of AI-written email but too ordinary to rewrite in a draft: used for detection only.
AI_SIGNS = {
    "I look forward to hearing from you": r"\bI (?:look|am looking) forward to (?:hearing from you|your (?:reply|response))\b",
    "thank you for your understanding": r"\bthank you (?:so much )?for your (?:kind )?(?:understanding|patience)\b",
    "I would greatly appreciate": r"\bI would (?:greatly|really|truly|sincerely|deeply) appreciate\b",
    "please let me know if you have any questions": r"\b(?:please )?(?:let me know|feel free to (?:reach out|contact "
                                                    r"me)) if (?:you )?(?:have|need|require) any (?:further |additional |"
                                                    r"other )?(?:questions|clarifications?|information|details)\b",
    "I am reaching out": r"\bI(?: am|'m) reaching out\b",
    "I wanted to take a moment": r"\bI (?:wanted|would like) to take (?:a|this) moment\b",
    "I would like to express": r"\bI would like to (?:express|extend) my\b",
    "I hope this message finds you": r"\bI hope (?:this|my) (?:message|note) finds you\b",
}
AI_WEIGHT = 0.25  # an AI-looking sent email counts a quarter as much
TYPED_WEIGHT = 1.5  # a short email with no AI phrase: clearly typed by the user, counts extra
SHORT_WORDS = 60


def signs(text: str) -> list[str]:
    """Every AI phrase (filter list + detection-only signs) found in `text`."""
    hits = set(found(text))
    hits.update(name for name, rx in AI_SIGNS.items() if re.search(rx, text, re.I))
    return sorted(hits)


def judge(text: str, typical_words: int = 0) -> tuple[str, float]:
    """Does this sent email look AI-written? Returns (kind, weight): "ai" (several AI phrases, or two plus unusually
    long/polished for the user), "typed" (short, no AI phrase) or "normal"."""
    words = len(text.split())
    hits = len(signs(text))
    sentences = [x for x in re.split(r"(?<=[.!?])\s+|\n+", text) if len(x.split()) >= 2]
    avg = sum(len(x.split()) for x in sentences) / len(sentences) if sentences else 0
    polished = (typical_words > 0 and words > max(120, 2 * typical_words)) or "\u2014" in text or avg >= 24
    if hits >= 3 or (hits >= 2 and polished):
        return "ai", AI_WEIGHT
    if hits == 0 and words <= SHORT_WORDS:
        return "typed", TYPED_WEIGHT
    return "normal", 1.0


def entry_for(phrase: str) -> str | None:
    """The AI-ism name a phrase the user typed refers to ('additionally,' → 'Additionally'), or None."""
    low = phrase.strip().strip("'\"").lower()
    if not low:
        return None
    names = list(dict.fromkeys(e.name for e in AI_ISMS)) + ["triple adjectives", "over-apologising"]
    for name in names:
        if name.lower() == low or (low in ("—", "em dash", "em dashes", "em-dashes") and name == "em-dash"):
            return name
    for e in AI_ISMS:
        if e.name != "em-dash" and re.search(e.pattern, phrase + " it", re.I):
            return e.name
    return None
