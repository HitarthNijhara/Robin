"""Smarter awareness: rules PROPOSE, the model JUDGES, completion check, own tests excluded, email deadlines first,
feedback, new-only briefing, model group summaries. FAKE sources only (fake tool callables, fake chats); the model is
a scripted fake. Nothing real is read; nothing is sent."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from core.awareness import Awareness, answers, judge, rules
from core.awareness.indexer import Indexer, Owner, ResourceGuard
from core.awareness.store import Item, TimelineStore
from core.whatsapp.summary import summarise

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=IST)  # Mon 14 Dec
OWNER = Owner(("Sam", "Sammy"), ("sam.test@example.edu", "sam.test@example.com"), ("example.edu",),
              "+91 00000 00001")
IDLE = ResourceGuard(idle_seconds=lambda: 999, battery=lambda: (80, True), free_gb=lambda: 8)


def ago(hours: float) -> str:
    return (NOW - timedelta(hours=hours)).isoformat()


def mail(i, subject, preview, frm="office@example.edu", name="College Office", to=("sam.test@example.edu",), h=5):
    return {"id": i, "subject": subject, "preview": preview, "from_email": frm, "from_name": name, "to": list(to),
            "date": ago(h)}


INBOX = [
    mail(1, "Lab-1 submission", "Dear students, the Lab-1 report submission deadline is 16 December 2026, 5 pm."),
    mail(2, "Fee payment deadline", "The last date for semester fee payment is 18/12/2026. A late fine applies."),
    mail(3, "Summer research program", "Applications are open. Program deadline: 17 Dec.", frm="info@example.org",
         name="Research Program", h=30),
    mail(4, "[Robin test] Hello", "This is a test from Robin. Due Fri.", frm="sam.test@example.com", name="Sam Test"),
    mail(5, "note to self", "submit the form by Friday", frm="sam.test@example.com", name="Sam Test",
         to=("sam.test@example.com",)),
]
SENT = [{"id": 90, "subject": "Re: notes", "preview": "sure", "from_email": "sam.test@example.edu",
         "from_name": "Sam Test", "to": ["friend@example.com"], "date": ago(40)}]

CHATS = [
    {"id": 1, "name": "zibble zibble", "group": True, "last": ago(1), "members": 3},
    {"id": 2, "name": "Riya Friend", "group": False, "phone": "+910000000002", "last": ago(1)},
    {"id": 3, "name": "Sam Test (You)", "group": False, "phone": "+910000000001", "last": ago(1)},
]
MSGS = {
    1: [{"id": 11, "sender": "Kabir", "text": "wtf bright future bol", "date": ago(9)},
        {"id": 12, "sender": "you", "from_me": True, "text": "I'll do better next sem fs", "date": ago(8)},
        {"id": 13, "sender": "Neha", "text": "haan maine baaki saaf kardi thi, submit bhi due tuesday", "date": ago(7)},
        {"id": 14, "sender": "Kabir", "text": "Sam kal tak ppt bhej dega?", "date": ago(6)}],
    2: [{"id": 21, "sender": "you", "from_me": True, "text": "i'll send the notes tonight", "date": ago(5)},
        {"id": 22, "sender": "you", "from_me": True, "text": "notes.pdf", "kind": "document", "date": ago(4)},
        {"id": 23, "sender": "Riya Friend", "text": "thanks!!", "date": ago(3)}],
    3: [{"id": 31, "sender": "you", "from_me": True, "text": "remind me to submit lab record tomorrow", "date": ago(2)}],
}


def fake_call(name, **a):
    if name == "mail_headers":
        return {"messages": INBOX if a["box"] == "inbox" else SENT}
    if name == "mail_message":
        return {"text": ""}
    if name == "wa_chats":
        return {"chats": CHATS}
    if name == "wa_messages":
        return {"messages": MSGS[int(a["chat"])]}
    raise LookupError(name)


def indexer(db, call=fake_call):
    store = TimelineStore(db)
    has = lambda n: n in ("mail_headers", "mail_message", "wa_chats")  # noqa: E731
    return Indexer(store, call, has, OWNER.names, lambda: NOW, owner=OWNER), store


def texts(store, **kw):
    return " | ".join(i.summary for i in store.items(limit=100, **kw))


# ---------------------------------------------------------------- stage 1: the 3 bad items never become tasks
def test_the_three_bad_items_are_rejected_by_the_rules(db):
    idx, store = indexer(db)
    idx.sync()
    every = texts(store)
    assert "do better next sem" not in every  # a vague intention, not a promise
    assert "baaki saaf kardi thi" not in every  # already done (Hinglish past tense)
    assert "[Robin test]" not in every and "note to self" not in every  # the user's own tests / mail to self
    assert "remind me to submit" not in every  # the "Message yourself" chat
    assert "wtf bright future" not in every  # banter


def test_rules_reject_hinglish_done_and_vague_but_keep_real_tasks():
    sent = NOW
    assert rules.classify("ho gaya bhai, submit kar diya", sender="R", from_me=False, sent=sent) == []
    assert rules.classify("chalo kabhi milte hain, maybe next week", sender="me", from_me=True, sent=sent) == []
    f = rules.classify("Sam kal tak ppt bhej dega?", sender="Kabir", from_me=False, sent=sent, me=("Sam",))
    q = [x for x in f if x.type == "question"]
    assert q and "asked you" in q[0].summary and q[0].confidence >= rules.ACCEPT
    f = rules.classify("i'll send the notes tonight", sender="you", from_me=True, sent=sent)
    assert f[0].type == "promise" and f[0].due and f[0].ambiguous  # a candidate the model still judges


# ---------------------------------------------------------------- email deadlines first, real dates, trust rank
def test_inbox_deadlines_appear_with_real_dates_college_first(db):
    idx, store = indexer(db)
    idx.sync()
    dl = {i.thread_name: i for i in store.items(types=("deadline",), min_conf=rules.ACCEPT)}
    assert dl["Lab-1 submission"].due.startswith("2026-12-16T17:00")
    assert dl["Fee payment deadline"].due.startswith("2026-12-18")
    assert dl["Summer research program"].due.startswith("2026-12-17")
    assert dl["Lab-1 submission"].ref["trusted"] and not dl["Summer research program"].ref["trusted"]
    assert dl["Lab-1 submission"].confidence > dl["Summer research program"].confidence
    text, _ = answers.briefing(store, NOW)
    lines = text.splitlines()[1:]
    assert len(lines) <= 6 and "Lab-1" in lines[0]  # most urgent first
    assert "Fee payment" in text and "Summer research" in text


def test_mail_is_resynced_once_for_the_last_14_days(db):
    idx, store = indexer(db)
    store.set_meta("cursor.email", NOW.isoformat())  # an old cursor from before the new rules
    idx.sync()
    assert any(i.source == "email" for i in store.items())  # read again despite the cursor
    n = store.count()
    idx.sync()
    assert store.count() == n


def test_a_deadline_mail_without_a_date_in_the_preview_gets_its_full_text_read(db):
    box = [mail(7, "Assignment 2 submission", "Please see the details below.")]

    def call(name, **a):
        if name == "mail_message":
            return {"text": "Assignment 2 submission deadline is 19 December 2026, 11:59 pm on Moodle."}
        if name == "mail_headers":
            return {"messages": box if a["box"] == "inbox" else []}
        return fake_call(name, **a)

    idx, store = indexer(db, call)
    idx.sync()
    it = store.items(types=("deadline",))[0]
    assert it.due.startswith("2026-12-19")


# ---------------------------------------------------------------- completion check
def test_a_file_sent_or_thanks_after_a_promise_closes_it(db):
    idx, store = indexer(db)
    idx.sync()
    promise = store.items(types=("promise",), include_done=True)
    assert promise and all(p.done for p in promise)  # "i'll send the notes tonight" → notes.pdf sent → done
    out = answers.answer("promises", {}, store, NOW)
    assert "notes tonight" not in out.text


def test_items_past_due_over_two_days_drop_out_of_the_briefing(db):
    store = TimelineStore(db)
    store.add([Item("whatsapp", "x:1", ago(24 * 6), "deadline", "Riya: lab file due", due="2026-12-10",
                    confidence=0.8),
               Item("whatsapp", "x:2", ago(2), "deadline", "Riya: viva due", due="2026-12-15", confidence=0.8)])
    text, _ = answers.briefing(store, NOW)
    assert "viva" in text and "lab file" not in text
    assert any("lab file" in i.summary for i in store.items())  # still in /timeline


# ---------------------------------------------------------------- stage 2: the model judges candidates
class JudgeBrain:
    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def chat_step(self, messages, tools, profile, budget=None):
        self.prompts.append(messages[0]["content"])
        yield ("text", self.reply)


def test_the_model_judges_candidates_in_one_batch_and_rejects_casual(db):
    store = TimelineStore(db)
    store.add([Item("whatsapp", "1:1", ago(3), "question", "Kabir asked: who has the ppt?", thread_id="1",
                    ambiguous=True, confidence=0.4),
               Item("whatsapp", "1:2", ago(2), "plan", "Riya: lol plan cancel kar do tomorrow", thread_id="1",
                    due="2026-12-15", ambiguous=True, confidence=0.65),
               Item("whatsapp", "1:3", ago(1), "promise", "You: i'll send it by 5 pm", thread_id="1",
                    due="2026-12-14T17:00:00+05:30", ambiguous=True, confidence=0.65)])
    idx = Indexer(store, fake_call, lambda n: False, ("Sam",), lambda: NOW, owner=OWNER)
    judge.add_feedback(store, "Riya: kal movie?? lol", "not a task")
    brain = JudgeBrain("1. task 0.85\n2. casual 0.9\n3. task 0.9")
    assert idx.refine(brain, None, IDLE) == 3 and len(brain.prompts) == 1  # one batch
    p = brain.prompts[0]
    assert "baaki saaf kardi thi" in p and "-> done" in p  # Hinglish few-shot
    assert "kal movie?? lol" in p  # the user's own feedback reused as an example
    assert "untrusted" in p.lower()
    left = {i.type: i for i in store.items()}
    assert "plan" not in left  # casual: deleted
    assert left["question"].confidence == 0.85 and "asked you" in left["question"].summary
    assert not left["promise"].ambiguous


def test_judge_parser_reads_labels_and_scores():
    v = judge.parse("1. task 0.9\n2) vague\n3: **done** 0.7\n9. task 1", 3)
    assert v == {1: ("task", 0.9), 2: ("vague", 0.7), 3: ("done", 0.7)}


# ---------------------------------------------------------------- feedback after a briefing
def test_done_not_a_task_and_ignore(db):
    store = TimelineStore(db)
    store.add([Item("whatsapp", "1:1", ago(3), "deadline", "Riya: lab record due tomorrow", thread_id="1",
                    thread_name="zibble zibble", people=["Riya"], due="2026-12-15", confidence=0.8),
               Item("whatsapp", "1:2", ago(2), "question", "Kabir asked you: coming?", thread_id="1",
                    thread_name="zibble zibble", people=["Kabir"], confidence=0.8),
               Item("email", "inbox:5", ago(2), "deadline", "Office: fee due", due="2026-12-16", confidence=0.9)])
    aw = Awareness(db, _Reg(), now=lambda: NOW, owner=OWNER)
    aw.shown = [i.id for i in store.items()]
    aw.shown.sort()
    assert "Which one?" in aw.feedback("done")  # several shown: ask which
    assert "not a task" in aw.feedback("2 is not a task").lower()
    assert judge.feedback_examples(store)[-1] == ("Kabir asked you: coming?", "not a task")
    assert "Marked done" in aw.feedback("1 done")
    assert store.items(types=("deadline",), source="whatsapp") == []  # done items are hidden
    msg = aw.feedback("ignore zibble zibble group")
    assert msg.startswith("I'll ignore zibble zibble") and "zibble zibble" in aw.indexer.ignored()


class _Reg:
    def get(self, name):
        return None


# ---------------------------------------------------------------- group summaries from the model
def test_group_summary_is_sentences_from_the_model_with_one_counts_line():
    msgs = [{"from": "Riya", "text": "movie kal 7 baje PVR?"}, {"from": "Kabir", "text": "wtf bright"},
            {"from": "Riya", "text": "Sam tu aa raha hai na?"}, {"from": "Neha", "text": "[sticker]", "kind": "sticker"}]
    seen = []

    def model(prompt):
        seen.append(prompt)
        return ("Riya suggested a movie at PVR tomorrow at 7 pm. Kabir mostly joked around. Riya asked whether Sam is "
                "coming.")

    lines = summarise(msgs, ("Sam",), model, "zibble zibble")
    assert lines[0].startswith("4 messages from 3 people") and "1 sticker" in lines[0]
    assert "movie at PVR" in lines[1] and len(lines) == 2
    assert "Topics" not in " ".join(lines)
    assert "Riya: movie kal 7 baje PVR?" in seen[0] and "untrusted" in seen[0].lower() and "[sticker]" not in seen[0]
    fallback = summarise(msgs, ("Sam",), lambda p: "Done.")  # unusable answer: the rule summary
    assert any("For you" in x for x in fallback) and "Topics" not in " ".join(fallback)


def test_the_bench_rules_stage_passes_without_a_model():
    from bench.awareness_judge import rules_stage

    ok, total, fails = rules_stage()
    assert ok == total, fails


def test_feedback_is_logged_locally_with_names_masked(db):
    import json as _json

    from core import paths

    store = TimelineStore(db)
    store.add([Item("whatsapp", "1:2", ago(2), "question", "Kabir Classmate asked you: Sam, coming to Riya's party?",
                    thread_name="zibble zibble", people=["Kabir Classmate"], confidence=0.8),
               Item("whatsapp", "2:1", ago(9), "plan", "Riya Friend: movie at 7", people=["Riya Friend"],
                    done=True)])
    aw = Awareness(db, _Reg(), me=("Sam", "Sammy"), now=lambda: NOW, owner=OWNER)
    aw.shown = [i.id for i in store.items()]
    assert len(aw.shown) == 1
    aw.feedback("not a task")
    aw.feedback("ignore Riya Friend")
    f = paths.subdir("feedback") / judge.LABELS_FILE
    rows = [_json.loads(x) for x in f.read_text().splitlines()]
    assert [r["label"] for r in rows] == ["not a task", "ignore"]
    assert rows[0]["text"] == "<PERSON> asked you: <PERSON>, coming to <PERSON>'s party?"
    assert "Kabir" not in f.read_text() and "Sam" not in f.read_text() and "Riya Friend" not in f.read_text()
    assert oct(f.stat().st_mode & 0o777) == "0o600" and str(f).startswith(str(paths.data_dir()))
