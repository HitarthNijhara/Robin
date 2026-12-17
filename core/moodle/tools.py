"""The model's way into the stored Moodle data (Steps 7 + 7.5). Read-only, from Robin's own tables and the mirror's
index (the fast lane answers the usual phrasings without the model). Every answer comes from core/moodle/answers.py,
so the numbers are the same. Six tools (merged to keep the prompt small):

    moodle_course_info   courses (no course = ALL, current + past), teachers / TA, outline
    moodle_assignments   the next deadline, or whether one is submitted
    moodle_grades        grades + feedback
    moodle_attendance    attendance (if the Moodle shares it) + classes you can miss
    moodle_search        passages from the course files WITH citations, or one file's text (to summarise / explain)
    moodle_open          open a downloaded course file in its default app (Preview for PDFs)

An empty or stale store is never explained away: the tool reads Moodle first (refresh), then answers.
"""

from datetime import datetime, timedelta

from core.tools.base import Tool, params
from core.security.untrusted import wrap_untrusted

S = {"type": "string"}
STALE = timedelta(hours=6)


def moodle_tools(db, profile_fn, now_fn, refresh=None, embedder=None, opener=None) -> list[Tool]:
    from core.moodle import answers, mirror

    def fresh() -> None:
        last = answers._meta(db, "last_sync")
        stale = not last
        if last:
            try:
                stale = now_fn() - datetime.fromisoformat(last) > STALE
            except (TypeError, ValueError):
                stale = True
        if stale and refresh is not None:
            try:
                refresh()
            except Exception:
                pass

    def run(kind: str, **a) -> dict:
        fresh()
        args = {"course": str(a.get("course") or ""), "c": str(a.get("course") or ""), "x": str(a.get("what") or ""),
                "t": str(a.get("topic") or ""), "r": str(a.get("role") or ""), "k": str(a.get("kind") or ""),
                "g": str(a.get("goal") or ""), "q": str(a.get("query") or ""), "f": str(a.get("file") or "")}
        text = answers.answer(kind, args, db, profile_fn(), now_fn(), embedder, opener)
        return {"answer": text, "note": "Answer with exactly these facts. If it says something isn't there, say so; "
                                        "never explain it with reasons that aren't written here."}

    def course_info(a: dict) -> dict:
        topic = str(a.get("topic") or "").lower()
        if not a.get("course"):
            return run("courses")
        if topic in ("staff", "ta", "professor", "teacher", "teachers") or a.get("role"):
            return run("staff", **a)
        if topic:
            return run("outline", **a)
        return run("staff", **a)

    def search(a: dict) -> dict:
        fresh()
        if a.get("file"):  # one file's text, to summarise / explain (cited by page / slide)
            doc, why = answers.file_for({"f": a["file"], "course": a.get("course") or ""}, db)
            if doc is None:
                return {"answer": why}
            body = "\n".join(f"[{u or 'text'}] {t}" for u, t in mirror.file_text(db, doc["id"]))[:7000]
            return {"file": f"{doc['title']} ({doc['course']})",
                    "text": wrap_untrusted("moodle file", body),
                    "note": "Use only this text; cite [p.N] / [slide N] labels; say plainly what isn't in it."}
        return run("search", **a)

    return [
        Tool("moodle_course_info", "The user's Moodle courses. No course = list ALL courses (current and past) with "
             "teachers. With a course (any name or nickname): who teaches it / the TA (topic='staff', role='TA'|"
             "'professor'), or what its outline says (topic = e.g. 'grading', 'attendance').",
             params({"course": S, "topic": S, "role": S}), "read", course_info, group="moodle", outside_content=True,
             tags=["courses", "course", "ta", "professor", "teacher", "outline", "syllabus", "grading", "moodle"]),
        Tool("moodle_assignments", "Moodle assignments and quizzes: the next one, or whether one is submitted. "
             "what = the assignment's name (for 'is X submitted?'); empty = the next deadline.",
             params({"what": S, "course": S}), "read",
             lambda a: run("submitted" if a.get("what") else "next", **a), group="moodle", outside_content=True,
             tags=["assignment", "assignments", "submitted", "quiz", "moodle", "deadline", "pending", "lab"]),
        Tool("moodle_attendance", "Attendance from Moodle per course (if the Moodle shares it), and how many classes "
             "can still be missed. course empty = every course.", params({"course": S}), "read",
             lambda a: run("attendance", **a), group="moodle",
             tags=["attendance", "classes", "miss", "bunk", "absent", "moodle"]),
        Tool("moodle_grades", "Grades / marks and the teacher's feedback from Moodle for a course (empty = every "
             "course).", params({"course": S}), "read", lambda a: run("grades", **a), group="moodle",
             outside_content=True, tags=["grades", "marks", "scores", "feedback", "moodle"]),
        Tool("moodle_search", "Search the user's Moodle course files (slides, PDFs, notes, pages, forum posts) and "
             "answer ONLY from them, citing file + page/slide. query = what to find; course = optional. To summarise "
             "or explain ONE file, give file (e.g. 'lecture 3', 'Lecture 3.pdf') instead of query.",
             params({"query": S, "course": S, "file": S}), "read", search, group="moodle", outside_content=True,
             tags=["slides", "lecture", "notes", "pdf", "materials", "explain", "summarise", "where", "moodle"]),
        Tool("moodle_open", "Open a downloaded Moodle course file on the Mac (Preview for PDFs). file = its name or "
             "'lecture 3'; course optional.", params({"file": S, "course": S}, ["file"]), "local",
             lambda a: run("open_file", **a), group="moodle", tags=["open", "show", "file", "pdf", "slides"]),
    ]
