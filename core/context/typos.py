"""Typo-tolerant intent (the context layer): common typos and keyboard slips are fixed BEFORE routing, so "lsit the,",
"opopen 1st", "dd Google to my intership tracker" reach the same lanes as the clean words.

Only command words are changed (never names or the content of a message): a fixed word list, a doubled start
("opopen" → "open"), one swapped pair of neighbouring letters ("lsit" → "list"), and "the," after a list verb ("list
the," → "list them"). Search terms are fixed separately against the words that are really in the user's material
(`fix_terms`), and the answer says what was searched.
"""

import difflib
import re

KNOWN = {
    "lsit": "list", "lst": "list", "lis": "list", "liat": "list", "shwo": "show", "sohw": "show", "hsow": "show",
    "opne": "open", "oepn": "open", "opn": "open", "ope": "open", "oppen": "open",
    "summrise": "summarise", "sumarise": "summarise", "summaise": "summarise", "summarsie": "summarise",
    "summarzie": "summarize", "sumarize": "summarize", "summerise": "summarise", "summerize": "summarize",
    "raed": "read", "reda": "read", "serach": "search", "seach": "search", "searh": "search",
    "dd": "add", "ad": "add", "addd": "add", "remvoe": "remove", "delte": "delete",
    "thoery": "theory", "theroy": "theory", "intership": "internship", "internhsip": "internship",
    "interhsip": "internship", "intenship": "internship", "trakcer": "tracker", "tracekr": "tracker",
    "traker": "tracker", "emial": "email", "eamil": "email", "mial": "mail", "mesage": "message",
    "messsage": "message", "mesasge": "message", "teh": "the", "fisrt": "first", "frist": "first",
    "secnd": "second", "secodn": "second", "thrid": "third", "grdes": "grades", "garde": "grade",
    "attendence": "attendance", "attendace": "attendance", "assigment": "assignment", "assignemnt": "assignment",
    "lecutre": "lecture", "lectrue": "lecture", "calender": "calendar", "remidner": "reminder",
    "whatsap": "whatsapp", "watsapp": "whatsapp", "whatapp": "whatsapp", "nxt": "next", "nex": "next",
    "moodel": "moodle", "mooodle": "moodle", "dealine": "deadline", "deadine": "deadline", "briefing": "briefing",
}
# words that start a command: a slip in the FIRST word is fixed toward these
VERBS = ("open", "list", "show", "read", "summarise", "summarize", "search", "find", "add", "remove", "delete",
         "mark", "message", "reply", "text", "make", "create", "turn", "move", "run", "next", "more", "explain")
_LIST_VERB = r"(?:list|show|read|open|summari[sz]e)"


def _swap_fix(word: str, targets) -> str | None:
    """One swapped pair of neighbours: 'lsit' → 'list' (never 'dear' → 'read')."""
    if len(word) < 4:
        return None
    for t in targets:
        if len(t) == len(word) and t != word:
            diff = [i for i in range(len(t)) if t[i] != word[i]]
            if len(diff) == 2 and diff[1] == diff[0] + 1 and word[diff[0]] == t[diff[1]] and word[diff[1]] == t[diff[0]]:
                return t
    return None


def _doubled(word: str) -> str | None:
    """'opopen' / 'ooopen' / 'lilist' → the verb (a start typed twice)."""
    for k in range(1, 4):
        rest = word[k:]
        if word[:k] == rest[:k] and rest in VERBS:
            return rest
    return None


def normalise(line: str) -> tuple[str, list[tuple[str, str]]]:
    """(the line with command typos fixed, [(typo, fix)])."""
    changes: list[tuple[str, str]] = []
    words = line.split(" ")
    for i, w in enumerate(words):
        core = re.sub(r"^\W+|\W+$", "", w)
        low = core.lower()
        if not low:
            continue
        fix = KNOWN.get(low)
        if fix is None and i == 0:
            fix = _doubled(low) or _swap_fix(low, VERBS)
        if fix is None and i == 0 and low not in VERBS and len(low) >= 5:
            close = difflib.get_close_matches(low, VERBS, n=1, cutoff=0.85)
            fix = close[0] if close else None
        if fix and fix != low:
            if low in ("ad", "dd") and i != 0:
                continue  # "ad" mid-sentence may be a real word
            words[i] = w.replace(core, fix if core.islower() else fix.capitalize() if core[0].isupper() else fix)
            changes.append((core, fix))
    out = " ".join(words)
    m = re.match(rf"(?i)^\s*({_LIST_VERB})\s+the\s*[,.!?]*\s*$", out)  # "lsit the," → "list them"
    if m:
        changes.append(("the,", "them"))
        out = f"{m.group(1)} them"
    return out, changes


def fix_terms(query: str, vocab: set[str]) -> tuple[str, bool]:
    """'game thoery' → ('game theory', True) using the words really in the user's material."""
    if not vocab:
        return query, False
    changed = False
    out = []
    for w in query.split():
        low = w.lower()
        fix = KNOWN.get(low)
        if fix is None and len(low) >= 4 and low.isalpha() and low not in vocab:
            close = difflib.get_close_matches(low, list(vocab), n=1, cutoff=0.8)
            fix = close[0] if close else None
        if fix and fix != low:
            out.append(fix)
            changed = True
        else:
            out.append(w)
    return " ".join(out), changed
