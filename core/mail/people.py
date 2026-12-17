"""Who is writing: professor / TA / admin / club / friend / other, from the email domain, the signature, the
display name and people Robin already knows. Stored in the shared `person` table (role, email, data JSON), so
"my C programming professor" can be found later.

Roles are inferred SILENTLY (no "Right?" prompt) and kept with a confidence and a source. Sources are ranked:
mail guess (1) < the user's fix in /people or in the moment (2) < Moodle (3, Step 7: Teacher = professor,
Non-editing teacher = TA). A higher-trust source overwrites a lower one, never the other way round. Robin asks in the
moment only when it matters: drafting to someone whose role is uncertain when that changes the tone.
"""

import json
import re

from core.mail.text import domain

CATEGORIES = ("professor", "TA", "admin", "club", "friend", "family", "other")
PERSONAL_DOMAINS = ("gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "yahoo.co.in",
                    "icloud.com", "me.com", "proton.me", "protonmail.com", "rediffmail.com")
_AUTOMATED = re.compile(r"\b(?:no-?reply|do-?not-?reply|notifications?|digest|newsletter|mailer|alerts?|updates?|"
                        r"marketing|news|support|security|bounce)\b", re.I)
_ADMIN = re.compile(r"\b(?:office|registrar|academics?|academic section|admin(?:istration)?|accounts?|exam(?:ination)?s?|"
                    r"dean|hostel|warden|library|placement|admissions?|section|helpdesk|help desk|it desk|it team|"
                    r"fees?|scholarship|controller|director|principal)\b", re.I)
_CLUB = re.compile(r"\b(?:club|society|council|committee|fest|chapter|association|cell|team|core)\b", re.I)
_PROF_SIG = re.compile(r"\b(?:(?:assistant|associate|adjunct|visiting|full)\s+)?professor\b|\basst\.?\s*prof\b|"
                       r"\bfaculty\b|\bhead of (?:the )?department\b|\bhod\b|\blecturer\b|\binstructor\b", re.I)
_TA_SIG = re.compile(r"(?i:\bteaching assistant\b)|\bTA\b(?:\s*(?:for|,|-)|$)|(?i:\b(?:phd|research) scholar\b)|"
                     r"(?i:\btutor\b)", re.M)
_PROF_NAME = re.compile(r"^\s*(?:prof(?:essor)?\.?|dr\.?)\s", re.I)
_COURSE = re.compile(r"\b([A-Z]{2,4}\s?-?\d{3}[A-Z]?)\b")
_COURSE_NAME = re.compile(r"([A-Z][\w+#]*(?: [A-Z][\w+#]*){0,3}) \(([A-Z]{2,4}\s?-?\d{3}[A-Z]?)\)")
ROLE_WORDS = {
    "professor": r"\bprof(?:essor)?s?\b|\bfaculty\b|\bteachers?\b|\binstructors?\b|\bsir\b|\bma'?am\b",
    "TA": r"\bTAs?\b|\bteaching assistants?\b",
    "admin": r"\badmin\b|\boffice\b|\bregistrar\b|\bexam cell\b|\bacademic section\b",
    "club": r"\bclubs?\b|\bsociety\b|\bcommittee\b",
    "friend": r"\bfriends?\b",
}


def norm_category(text: str) -> str:
    """'professors' → 'professor', 'tas' → 'TA', 'office' → 'admin' ('' if it isn't a category)."""
    t = (text or "").strip().lower().rstrip(".")
    if t in ("ta", "tas", "teaching assistant", "teaching assistants"):
        return "TA"
    if t.endswith("s") and t[:-1] in ("professor", "prof", "friend", "club", "teacher", "admin"):
        t = t[:-1]
    if t in ("prof", "professor", "teacher", "faculty", "instructor"):
        return "professor"
    if t in ("admin", "office", "administration", "offices"):
        return "admin"
    return t if t in CATEGORIES else ""


# how sure each kind of evidence makes a guess (shown in /people; < UNCERTAIN = ask when drafting, if it matters)
CONFIDENCE = {"you told me": 1.0, "moodle": 1.0, "signature": 0.9, "title in the name": 0.8, "automated sender": 0.8,
              "office name": 0.7, "address": 0.6, "college address + course mail": 0.6, "club name": 0.6,
              "you've written to them": 0.5, "personal address you haven't written to": 0.3, "no clue": 0.2}
UNCERTAIN = 0.5
TRUST = {"mail": 1, "whatsapp": 1, "user": 2, "moodle": 3}  # WhatsApp is a guess, like mail
_FAMILY = re.compile(r"\b(?:mom|mum|mumma|mummy|maa|ma|mother|dad|daddy|papa|father|bhai|bhaiya|didi|sister|"
                     r"brother|nani|nana|dadi|dada|chacha|chachi|mama|mami|uncle|aunty|aunt)\b", re.I)
_PROF_CONTACT = re.compile(r"\b(?:prof(?:essor)?|sir|ma'?am|mam|dr\.?|hod)\b", re.I)
# Step 7: Moodle course roles → Robin's (display names and shortnames)
MOODLE_ROLES = {"teacher": "professor", "editingteacher": "professor", "editing teacher": "professor",
                "non-editing teacher": "TA", "noneditingteacher": "TA", "non editing teacher": "TA",
                "manager": "admin", "course creator": "admin", "coursecreator": "admin"}
_ACADEMIC = re.compile(r"\b(?:course|assignments?|lectures?|lab(?:s| reports?| records?)?|quiz(?:zes)?|exams?|"
                       r"mid-?sem|end-?sem|syllabus|tutorials?|submissions?|submit|grades?|marks|attendance|viva|"
                       r"class(?:es)?|semester|moodle)\b|\b[A-Z]{2,4}\s?-?\d{3}[A-Z]?\b", re.I)


def moodle_role(name: str) -> str:
    """Moodle's role name → Robin's category ('' for students and anything else)."""
    return MOODLE_ROLES.get((name or "").strip().lower(), "")


def categorise(name: str, email: str, sig: str = "", *, college_domains: tuple[str, ...] = (),
               contacted: bool = False, known_role: str = "", text: str = "") -> tuple[str, str]:
    """(category, why). Never needs the network or a model. `text` = subject + body of their email."""
    if known_role in CATEGORIES:
        return known_role, "you told me"
    local = email.split("@")[0].replace(".", " ").replace("_", " ")
    dom = domain(email)
    college = bool(dom) and any(dom == d or dom.endswith("." + d) for d in college_domains)
    who = f"{name} {local}"
    if _PROF_SIG.search(sig or ""):
        return "professor", "signature"
    if _TA_SIG.search(sig or "") or re.search(r"\bta\b", local, re.I):
        return "TA", "signature" if sig else "address"
    if _PROF_NAME.match(name or "") and (college or not college_domains or contacted):
        return "professor", "title in the name"
    if _AUTOMATED.search(who):
        return "other", "automated sender"
    if _ADMIN.search(who) or _ADMIN.search(sig or ""):
        return "admin", "office name"
    if _CLUB.search(who):
        return "club", "club name"
    if college and _ACADEMIC.search(text or ""):  # a person on the college domain writing about courses
        return ("TA", "college address + course mail") if re.search(r"\bta\b", local, re.I) else \
            ("professor", "college address + course mail")
    if contacted:
        return "friend", "you've written to them"
    if dom in PERSONAL_DOMAINS and len((name or "").split()) >= 1 and not college:
        return "other", "personal address you haven't written to"
    return "other", "no clue"


def topics_from(subject: str, body: str = "") -> list[str]:
    text = f"{subject}\n{body[:1500]}"
    out = []
    for name, code in _COURSE_NAME.findall(text):
        out += [name.lower(), code.replace(" ", "").lower()]
    out += [c.replace(" ", "").lower() for c in _COURSE.findall(text)]
    return list(dict.fromkeys(out))[:8]


class PeopleBook:
    """The shared `person` table, as used by email."""

    def __init__(self, db, college_domains: tuple[str, ...] = ()):
        self.db = db
        self.conn = db.conn
        self.college_domains = tuple(d.lower() for d in college_domains)

    @staticmethod
    def _data(row) -> dict:
        try:
            return json.loads(row["data"] or "{}")
        except (ValueError, TypeError):
            return {}

    def by_email(self, email: str):
        if not email:
            return None
        return self.conn.execute("SELECT * FROM person WHERE lower(email) = lower(?) ORDER BY id LIMIT 1",
                                 (email,)).fetchone()

    def observe(self, name: str, email: str, sig: str = "", subject: str = "", body: str = "",
                contacted: bool = False) -> dict:
        """Categorise a sender silently and remember them. Returns {"category", "why", "confidence", "id"}.
        A role from the user or Moodle is never replaced by a mail guess; a weaker mail guess never replaces a
        stronger one."""
        row = self.by_email(email)
        data = self._data(row) if row else {}
        source = data.get("role_source") or ("user" if data.get("confirmed") else "mail")
        topics = list(dict.fromkeys((data.get("topics") or []) + topics_from(subject, body)))[:12]
        if row is not None and TRUST.get(source, 1) > TRUST["mail"]:
            cat, why, conf = row["role"], data.get("why", source), 1.0
        else:
            cat, why = categorise(name, email, sig, college_domains=self.college_domains, contacted=contacted,
                                  text=f"{subject}\n{body[:1500]}")
            conf = CONFIDENCE.get(why, 0.2)
            if row is not None and row["role"] in CATEGORIES and float(data.get("confidence", 0)) > conf:
                cat, why, conf = row["role"], data.get("why", why), float(data.get("confidence", 0))
        data.update({"why": why, "topics": topics, "confidence": round(conf, 2), "role_source": source,
                     "source": data.get("source") or "mail"})
        with self.conn:
            if row is None:
                cur = self.conn.execute("INSERT INTO person (name, role, email, data, source) VALUES (?, ?, ?, ?, ?)",
                                        (name or email, cat, email.lower(), json.dumps(data), "mail"))
                pid = cur.lastrowid
            else:
                pid = row["id"]
                self.conn.execute("UPDATE person SET role = ?, name = COALESCE(NULLIF(?, ''), name), data = ?, "
                                  "updated_at = datetime('now','localtime') WHERE id = ?",
                                  (cat, name if source == "mail" else "", json.dumps(data), pid))
        return {"category": cat, "why": why, "confidence": conf, "id": pid}

    def _update_data(self, pid: int, **changes) -> None:
        row = self.conn.execute("SELECT * FROM person WHERE id = ?", (pid,)).fetchone()
        if row is None:
            return
        d = self._data(row)
        d.update(changes)
        with self.conn:
            self.conn.execute("UPDATE person SET data = ?, updated_at = datetime('now','localtime') WHERE id = ?",
                              (json.dumps(d), pid))

    def set_role(self, email: str, role: str, *, source: str = "user", name: str = "") -> bool:
        """Set someone's role from a trusted source ('user' or 'moodle'). Returns False if a higher-trust source
        already set it (Moodle beats the user's fix, which beats a mail guess)."""
        cat = norm_category(role) or role
        if cat not in CATEGORIES or not email:
            return False
        row = self.by_email(email)
        if row is None:
            data = {"why": source, "topics": [], "confidence": 1.0, "role_source": source, "source": source}
            with self.conn:
                self.conn.execute("INSERT INTO person (name, role, email, data, source) VALUES (?, ?, ?, ?, ?)",
                                  (name or email, cat, email.lower(), json.dumps(data), source))
            return True
        d = self._data(row)
        current = d.get("role_source") or ("user" if d.get("confirmed") else "mail")
        if TRUST.get(source, 1) < TRUST.get(current, 1):
            return False
        with self.conn:
            self.conn.execute("UPDATE person SET role = ?, name = COALESCE(NULLIF(?, ''), name) WHERE id = ?",
                              (cat, name, row["id"]))
        self._update_data(row["id"], why="you told me" if source == "user" else source, confidence=1.0,
                          role_source=source, confirmed=source == "user" or d.get("confirmed", False))
        return True

    def confirm(self, pid: int, category: str | None = None) -> None:
        """/people <n> <role>: the user's fix (source 'user')."""
        row = self.conn.execute("SELECT * FROM person WHERE id = ?", (pid,)).fetchone()
        if row is not None:
            self.set_role(row["email"], category or row["role"], source="user")

    def moodle_sync(self, participants: list[dict]) -> int:
        """Step 7: [{"name", "email", "role": Moodle role name}] → real roles, highest trust. Returns how many were
        set (students and unknown roles are skipped)."""
        n = 0
        for p in participants:
            cat = moodle_role(p.get("role", ""))
            if cat and self.set_role(p.get("email", ""), cat, source="moodle", name=p.get("name", "")):
                n += 1
        return n

    def uncertain(self, email: str) -> bool:
        """Only a weak mail guess: worth asking when drafting, if the role changes the tone."""
        row = self.by_email(email)
        if row is None:
            return True
        d = self._data(row)
        return (d.get("role_source") or "mail") == "mail" and float(d.get("confidence", 0)) < UNCERTAIN

    def by_phone(self, phone: str):
        d = "".join(ch for ch in phone or "" if ch.isdigit())
        if len(d) < 7:
            return None
        for r in self.conn.execute("SELECT * FROM person WHERE phone IS NOT NULL AND phone != ''").fetchall():
            if "".join(ch for ch in r["phone"] if ch.isdigit())[-10:] == d[-10:]:
                return r
        return None

    def observe_contact(self, name: str, phone: str, *, chatted: bool = False) -> dict:
        """A WhatsApp contact (name + number), guessed silently: family words → family, prof/sir/ma'am → professor,
        someone the user chats with → friend, else contact. Below the user's own fix and Moodle; a stronger guess or
        an email row with the same name keeps its role."""
        row = self.by_phone(phone)
        data = self._data(row) if row else {}
        source = data.get("role_source") or "whatsapp"
        if row is not None and TRUST.get(source, 1) > TRUST["whatsapp"]:
            return {"category": row["role"], "confidence": 1.0, "id": row["id"]}
        same = self.conn.execute("SELECT * FROM person WHERE lower(name) = lower(?) AND email IS NOT NULL AND "
                                 "email != '' LIMIT 1", (name,)).fetchone() if name else None
        if same is not None:  # the same person from email: share their role
            cat, why, conf = same["role"], "same name as an email contact", 0.5
        elif _FAMILY.search(name or ""):
            cat, why, conf = "family", "family word in the contact name", 0.7
        elif _PROF_CONTACT.search(name or ""):
            cat, why, conf = "professor", "title in the contact name", 0.6
        elif chatted:
            cat, why, conf = "friend", "you chat with them", 0.4
        else:
            cat, why, conf = "other", "no clue", 0.2
        if row is not None and float(data.get("confidence", 0)) > conf:
            return {"category": row["role"], "confidence": float(data["confidence"]), "id": row["id"]}
        data.update({"why": why, "confidence": conf, "role_source": "whatsapp", "source": data.get("source") or
                     "whatsapp", "topics": data.get("topics", [])})
        with self.conn:
            if row is None:
                cur = self.conn.execute("INSERT INTO person (name, role, phone, data, source) VALUES (?, ?, ?, ?, ?)",
                                        (name or phone, cat, phone, json.dumps(data), "whatsapp"))
                pid = cur.lastrowid
            else:
                pid = row["id"]
                self.conn.execute("UPDATE person SET role = ?, name = COALESCE(NULLIF(?, ''), name), data = ? "
                                  "WHERE id = ?", (cat, name, json.dumps(data), pid))
        return {"category": cat, "confidence": conf, "id": pid}

    def everyone(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM person WHERE email IS NOT NULL AND email != '' ORDER BY role, name")
        out = []
        for r in rows:
            d = self._data(r)
            source = d.get("role_source") or ("user" if d.get("confirmed") else "mail")
            out.append({"id": r["id"], "name": r["name"], "email": r["email"], "category": r["role"],
                        "confirmed": source in ("user", "moodle"), "source": source,
                        "confidence": float(d.get("confidence", 1.0 if source != "mail" else 0.2)),
                        "why": d.get("why", ""), "topics": d.get("topics", [])})
        return out

    def resolve(self, text: str) -> dict | None:
        """'Prof Placeholder', 'my C programming professor', 'the TA', 'alex' → the best person with an email."""
        t = (text or "").lower()
        want_role = next((r for r, rx in ROLE_WORDS.items() if re.search(rx, text or "", re.I)), "")
        words = {w for w in re.findall(r"[a-z0-9+#]+", t) if len(w) > 1} - {
            "my", "the", "prof", "professor", "dr", "sir", "maam", "ma", "am", "ta", "tas", "teacher", "to", "for",
            "email", "mail", "office", "club", "friend", "of", "in", "from", "our"}
        best, best_score = None, 0.0
        for p in self.everyone():
            name_words = set(re.findall(r"[a-z0-9]+", p["name"].lower())) | set(
                re.findall(r"[a-z0-9]+", p["email"].split("@")[0].lower()))
            topic_text = " ".join(p["topics"])
            topic_words = set(re.findall(r"[a-z0-9+#]+", topic_text))
            score = 2.0 * len(words & name_words) + 1.5 * len(words & topic_words)
            if want_role and p["category"] == want_role:
                score += 1.0
            elif want_role and score:
                score -= 0.5
            if p["confirmed"]:
                score += 0.2
            if score > best_score:
                best, best_score = p, score
        if best is None or best_score < 1.0 or (not words and not want_role):
            return None
        if not words and want_role:  # "the TA": only if exactly one person has that role
            same = [p for p in self.everyone() if p["category"] == want_role]
            return same[0] if len(same) == 1 else None
        return best
