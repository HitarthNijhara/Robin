"""The user's writing-style profile: how THEY write, learned locally from their own sent messages (with permission)
or pasted samples. Stored only in Robin's private data folder (memory/style.json), never sent anywhere.

Built per recipient type (professor / TA / admin / club / friend / family / other): greetings and sign-offs they
actually use, typical length, sentence length, formality, punctuation and capitalisation habits, emoji use,
phrases they often use, phrases they never use, their own rules ("I never write 'Dear', I write 'Hi'") and what
they changed in Robin's drafts (memory/style/feedback.py).

Partly AI-written sent mail must not teach Robin AI phrases: AI phrases are never exempted from the filter just
because they appear in sent mail (only `robin style` → allow '…' does that), and AI-looking emails count less.
Free text the user types is saved as a rule only if it reads as an instruction AND they confirm it.
"""

import json
import re
import statistics
from collections import Counter
from datetime import datetime

from pydantic import BaseModel, Field

from core import paths
from core.mail.text import SIGNOFF_RE, split_signature, strip_quoted
from memory.style import aiisms

TYPES = ("professor", "TA", "admin", "club", "friend", "family", "other")
FORMAL_TYPES = ("professor", "TA", "admin", "other")
GREETING_RE = re.compile(r"^\s*(?:hi|hello|hey|hii+|dear|respected|good (?:morning|afternoon|evening)|greetings|"
                         r"yo|sup)\b[^\n]{0,40}$", re.I)
_TITLE_WORDS = {"sir", "ma'am", "maam", "madam", "mam", "professor", "prof", "prof.", "dr", "dr.", "all", "everyone",
                "team", "there", "sir/ma'am", "sir/madam", "students", "guys", "bro", "folks"}
_CONTRACTION = re.compile(r"\b\w+'(?:s|re|ve|ll|d|m|t)\b", re.I)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
# Step 6: chat messages (WhatsApp) are more naturally the user's own, so they count more for TONE; greetings,
# sign-offs, length and formality still come from email only (emails stay more formal).
CHANNEL_TONE_WEIGHT = {"email": 1.0, "whatsapp": 2.0}
_AI_WORDS = re.compile(r"\b(?:additionally|furthermore|moreover|delv\w*|consideration|hesitate|inconvenience|"
                       r"earliest convenience|rest assured|writing to|reach(?:ing)? out|finds you|truly appreciate|"
                       r"do the needful|forward to hearing|greatly appreciate)\b", re.I)
_STOP = set("the a an to of and or in on at for is are was be i you it this that with my your me we our as by from "
            "will can could would should if so do have has had not but just also please".split())


class StyleProfile(BaseModel):
    built_at: str = ""
    source: str = ""  # "sent mail" / "pasted samples"
    sample_count: int = 0
    counts: dict[str, int] = Field(default_factory=dict)  # samples per recipient type
    greetings: dict[str, list[str]] = Field(default_factory=dict)  # type → most used first ("{name}" = their name)
    no_greeting: dict[str, float] = Field(default_factory=dict)  # type → share of emails with no greeting at all
    signoffs: dict[str, list[str]] = Field(default_factory=dict)
    sign_names: dict[str, str] = Field(default_factory=dict)  # type → how they sign ("Sam Test", "sam")
    length_words: dict[str, int] = Field(default_factory=dict)  # median words per email, per type
    sentence_words: float = 0.0
    formality: dict[str, str] = Field(default_factory=dict)  # type → formal / neutral / casual
    contractions: float = 0.0  # per email
    exclamations: float = 0.0  # per email
    emoji: float = 0.0  # share of emails with an emoji
    lowercase: dict[str, float] = Field(default_factory=dict)  # type → share of emails written all lower case
    em_dash: bool = False
    phrases: list[str] = Field(default_factory=list)  # phrases they often use
    allowed_ai_isms: list[str] = Field(default_factory=list)  # AI-isms the user explicitly allowed (robin style)
    never: list[str] = Field(default_factory=list)  # phrases they never write (their rules + edits)
    replacements: dict[str, str] = Field(default_factory=dict)  # their own swaps: "Dear" → "Hi"
    rules: list[str] = Field(default_factory=list)  # free-text rules they told Robin
    feedback: dict[str, int] = Field(default_factory=dict)  # what they changed in drafts → how often
    pref_greeting: dict[str, str] = Field(default_factory=dict)  # "professor" / "everyone" → chosen by the user
    pref_signoff: dict[str, str] = Field(default_factory=dict)
    down_weighted: dict[str, int] = Field(default_factory=dict)  # type → sent emails that looked AI-written
    typed: int = 0  # short emails clearly typed by the user (counted extra)
    channels: dict[str, int] = Field(default_factory=dict)  # samples per channel (email / whatsapp)
    # EMAIL tone: "polished" (default: the user's email voice is AI-assisted: clean, concise, professional; AI-looking
    # sent emails count fully) or "my-typing" (sounds like what they type themselves; AI-looking emails count less).
    # WhatsApp (Step 6) always uses their casual voice.
    email_tone: str = "polished"
    # Step 6: how the user types on WhatsApp (their casual voice; never affected by email_tone)
    chat_words: int = 0  # median words per message
    chat_lowercase: float = 0.0  # share of messages written all lower case
    chat_caps: float = 0.0  # share starting with a capital letter (proper case only if this is high)
    chat_emoji: float = 0.0  # share with an emoji
    chat_languages: dict[str, float] = Field(default_factory=dict)  # english / hinglish / hindi shares

    @property
    def empty(self) -> bool:
        return (self.sample_count == 0 and not self.rules and not self.feedback and not self.pref_greeting
                and not self.pref_signoff)

    @staticmethod
    def pref_key(rtype: str) -> str:
        return "professor" if rtype == "professor" else "everyone"

    def greetings_for(self, rtype: str, learned_type: str | None = None) -> list[str]:
        """The user's chosen greeting for this kind of person first, then the ones learned from their mail."""
        pref = self.pref_greeting.get(self.pref_key(rtype), "")
        learned = self.greetings.get(learned_type or rtype) or []
        return list(dict.fromkeys(([pref] if pref else []) + learned))

    def signoffs_for(self, rtype: str, learned_type: str | None = None) -> list[str]:
        pref = self.pref_signoff.get(self.pref_key(rtype), "")
        learned = self.signoffs.get(learned_type or rtype) or []
        return list(dict.fromkeys(([pref] if pref else []) + learned))


# ---------------------------------------------------------------- storage (data folder only)
def style_path():
    return paths.subdir("memory") / "style.json"


def load() -> StyleProfile | None:
    p = style_path()
    if not p.exists():
        return None
    try:
        return StyleProfile.model_validate(json.loads(p.read_text(encoding="utf-8")))
    except (ValueError, OSError):
        return None


def save(profile: StyleProfile) -> None:
    paths.secure_write_text(style_path(), profile.model_dump_json(indent=2))


# ---------------------------------------------------------------- building
def _norm_greeting(line: str, names: tuple[str, ...]) -> str:
    """'Hi Alex,' → 'Hi {name},'; 'Respected Sir,' stays as it is."""
    words = line.strip().split()
    out, named = [], False
    for i, w in enumerate(words):
        bare = w.strip(",.!:").lower()
        if i > 0 and w[:1].isupper() and bare not in _TITLE_WORDS and not named:
            out.append("{name}" + w[len(w.rstrip(",.!:")):])
            named = True
        elif i > 0 and named and w[:1].isupper() and bare not in _TITLE_WORDS:
            continue  # rest of a multi-word name
        else:
            out.append(w)
    return " ".join(out)


def parts(body: str, names: tuple[str, ...] = ()) -> dict:
    """Split one sent email into greeting / main text / sign-off / signature name."""
    text = strip_quoted(body)
    main, sig = split_signature(text, names)
    lines = [ln for ln in main.split("\n") if ln.strip()]
    greeting = ""
    if lines and GREETING_RE.match(lines[0]) and len(lines[0].split()) <= 6:
        greeting = lines[0].strip()
        lines = lines[1:]
    sig_lines = [ln.strip() for ln in sig.split("\n") if ln.strip()]
    signoff = sig_lines[0] if sig_lines and SIGNOFF_RE.match(sig_lines[0]) else ""
    rest = sig_lines[1:] if signoff else sig_lines
    sign_name = rest[0] if rest and len(rest[0].split()) <= 4 else ""
    return {"greeting": greeting, "main": "\n".join(lines).strip(), "signoff": signoff, "sign_name": sign_name}


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if len(s.split()) >= 2]


def _ngrams(text: str) -> set[str]:
    w = re.findall(r"[a-z']+", text.lower())
    out = set()
    for n in (2, 3, 4):
        for i in range(len(w) - n + 1):
            g = w[i:i + n]
            if sum(1 for x in g if x not in _STOP) >= 1 and not all(x in _STOP for x in g[:1] + g[-1:]):
                out.add(" ".join(g))
    return out


def _wcount(pairs) -> Counter:
    c: Counter = Counter()
    for key, w in pairs:
        c[key] += w
    return c


def _wmedian(pairs: list[tuple[float, float]]) -> float:
    pairs = sorted(pairs)
    half, run = sum(w for _, w in pairs) / 2, 0.0
    for v, w in pairs:
        run += w
        if run >= half:
            return v
    return pairs[-1][0] if pairs else 0.0


def _wshare(items: list[dict], cond) -> float:
    total = sum(p["weight"] for p in items)
    return sum(p["weight"] for p in items if cond(p)) / total if total else 0.0


def _wmean(items: list[dict], value, weight="weight") -> float:
    total = sum(p[weight] for p in items)
    return sum(value(p) * p[weight] for p in items) / total if total else 0.0


def _ai_phrase(gram: str) -> bool:
    """A frequent phrase that is really an AI phrase ("additionally the", "your time and consideration")."""
    return bool(_AI_WORDS.search(gram)) or bool(aiisms.signs(gram))


def build(samples: list[dict], *, source: str, names: tuple[str, ...] = (), old: StyleProfile | None = None,
          tone: str | None = None) -> StyleProfile:
    """samples: [{"body": str, "type": recipient type, "channel": "email" (default) / "whatsapp"}]. Keeps the user's
    rules, allowed AI phrases, chosen greetings/sign-offs and feedback from `old`.

    Sent emails that look AI-written count a quarter (aiisms.judge); short ones the user clearly typed count extra.
    Greetings, sign-offs, length and formality come from email only (emails stay more formal); tone (sentence
    length, contractions, exclamation marks, emojis, phrases) also learns from chat messages, which weigh more
    (CHANNEL_TONE_WEIGHT) because they are more naturally the user's own."""
    items: list[dict] = []
    for s in samples:
        body = s.get("body") or ""
        if not body.strip():
            continue
        channel = s.get("channel") if s.get("channel") in CHANNEL_TONE_WEIGHT else "email"
        # a chat message is all "main text": no greeting / sign-off / signature to split off
        p = parts(body, names) if channel == "email" else {"greeting": "", "main": body.strip(), "signoff": "",
                                                            "sign_name": ""}
        p["type"] = s.get("type") if s.get("type") in TYPES else "other"
        p["channel"] = channel
        p["body"] = strip_quoted(body)
        items.append(p)
    email_lengths = [len(p["main"].split()) for p in items if p["channel"] == "email"]
    typical = int(statistics.median(email_lengths)) if email_lengths else 0
    tone = tone or (old.email_tone if old is not None else StyleProfile().email_tone)
    for p in items:
        p["kind"], p["weight"] = aiisms.judge(f"{p['main']}\n{p['signoff']}", typical)
        if tone == "polished" and p["channel"] == "email":
            p["weight"] = 1.0  # polished IS their email voice: AI-looking emails count fully, typed ones no extra
        p["tone_weight"] = p["weight"] * CHANNEL_TONE_WEIGHT[p["channel"]]
    emails = [p for p in items if p["channel"] == "email"]
    prof = StyleProfile(built_at=datetime.now().isoformat(timespec="seconds"), source=source,
                        sample_count=len(items), email_tone=tone)
    prof.channels = dict(Counter(p["channel"] for p in items))
    prof.typed = sum(1 for p in emails if p["kind"] == "typed")
    prof.down_weighted = dict(Counter(p["type"] for p in emails if p["kind"] == "ai"))
    by_type: dict[str, list[dict]] = {}
    for p in emails:
        by_type.setdefault(p["type"], []).append(p)
    for t, its in by_type.items():
        prof.counts[t] = len(its)
        greets = _wcount((_norm_greeting(p["greeting"], names), p["weight"]) for p in its if p["greeting"])
        prof.greetings[t] = [g for g, _ in greets.most_common(3)]
        prof.no_greeting[t] = round(_wshare(its, lambda p: not p["greeting"]), 2)
        offs = _wcount((p["signoff"], p["weight"]) for p in its if p["signoff"])
        prof.signoffs[t] = [o for o, _ in offs.most_common(3)]
        signs = _wcount((p["sign_name"], p["weight"]) for p in its if p["sign_name"])
        if signs:
            prof.sign_names[t] = signs.most_common(1)[0][0]
        prof.length_words[t] = int(_wmedian([(len(p["main"].split()), p["weight"]) for p in its]))
        prof.lowercase[t] = round(_wshare(its, lambda p: bool(p["main"]) and p["main"] == p["main"].lower()), 2)
        contractions = _wmean(its, lambda p: len(_CONTRACTION.findall(p["main"])))
        formal_greet = _wshare(its, lambda p: bool(re.match(r"(?i)(dear|respected)", p["greeting"])))
        casual = _wshare(its, lambda p: bool(re.match(r"(?i)(hey|hii+|yo|sup)\b", p["greeting"])) or
                         p["main"] == p["main"].lower())
        prof.formality[t] = ("formal" if formal_greet >= 0.5 else "casual" if casual >= 0.5 or contractions >= 2
                             else "neutral")
    sents = [(len(x.split()), p["tone_weight"]) for p in items for x in _sentences(p["main"])]
    total = sum(w for _, w in sents)
    prof.sentence_words = round(sum(n * w for n, w in sents) / total, 1) if total else 0.0
    prof.contractions = round(_wmean(items, lambda p: len(_CONTRACTION.findall(p["main"])), "tone_weight"), 2)
    prof.exclamations = round(_wmean(items, lambda p: p["main"].count("!"), "tone_weight"), 2)
    prof.emoji = round(_wmean(items, lambda p: 1.0 if _EMOJI.search(p["main"]) else 0.0, "tone_weight"), 2)
    prof.em_dash = sum(p["body"].count("—") for p in items if p["kind"] != "ai") >= 2
    grams = _wcount((g, p["tone_weight"]) for p in items for g in _ngrams(p["main"]))
    need = 2 if len(items) < 30 else 3
    common = [g for g, c in grams.most_common(80) if c >= need and not _ai_phrase(g)]
    # drop phrases contained in a longer chosen one
    chosen: list[str] = []
    for g in sorted(common, key=lambda g: (-grams[g], -len(g))):
        if not any(g in c or c in g for c in chosen):
            chosen.append(g)
    prof.phrases = chosen[:8]
    chats = [p["main"] or p["body"] for p in items if p["channel"] == "whatsapp"]
    chats = [c for c in chats if c.strip()]
    if chats:
        prof.chat_words = int(statistics.median(len(c.split()) for c in chats))
        prof.chat_lowercase = round(sum(1 for c in chats if c == c.lower()) / len(chats), 2)
        prof.chat_caps = round(sum(1 for c in chats if c.lstrip()[:1].isupper()) / len(chats), 2)
        prof.chat_emoji = round(sum(1 for c in chats if _EMOJI.search(c)) / len(chats), 2)
        from core.whatsapp.lang import language_mix

        prof.chat_languages = language_mix(chats)
    if old is not None:
        prof.never, prof.replacements, prof.rules, prof.feedback = old.never, old.replacements, old.rules, old.feedback
        prof.allowed_ai_isms, prof.pref_greeting, prof.pref_signoff = (old.allowed_ai_isms, old.pref_greeting,
                                                                       old.pref_signoff)
    return prof


def drop_non_rules(profile: StyleProfile) -> list[str]:
    """Remove saved 'rules' that aren't instructions (e.g. a comment typed at 'Does that sound like you?' before
    rules needed confirming). Returns what was removed."""
    removed = [r for r in profile.rules if not is_instruction(r)]
    profile.rules = [r for r in profile.rules if is_instruction(r)]
    return removed


def rebuild(db, names: tuple[str, ...] = ()) -> tuple[StyleProfile | None, list[str]]:
    """Rebuild the profile from the samples already saved (no mail is read again), with the current rules: AI
    phrases never auto-allowed, AI-looking emails down-weighted, non-instruction rules dropped.
    Returns (profile or None if there are no samples, removed rules)."""
    from memory.style import examples

    samples = examples.stored_samples(db)
    old = load()
    if not samples:
        if old is None:
            return None, []
        removed = drop_non_rules(old)
        save(old)
        return old, removed
    prof = build(samples, source=(old.source if old and old.source else "sent emails"), names=names, old=old)
    removed = drop_non_rules(prof)
    save(prof)
    return prof, removed


# ---------------------------------------------------------------- the user's own rules
_Q = r"['\"‘’“”]?"
_NEVER_THEN = re.compile(rf"^\s*i (?:never|don'?t|do not) (?:write|say|use|start with|sign off with) {_Q}(.+?){_Q}"
                         rf"\s*(?:[,;.]\s*|\s+)(?:i (?:always )?(?:write|say|use)|instead,? i (?:write|say|use)|"
                         rf"use|write) {_Q}(.+?){_Q}\s*[.!]?\s*$", re.I)
_INSTEAD = re.compile(rf"^\s*(?:use|write|say) {_Q}(.+?){_Q} instead of {_Q}(.+?){_Q}\s*[.!]?\s*$", re.I)
_NEVER = re.compile(rf"^\s*(?:i (?:never|don'?t|do not) (?:write|say|use)|never (?:write|say|use)|don'?t (?:write|say|"
                    rf"use)|stop (?:writing|saying|using)) {_Q}(.+?){_Q}\s*[.!]?\s*$", re.I)


_ALLOW = re.compile(rf"^\s*(?:please\s+)?(?:allow|keep|whitelist|stop removing|i (?:really |actually )?(?:do )?"
                    rf"(?:write|say|use)) {_Q}(.+?){_Q}\s*(?:in my drafts)?\s*[.!]?\s*$", re.I)
# A clear instruction for drafts: starts like a command ("never…", "use…", "keep it short") or a statement of habit
# ("I always…", "I never…"). Comments ("more or less thats me lol") are not instructions.
_INSTRUCTION = re.compile(
    r"^\s*(?:please\s+)?(?:(?:always|never|don'?t|do not|stop|avoid|use|write|say|start|begin|end|sign(?: off)?|keep|"
    r"make|add|remove|drop|skip|allow|whitelist|call|address|no more|less|shorter|longer)\b|"
    r"i (?:always|never|don'?t|do not|usually|prefer|like to|want|write|say|use|sign|start|end|avoid)\b)", re.I)
_APPROVE = re.compile(r"^\s*(?:y|yes|yeah|yep|yup|ya|ok|okay|sure|correct|right|exactly|pretty much|more or less|"
                      r"mostly|close enough|basically|sounds? (?:right|good|about right|like me)|that'?s (?:me|it|right)|"
                      r"looks (?:good|right))\b", re.I)
NOT_A_RULE = ("I haven't saved that: it doesn't read as an instruction for your drafts. A rule looks like "
              "\"I never write 'Dear', I write 'Hi'\" or \"keep emails to professors short\".")
YES = ("y", "yes", "ok", "sure", "yep", "yeah")


def is_instruction(text: str) -> bool:
    """Only clear instructions become rules."""
    text = (text or "").strip()
    if len(text.split()) < 2:
        return False
    if _NEVER_THEN.match(text) or _INSTEAD.match(text) or _NEVER.match(text) or _ALLOW.match(text):
        return True
    return bool(_INSTRUCTION.match(text))


def approves(text: str) -> bool:
    """'yes', 'pretty much', 'more or less thats me…': agreement, not a change (unless it quotes a phrase)."""
    return bool(_APPROVE.match(text or "")) and not re.search(r"['\"‘’“”]", text) and not is_instruction(text)


def add_rule(profile: StyleProfile, text: str) -> tuple[StyleProfile, str]:
    """Work out what an instruction the user typed means. Returns (new profile, what it does, in plain words). The
    caller saves it only after the user confirms (confirm_rule); text that isn't an instruction changes nothing."""
    text = text.strip()
    if not text:
        return profile, ""
    if not is_instruction(text):
        return profile, NOT_A_RULE
    p = profile.model_copy(deep=True)
    m = _NEVER_THEN.match(text)
    if m:
        old, new = m.group(1).strip(), m.group(2).strip()
        p.replacements[old] = new
        p.never = [x for x in p.never if x.lower() != old.lower()] + [old]
        p.rules.append(text)
        return p, f"\"{old}\" becomes \"{new}\" in your drafts."
    m = _INSTEAD.match(text)
    if m:
        new, old = m.group(1).strip(), m.group(2).strip()
        p.replacements[old] = new
        p.rules.append(text)
        return p, f"\"{old}\" becomes \"{new}\" in your drafts."
    m = _NEVER.match(text)
    if m:
        phrase = m.group(1).strip()
        if phrase.lower() not in {x.lower() for x in p.never}:
            p.never.append(phrase)
        p.allowed_ai_isms = [x for x in p.allowed_ai_isms if x != aiisms.entry_for(phrase)]
        p.rules.append(text)
        return p, f"Drafts will never contain \"{phrase}\"."
    m = _ALLOW.match(text)
    if m:
        name = aiisms.entry_for(m.group(1))
        if name is None:
            return profile, (f"\"{m.group(1).strip()}\" isn't on the AI-phrase list, so drafts may already use it. "
                             "Nothing to change.")
        if name not in p.allowed_ai_isms:
            p.allowed_ai_isms.append(name)
        p.never = [x for x in p.never if aiisms.entry_for(x) != name]
        p.rules.append(text)
        return p, f"\"{name}\" is allowed in your drafts (the AI-phrase filter leaves it alone)."
    p.rules.append(text)
    return p, f"A rule for every draft: \"{text}\"."


def confirm_rule(profile: StyleProfile, text: str, ask, say) -> StyleProfile:
    """Free text → shown in plain words → saved only after 'yes'. Returns the (possibly unchanged) profile."""
    new, said = add_rule(profile, text)
    if new == profile:
        say(said)
        return profile
    if ask(f"{said} Save this as a rule? yes / no: ").strip().lower() in YES:
        save(new)
        say("Saved.")
        return new
    say("Not saved.")
    return profile


def remove_rule(profile: StyleProfile, n: int) -> tuple[StyleProfile, str]:
    """Remove rule number n (1 = first, as `describe` numbers them) and undo what it did."""
    if not 1 <= n <= len(profile.rules):
        return profile, f"There's no rule {n}." + (f" Rules are numbered 1 to {len(profile.rules)}."
                                                     if profile.rules else " You have no rules.")
    p = profile.model_copy(deep=True)
    text = p.rules.pop(n - 1)
    if m := _NEVER_THEN.match(text):
        p.replacements.pop(m.group(1).strip(), None)
        p.never = [x for x in p.never if x.lower() != m.group(1).strip().lower()]
    elif m := _INSTEAD.match(text):
        p.replacements.pop(m.group(2).strip(), None)
    elif m := _NEVER.match(text):
        p.never = [x for x in p.never if x.lower() != m.group(1).strip().lower()]
    elif m := _ALLOW.match(text):
        p.allowed_ai_isms = [x for x in p.allowed_ai_isms if x != aiisms.entry_for(m.group(1))]
    return p, f"Removed rule {n}: \"{text}\"."


def set_tone(profile: StyleProfile, tone: str, db=None, names: tuple[str, ...] = ()) -> StyleProfile:
    """Switch the email tone; with a database the profile is re-weighted from the saved samples (no mail read)."""
    tone = {"polished": "polished", "my-typing": "my-typing", "my typing": "my-typing", "typing": "my-typing",
            "mine": "my-typing", "casual": "my-typing"}.get((tone or "").strip().lower(), "")
    if not tone:
        raise ValueError("email tone is 'polished' or 'my-typing'")
    p = profile.model_copy(deep=True)
    p.email_tone = tone
    if db is not None:
        from memory.style import examples

        samples = examples.stored_samples(db)
        if samples:
            p = build(samples, source=p.source or "sent emails", names=names, old=p, tone=tone)
    return p


def set_preference(profile: StyleProfile, what: str, who: str, value: str) -> StyleProfile:
    """what: 'greeting' / 'signoff'; who: 'professor' / 'everyone'; '' clears it. '<name>' / '[name]' → '{name}'."""
    p = profile.model_copy(deep=True)
    target = p.pref_greeting if what == "greeting" else p.pref_signoff
    value = re.sub(r"<\s*name\s*>|\[\s*name\s*\]", "{name}", value.strip(), flags=re.I)
    if value:
        target[who] = value
    else:
        target.pop(who, None)
    return p


# ---------------------------------------------------------------- plain words
_TYPE_LABEL = {"professor": "Professors", "TA": "TAs", "admin": "Admin / offices", "club": "Clubs",
               "friend": "Friends", "family": "Family", "other": "Everyone else"}


def _rate(x: float) -> str:
    return "never" if x == 0 else "rarely" if x < 0.3 else "sometimes" if x < 1 else "often"


def describe(p: StyleProfile | None) -> str:
    if p is None or p.empty:
        return ("No style profile yet. Until there is one, drafts are short, plain and polite, with no AI phrases.\n"
                "Build it with:  uv run robin setup style")
    out = []
    if p.sample_count:
        out.append(f"Built from {p.sample_count} of your {p.source} ({p.built_at[:10]}).")
    for t in TYPES:
        if t not in p.counts:
            continue
        g = p.greetings_for(t)
        chosen = bool(p.pref_greeting.get(p.pref_key(t)))
        start = (f"you start with \"{g[0]}\"" if g and (chosen or p.no_greeting.get(t, 0) < 0.5)
                 else "you usually skip the greeting")
        off = p.signoffs_for(t)
        end = f", end with \"{off[0]}\"" if off else ""
        name = p.sign_names.get(t)
        signed = f" and sign \"{name}\"" if name else ""
        low = ", all lower case" if p.lowercase.get(t, 0) >= 0.5 else ""
        out.append(f"- {_TYPE_LABEL[t]} ({p.counts[t]}): {start}{end}{signed}. About {p.length_words.get(t, 0)} "
                   f"words, {p.formality.get(t, 'neutral')}{low}.")
    out.append("- Email tone: " + ("polished: clean, concise, professional emails (your usual AI-assisted voice), "
                                   "without the worst clichés." if p.email_tone == "polished" else
                                   "my-typing: emails sound like what you type yourself.")
               + " WhatsApp always uses your casual voice.")
    if p.pref_greeting or p.pref_signoff:
        bits = []
        for who, label in (("professor", "professors"), ("everyone", "everyone else")):
            g, o = p.pref_greeting.get(who), p.pref_signoff.get(who)
            if g or o:
                bits.append(f"{label}: " + ", ".join(x for x in (f"greeting \"{g}\"" if g else "",
                                                                  f"sign-off \"{o}\"" if o else "") if x))
        out.append("- Your chosen greeting/sign-off: " + "; ".join(bits) + ".")
    if p.sample_count:
        out.append(f"- Sentences: about {p.sentence_words:.0f} words. Contractions: {_rate(p.contractions)}. "
                   f"Exclamation marks: {_rate(p.exclamations)}. Emojis: {_rate(p.emoji)}. "
                   f"Em-dashes: {'yes' if p.em_dash else 'never'}.")
        emails = p.channels.get("email", 0) if p.channels else p.sample_count
        ai = sum(p.down_weighted.values())
        per = ", ".join(f"{_TYPE_LABEL[t].lower()} {n}" for t, n in sorted(p.down_weighted.items(),
                                                                            key=lambda kv: -kv[1]))
        if emails and ai and p.email_tone == "polished":
            out.append(f"- {ai} of your {emails} sent emails look AI-polished ({per}); in polished tone they count "
                       "fully.")
        elif emails and ai:
            out.append(f"- {ai} of your {emails} sent emails looked AI-written (several AI phrases, unusually long or "
                       f"polished), so they count a quarter as much ({per}).")
        elif emails:
            out.append(f"- None of your {emails} sent emails looked AI-written.")
        if emails and p.typed and p.email_tone != "polished":
            out.append(f"- {p.typed} short ones you clearly typed yourself count extra and are preferred as examples.")
        if p.channels.get("whatsapp"):
            out.append(f"- Also {p.channels['whatsapp']} of your WhatsApp messages, which count double for tone.")
    if p.phrases:
        out.append("- Phrases you use: " + ", ".join(f"\"{x}\"" for x in p.phrases[:6]) + ".")
    if p.allowed_ai_isms:
        out.append("- AI phrases you've allowed: " + ", ".join(f"\"{x}\"" for x in p.allowed_ai_isms) + ".")
    if p.never:
        out.append("- You never write: " + ", ".join(f"\"{x}\"" for x in p.never) + ".")
    if p.replacements:
        out.append("- Your swaps: " + ", ".join(f"\"{a}\" → \"{b}\"" for a, b in p.replacements.items()) + ".")
    if p.rules:
        out.append("- Your rules: " + "  ".join(f"{i}. {r}" for i, r in enumerate(p.rules, 1)))
    if p.feedback:
        top = sorted(p.feedback.items(), key=lambda kv: -kv[1])[:5]
        out.append("- Learned from your edits: " + ", ".join(f"{k} ({v}×)" for k, v in top) + ".")
    if p.email_tone == "polished":
        out.append("Robin always removes the worst AI clichés (\"I hope this email finds you well\", \"I am writing to\", "
                   "\"Thank you for your time and consideration\"…); polished words like \"Additionally\" are fine.")
    else:
        out.append("Robin always removes AI-sounding phrases (\"I am writing to\", \"Additionally\", \"delve\"…), even "
                   "ones in your sent mail, unless you allow one yourself (robin style → allow 'Additionally').")
    return "\n".join(out)
