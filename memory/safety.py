"""What memory must never keep: passwords, PINs, OTPs, card/bank/ID numbers, tokens and keys.

`refuse_reason(text)` says why a text can't be stored (plain words for the user), or None if it's fine.
Phone numbers and ordinary dates/numbers are fine.
"""

import re

from core.security.redact import find_secrets

_SECRET_WORD = (r"pass(?:word|wd|code|phrase)|pin(?: code| number)?|otp|one[- ]time (?:code|password)|cvv|cvc|"
                r"(?:verification|security|2fa|login|access|recovery|backup) code|api key|secret key|private key|"
                r"token|seed phrase|recovery phrase|upi pin|net ?banking")
# "my password is X", "otp: 482913", "the pin = 1234"
_SECRET_VALUE = re.compile(rf"\b(?:{_SECRET_WORD})\b\s*(?:is|was|:|=)\s*\S{{3,}}", re.I)
_SECRET_NEAR_DIGITS = re.compile(rf"\b(?:{_SECRET_WORD})\b.{{0,25}}\b\d{{4,8}}\b|\b\d{{4,8}}\b.{{0,25}}\b(?:otp|pin|cvv)\b",
                                 re.I)
_ID_WORDS = re.compile(r"\b(?:account (?:number|no\.?)|a/c|acct|ifsc|aadhaa?r|pan (?:card|number|no\.?)|passport|"
                       r"driving licen[cs]e|licen[cs]e number|ssn|social security|card number|debit card|credit card)\b",
                       re.I)
_IFSC = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")
_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_DIGIT_RUN = re.compile(r"(?<![\d+])(?:\d[ -]?){11,18}\d(?!\d)")  # 12-19 digits: card, Aadhaar, account


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def refuse_reason(text: str) -> str | None:
    kinds = find_secrets(text)
    if kinds:
        return "it looks like a secret key or token"
    if _SECRET_VALUE.search(text) or _SECRET_NEAR_DIGITS.search(text):
        return "it looks like a password, PIN or one-time code"
    for m in _DIGIT_RUN.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if len(digits) >= 13 and _luhn(digits):
            return "it looks like a card number"
        return "it looks like an account or ID number"
    if _IFSC.search(text) or _PAN.search(text) or _SSN.search(text):
        return "it looks like bank or ID details"
    if _ID_WORDS.search(text) and re.search(r"\d{5,}|[A-Z0-9]{8,}", text):
        return "it looks like bank or ID details"
    return None
