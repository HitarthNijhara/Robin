"""Which language a chat message is in: English, Hinglish (Hindi in Latin letters, usually mixed with English) or
Hindi (Devanagari). Pure Python, no model: a short word list of very common Hindi words written in Latin letters."""

import re

# common Hindi words in Latin letters (only unambiguous ones: "main"/"to"/"me" are English too)
HINDI_LATIN = set("""
hai hain ho hu hoon tha thi kya kyu kyun nahi nhi nahin haan han yaar bhai bhaiya didi kal aaj parso abhi baje
kar karo karna karenge kiya kiye raha rahi rahe hoga hogi chal chalo chalein chalte bhej bhejo bhejna bhejti bhejta
dena dedo dekh dekho dekha mujhe tujhe tumhe humein hum tum aap apna apni mera meri tera teri uska uski unka
kaise kaisa kaisi kab kahan kidhar idhar udhar yahan wahan theek thik accha acha achha sahi pata matlab samjha
bas sab kuch koi wala wali wale gaya gayi gaye liya liye diya diye hua hui hue beta mumma papa khana kha
khaya pani ghar jaldi baad pehle phir fir bohot bahut zyada thoda kitna kitne lekin isliye kyunki agar toh bhi
aur mein se ko ka ki ke pe par nai naa ji jee chahiye milte milenge aaja aajao jao jana aana gaana
""".split())
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_WORD = re.compile(r"[a-zA-Z']+")


def language_of(text: str) -> str:
    """'english' / 'hinglish' / 'hindi' ('' if there are no words)."""
    t = text or ""
    if _DEVANAGARI.search(t):
        latin = _WORD.findall(t)
        return "hinglish" if len(latin) >= 3 else "hindi"
    words = [w.lower() for w in _WORD.findall(t)]
    if not words:
        return ""
    hindi = sum(1 for w in words if w in HINDI_LATIN)
    return "hinglish" if hindi >= 1 and (hindi >= 2 or len(words) <= 4) else "english"


def language_mix(texts: list[str]) -> dict[str, float]:
    """Shares of English / Hinglish / Hindi among the messages that have words (0-1, summing to 1)."""
    langs = [x for x in (language_of(t) for t in texts) if x]
    if not langs:
        return {}
    return {k: round(langs.count(k) / len(langs), 2) for k in ("english", "hinglish", "hindi")}


def describe_mix(mix: dict[str, float]) -> str:
    if not mix:
        return "not enough text to tell"
    parts = sorted(mix.items(), key=lambda kv: -kv[1])
    return ", ".join(f"{k.capitalize() if k != 'hinglish' else 'Hinglish'} {v:.0%}" for k, v in parts)
