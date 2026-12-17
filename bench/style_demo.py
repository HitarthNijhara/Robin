"""Style demo: 5 drafts written by the real local model with a FAKE style profile (built from the fake sent mail in
fixtures/mail), so you can judge whether they sound like a person and not like an AI. Nothing is saved or sent;
a temporary data folder is used.

    uv run python bench/style_demo.py [model]
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["ROBIN_HOME"] = tempfile.mkdtemp(prefix="robin-style-demo-")

from core.config import Settings  # noqa: E402
from core.db import DB  # noqa: E402
from core.llm import Brain  # noqa: E402
from core.mail.drafting import Drafter  # noqa: E402
from core.profile import Profile  # noqa: E402
from memory.style import aiisms, examples  # noqa: E402
from memory.style import profile as style  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TYPES = {"prof.placeholder@example.edu": "professor", "riya.friend@example.com": "friend",
         "academic.office@example.edu": "admin", "alex.ta@example.edu": "TA", "robotics.club@example.edu": "club"}
TA_EMAIL = {"from_name": "Alex Example", "category": "TA", "subject": "Lab 4 report",
            "body": "Hi Sam,\n\nCould you confirm whether you submitted the lab 4 report? I can't find it in the "
                    "folder.\n\nThanks,\nAlex Example\nTeaching Assistant, CS101"}
DEMOS = [
    ("professor extension", dict(to=["prof.placeholder@example.edu"], to_name="Prof. Placeholder", rtype="professor",
                                 about="ask for an extension on Friday's Assignment 3 because I was unwell this week")),
    ("admin request", dict(to=["academic.office@example.edu"], to_name="Academic Office", rtype="admin",
                           about="request a bonafide certificate for a scholarship application")),
    ("club message", dict(to=["robotics.club@example.edu"], to_name="Robotics Club", rtype="club",
                          about="ask if I can still join the Arduino workshop on Saturday, I missed registration")),
    ("reply to a TA", dict(to=["alex.ta@example.edu"], to_name="Alex Example", rtype="TA", kind="reply",
                           original=TA_EMAIL, subject="Re: Lab 4 report",
                           about="yes, I submitted it on Monday; it's in the shared folder as lab4_sam.pdf")),
    ("quick thank-you", dict(to=["bio.prof@example.edu"], to_name="Dr. Bio Placeholder", rtype="professor",
                             about="thank them for moving the bio lab to 3 pm so I could attend")),
]


def main(model: str | None) -> None:
    settings = Settings()
    if model:
        settings = settings.model_copy(update={"model": model})
    db = DB()
    mailbox = json.loads((ROOT / "fixtures" / "mail" / "mailbox.json").read_text())
    samples = [{"body": m["content"], "type": TYPES[m["to"][0]], "to": m["to"][0], "subject": m["subject"]}
               for m in mailbox["sent"]]
    examples.store_samples(db, samples)
    prof = style.build(samples, source="FAKE sent emails", names=("Sam Test", "Sam", "sam"))
    style.save(prof)
    print("FAKE style profile (from fixtures/mail):\n" + style.describe(prof) + "\n")
    user = Profile(full_name="Sam Test", nickname="Sammy", address="nickname", mail_signature="Sam Test")
    drafter = Drafter(Brain(settings), db, lambda: user, style.load)
    for label, kw in DEMOS:
        first: list[float] = []
        t0 = time.monotonic()
        drafter.on_text = lambda s: first or first.append(time.monotonic() - t0)
        d = drafter.compose(**kw)
        total = time.monotonic() - t0
        raw_fixed = aiisms.found(d.body)
        print(f"=== {label} → {d.to_name} ({d.rtype}) · first word {first[0] if first else total:.1f}s, "
              f"total {total:.1f}s ===")
        print(f"Subject: {d.subject}\n\n{d.body}")
        if d.quoted:
            print("\n[original quoted below]")
        print(f"(AI-isms left: {raw_fixed or 'none'})\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
