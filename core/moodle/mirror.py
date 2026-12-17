"""The Moodle mirror (Step 7.5): every course's files and texts, kept on this Mac and searchable. READ-ONLY.

1. plan(snapshot): every file in every section / folder / resource / book / assignment brief / feedback becomes a
   `document` row (source 'moodle', kind 'file'): course, section, module, file name, size, timemodified, a local
   destination moodle/files/<course>/<section>/<file>, status pending / downloaded / skipped / failed. Unchanged files
   (same timemodified + size, still on disk) are never downloaded again. Pages, labels, section summaries, assignment
   briefs, forum threads and links become kind 'text' rows (their text is already in the snapshot).
   Skipped up front: types the user excluded (video / audio / archives by default) and anything over the size limit.
2. download_step: a few files per call through the module (webservice/pluginfile.php, token in the POST body),
   politely paced; stops on an auth error with a clear message.
3. index_step (when the Mac is idle): text out of each file on the Mac (core/moodle/extract.py) → ~900-character
   chunks (kind 'chunk', with the page / slide for citations) → nomic-embed-text vectors (the memory embedder).
4. search: meaning + shared words over the chunks → passages with citations ("Lecture 3.pdf p.2"), or "not in your
   materials" below a threshold. Never a guess.
New files after the first full mirror become timeline items ("New in CS101: Lecture 6.pdf"). Counts only in logs.
"""

import json
import math
import re
import time
from array import array
from datetime import datetime
from pathlib import Path

from core import paths

KINDS = {"video": {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv"},
         "audio": {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"},
         "archive": {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz"}}
BATCH = 8  # files per download call
ROUND_HOURS = 3  # every course's contents are re-planned (changes only) at most this often
CHUNK_EMBED = 32


def files_root() -> Path:
    return paths.subdir("moodle") / "files"


def _safe(part: str) -> str:
    return re.sub(r"[^\w .()+-]", "_", part or "_").strip()[:100] or "_"


def _vec(v) -> bytes:
    return array("f", v).tobytes()


def _unvec(b) -> list[float]:
    if not b:
        return []
    a = array("f")
    a.frombytes(b)
    return list(a)


def _cos(a, b) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _meta(db, key: str, value=None):
    k = f"timeline.moodle.{key}"
    if value is None:
        r = db.conn.execute("SELECT value FROM memory_meta WHERE key = ?", (k,)).fetchone()
        return r["value"] if r else ""
    with db.conn:
        db.conn.execute("INSERT INTO memory_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                        "value = excluded.value", (k, str(value)))


def _rows(db, kind: str):
    return db.conn.execute("SELECT * FROM document WHERE source = 'moodle' AND kind = ?", (kind,)).fetchall()


# ---------------------------------------------------------------- 1. plan
def plan(db, snap: dict, now: datetime, max_mb: float = 50, skip_types=("video", "audio", "archive")) -> dict:
    """Snapshot → document rows. Returns counts (new / changed / unchanged / skipped files, text items)."""
    skip_ext = set().union(*(KINDS.get(k, set()) for k in skip_types)) if skip_types else set()
    wanted: dict[str, dict] = {}

    def add(course, section, module, f, extra=None):
        if not f.get("fileurl") or not f.get("filename"):
            return
        key = f"{course}/{section}/{module}{f.get('filepath', '/')}{f['filename']}"
        dest = "/".join([_safe(course), _safe(section), _safe(f["filename"])])
        if module and f.get("filepath", "/") != "/":
            dest = "/".join([_safe(course), _safe(section), _safe(module), *map(_safe, f["filepath"].strip("/").split(
                "/")), _safe(f["filename"])])
        wanted[key] = {"course": course, "section": section, "module": module, "filename": f["filename"],
                       "fileurl": f["fileurl"].split("?")[0], "filesize": int(f.get("filesize") or 0),
                       "timemodified": int(f.get("timemodified") or 0), "dest": dest, **(extra or {})}

    texts: list[dict] = []
    for c in snap.get("contents") or []:
        for s in c.get("sections") or []:
            if s.get("summary"):
                texts.append({"course": c["course"], "section": s["name"], "title": f"{s['name']} (section summary)",
                              "text": s["summary"]})
            for m in s.get("modules") or []:
                for f in m.get("files") or []:
                    add(c["course"], s["name"], m["name"] if m.get("type") in ("folder", "book") else "", f)
                if m.get("text") and m.get("type") in ("page", "label", "book", "resource", "folder"):
                    texts.append({"course": c["course"], "section": s["name"], "title": m["name"], "text": m["text"]})
                if m.get("type") == "url" and m.get("url"):
                    texts.append({"course": c["course"], "section": s["name"], "title": m["name"],
                                  "text": f"Link: {m['name']} → {m['url']}"})
    for a in snap.get("assignments") or []:
        for f in a.get("files") or []:
            add(a["course"], "Assignments", a["name"], f, {"feedback": bool(f.get("feedback"))})
        if a.get("intro"):
            texts.append({"course": a["course"], "section": "Assignments", "title": f"{a['name']} (brief)",
                          "text": a["intro"]})
        if a.get("feedback"):
            texts.append({"course": a["course"], "section": "Assignments", "title": f"{a['name']} (feedback)",
                          "text": a["feedback"]})
    for t in snap.get("forums") or []:
        body = "\n".join(f"{p['by']} ({p['at'][:10]}): {p['text']}" for p in t.get("posts") or [])
        if body:
            texts.append({"course": t["course"], "section": t["forum"], "title": t["title"], "text": body})

    counts = {"files": len(wanted), "new": 0, "changed": 0, "unchanged": 0, "skipped": 0, "texts": 0, "gone": 0}
    scope = {c["course"] for c in snap.get("contents") or []} | {a["course"] for a in snap.get("assignments") or []}
    have = {json.loads(r["data"])["key"]: r for r in _rows(db, "file")
            if not scope or json.loads(r["data"]).get("course") in scope}
    first = not _meta(db, "mirror_done")
    with db.conn:
        for key, w in wanted.items():
            ext = Path(w["filename"]).suffix.lower()
            why = ("type" if ext in skip_ext else "too big" if w["filesize"] > max_mb * 2**20 else "")
            old = have.get(key)
            od = json.loads(old["data"]) if old else {}
            same = old is not None and od.get("timemodified") == w["timemodified"] and \
                od.get("filesize") == w["filesize"] and (od.get("status") != "downloaded" or
                                                         (files_root() / od.get("dest", "")).exists())
            if why:
                status = "skipped"
                counts["skipped"] += 1
            elif same and od.get("status") in ("downloaded", "failed"):
                counts["unchanged"] += 1
                continue
            else:
                status = "pending"
                counts["changed" if old else "new"] += 1
            data = {**w, "key": key, "status": status, "why": why, "indexed": False if status == "pending" else
                    od.get("indexed", False), "new_after_mirror": (not first and old is None)}
            if old:
                db.conn.execute("UPDATE document SET title = ?, path = ?, data = ?, updated_at = datetime('now', "
                                "'localtime') WHERE id = ?", (w["filename"], None, json.dumps(data), old["id"]))
            else:
                db.conn.execute("INSERT INTO document (title, path, kind, data, source) VALUES (?, NULL, 'file', ?, "
                                "'moodle')", (w["filename"], json.dumps(data)))
        for key, old in have.items():  # removed from Moodle: the local copy stays, marked
            if key not in wanted:
                d = json.loads(old["data"])
                if d.get("status") != "removed":
                    d["status"] = "removed"
                    db.conn.execute("UPDATE document SET data = ? WHERE id = ?", (json.dumps(d), old["id"]))
                    counts["gone"] += 1
        # text items: replaced each sync (cheap; re-indexed only if the text changed)
        old_text = {json.loads(r["data"]).get("key"): r for r in _rows(db, "text")
                    if not scope or json.loads(r["data"]).get("course") in scope}
        seen = set()
        for t in texts:
            key = f"{t['course']}/{t['section']}/{t['title']}"
            seen.add(key)
            data = {"course": t["course"], "section": t["section"], "key": key}
            r = old_text.get(key)
            if r is not None and r["text"] == t["text"]:
                continue
            if r is not None:
                _drop_chunks(db, r["id"])
                db.conn.execute("UPDATE document SET text = ?, data = ? WHERE id = ?",
                                (t["text"], json.dumps({**data, "indexed": False}), r["id"]))
            else:
                db.conn.execute("INSERT INTO document (title, kind, data, source, text) VALUES (?, 'text', ?, "
                                "'moodle', ?)", (t["title"], json.dumps({**data, "indexed": False}), t["text"]))
            counts["texts"] += 1
        for key, r in old_text.items():
            if key not in seen:
                _drop_chunks(db, r["id"])
                db.conn.execute("DELETE FROM document WHERE id = ?", (r["id"],))
    if _pending(db) == 0 and not first:
        _meta(db, "mirror_state", "up to date")
    elif _pending(db):
        _meta(db, "mirror_state", "running")
    return counts


def _drop_chunks(db, doc_id: int) -> None:
    db.conn.execute("DELETE FROM document WHERE kind = 'chunk' AND source = 'moodle' AND json_extract(data, '$.doc') "
                    "= ?", (doc_id,))


def _pending(db) -> int:
    return sum(1 for r in _rows(db, "file") if json.loads(r["data"]).get("status") == "pending")


def plan_step(db, call, budget_s: float = 120, max_mb: float = 50, skip_types=("video", "audio", "archive"),
              now: datetime | None = None, clock=time.monotonic, on_course=None, college_domains=()) -> dict:
    """Plan course by course (one `moodle_contents` call each), resumable: courses already planned in this round are
    skipped; a new round starts once every course is planned and the round is older than ROUND_HOURS. Courses come
    from Robin's table, or (no sync yet) from `moodle_courses`. Returns {"planned", "left", "stopped"}."""
    from core.moodle import store as mstore

    now = now or datetime.now().astimezone()
    cs = db.conn.execute("SELECT id, code, data FROM course WHERE source = 'moodle' ORDER BY id").fetchall()
    if not cs:
        got = call("moodle_courses")
        mstore.save(db, {"mode": "token", "courses": got.get("courses") or [], "incomplete": ["assignments"],
                         "token_state": "valid"}, now, college_domains)
        cs = db.conn.execute("SELECT id, code, data FROM course WHERE source = 'moodle' ORDER BY id").fetchall()
    done = json.loads(_meta(db, "planned") or "{}")
    started = _meta(db, "plan_round")
    if cs and all(c["code"] in done for c in cs):
        try:
            fresh = (now - datetime.fromisoformat(started)).total_seconds() < ROUND_HOURS * 3600
        except (TypeError, ValueError):
            fresh = False
        if fresh:
            return {"planned": 0, "left": 0, "stopped": ""}
        done = {}
        _meta(db, "plan_round", now.isoformat())
    elif not started:
        _meta(db, "plan_round", now.isoformat())
    t0, planned = clock(), 0
    todo = [c for c in cs if c["code"] not in done]
    for i, c in enumerate(todo):
        if clock() - t0 > budget_s:
            break
        mid = json.loads(c["data"] or "{}").get("moodle_id")
        if not mid:
            done[c["code"]] = now.isoformat()
            continue
        res = call("moodle_contents", courseid=int(mid), budget_s=min(45.0, max(10.0, budget_s)))
        if res.get("token_state") == "expired":
            _meta(db, "mirror_state", "stopped: the Moodle token expired → uv run robin setup moodle --catch")
            return {"planned": planned, "left": len(todo) - i, "stopped": "auth"}
        res["course"] = res.get("course") or c["code"]
        mstore.save_contents(db, res, now, college_domains)
        counts = plan(db, res, now, max_mb, skip_types)
        if not res.get("incomplete"):
            done[c["code"]] = now.isoformat()
        _meta(db, "planned", json.dumps(done))
        planned += 1
        if on_course:
            on_course(c["code"], len(done), len(cs), counts)
    left = sum(1 for c in cs if c["code"] not in done)
    if _pending(db) or left:
        _meta(db, "mirror_state", "running")
    return {"planned": planned, "left": left, "stopped": ""}


# ---------------------------------------------------------------- 2. downloads (polite, through the module)
def download_step(db, call, budget_s: float = 60, max_mb: float = 50) -> dict:
    """Up to `budget_s` of downloads. Returns counts; stops on an auth error (mirror_state says why)."""
    rows = [r for r in _rows(db, "file") if json.loads(r["data"]).get("status") == "pending"]
    t0, done, failed, skipped = time.monotonic(), 0, 0, 0
    for i in range(0, len(rows), BATCH):
        left = budget_s - (time.monotonic() - t0)
        if left <= 0:
            break
        batch = rows[i:i + BATCH]
        files = [{"fileurl": json.loads(r["data"])["fileurl"], "dest": json.loads(r["data"])["dest"]} for r in batch]
        got = call("moodle_download", files=files, max_mb=max_mb, budget_s=left)
        by_dest = {x["dest"]: x for x in got.get("results") or []}
        with db.conn:
            for r in batch:
                d = json.loads(r["data"])
                res = by_dest.get(d["dest"])
                if res is None:
                    continue
                d["status"] = res["status"]
                d["why"] = res.get("why", "")
                if res["status"] == "downloaded":
                    done += 1
                    d["bytes"] = res.get("bytes", 0)
                    d["indexed"] = False
                    _drop_chunks(db, r["id"])
                    db.conn.execute("UPDATE document SET path = ?, data = ? WHERE id = ?",
                                    (res.get("path"), json.dumps(d), r["id"]))
                    continue
                failed += res["status"] == "failed"
                skipped += res["status"] == "skipped"
                db.conn.execute("UPDATE document SET data = ? WHERE id = ?", (json.dumps(d), r["id"]))
        if got.get("stopped") == "auth":
            _meta(db, "mirror_state", "stopped: the Moodle token expired → uv run robin setup moodle --catch")
            return {"downloaded": done, "failed": failed, "skipped": skipped, "stopped": "auth"}
    if done:  # files that are new since the first full mirror → timeline lines
        from core.awareness.store import TimelineStore

        new_file_items(db, TimelineStore(db), datetime.now().astimezone())
    left = _pending(db)
    if left == 0:
        if not _meta(db, "mirror_done"):
            _meta(db, "mirror_done", datetime.now().isoformat(timespec="seconds"))
        _meta(db, "mirror_state", "up to date")
    else:
        _meta(db, "mirror_state", "running")
    return {"downloaded": done, "failed": failed, "skipped": skipped, "left": left}


def new_file_items(db, store, now: datetime) -> int:
    """Files that appeared after the first full mirror → one timeline line each (judged like chats)."""
    from core.awareness.store import Item

    items = []
    with db.conn:
        for r in _rows(db, "file"):
            d = json.loads(r["data"])
            if d.get("new_after_mirror") and d.get("status") == "downloaded" and not d.get("announced"):
                items.append(Item(source="moodle", ref_key=f"moodle:file:{r['id']}", at=now.isoformat(),
                                  type="announcement", summary=f"New in {d['course']}: {d['filename']}"
                                  + (f" ({d['section']})" if d.get("section") else ""), thread_name=d["course"],
                                  ref={"trusted": True, "course": d["course"], "doc": r["id"]}, confidence=0.8))
                d["announced"] = True
                db.conn.execute("UPDATE document SET data = ? WHERE id = ?", (json.dumps(d), r["id"]))
    return store.add(items)


# ---------------------------------------------------------------- 3. extraction + index (idle)
def index_step(db, embedder, budget_s: float = 60, limit: int = 40) -> dict:
    """Extract + chunk + embed up to `limit` documents. Returns counts."""
    from core.moodle.extract import EXTRACT_V, chunks, clean_text, extract

    t0, docs, made = time.monotonic(), 0, 0
    stale = lambda d: not d.get("indexed") or d.get("v") != EXTRACT_V  # noqa: E731 (better extraction: read again)
    todo = [r for r in _rows(db, "file") if json.loads(r["data"]).get("status") == "downloaded"
            and stale(json.loads(r["data"])) and r["path"]]
    todo += [r for r in _rows(db, "text") if stale(json.loads(r["data"]))]
    for r in todo[:limit]:
        if time.monotonic() - t0 > budget_s:
            break
        d = json.loads(r["data"])
        units = extract(Path(r["path"])) if r["kind"] == "file" else [("", clean_text(r["text"] or ""))]
        pieces = chunks(units)
        _drop_chunks(db, r["id"])
        vecs: list = []
        for i in range(0, len(pieces), CHUNK_EMBED):
            part = [f"{r['title']}: {t}" for _, t in pieces[i:i + CHUNK_EMBED]]
            try:
                vecs += embedder.embed(part, "doc") if embedder is not None else [[] for _ in part]
            except Exception:
                vecs += [[] for _ in part]
        with db.conn:
            for (unit, text), v in zip(pieces, vecs):
                db.conn.execute("INSERT INTO document (title, kind, data, source, text, embedding) VALUES "
                                "(?, 'chunk', ?, 'moodle', ?, ?)",
                                (r["title"], json.dumps({"doc": r["id"], "course": d.get("course", ""),
                                                         "section": d.get("section", ""), "unit": unit}),
                                 text, _vec(v) if v else None))
            d["indexed"] = True
            d["v"] = EXTRACT_V
            d["chunks"] = len(pieces)
            if r["kind"] == "file":
                d["text_chars"] = sum(len(t) for _, t in units)
            db.conn.execute("UPDATE document SET data = ? WHERE id = ?", (json.dumps(d), r["id"]))
        docs += 1
        made += len(pieces)
    return {"documents": docs, "chunks": made}


def file_text(db, doc_id: int) -> list[tuple[str, str]]:
    """A document's extracted text, in order (for "summarise lecture 3")."""
    rows = db.conn.execute("SELECT text, data FROM document WHERE kind = 'chunk' AND source = 'moodle' AND "
                           "json_extract(data, '$.doc') = ? ORDER BY id", (doc_id,)).fetchall()
    return [(json.loads(r["data"]).get("unit", ""), r["text"]) for r in rows]


# ---------------------------------------------------------------- 4. search with citations
_WORD = re.compile(r"[a-z0-9]{3,}")


def citation(row) -> str:
    d = json.loads(row["data"])
    return f"{row['title']}" + (f" {d['unit']}" if d.get("unit") else "") + (f" ({d['course']})" if d.get("course")
                                                                           else "")


def search(db, embedder, query: str, course: str = "", k: int = 5) -> list[dict]:
    """[{"citation", "text", "score", "doc"}] best first; [] when nothing is close enough (never a guess)."""
    rows = db.conn.execute("SELECT * FROM document WHERE kind = 'chunk' AND source = 'moodle'").fetchall()
    if course:
        rows = [r for r in rows if json.loads(r["data"]).get("course", "").lower() == course.lower()]
    if not rows:
        return []
    qv = []
    if embedder is not None:
        try:
            qv = embedder.embed([query], "query")[0]
        except Exception:
            qv = []
    qw = set(_WORD.findall(query.lower())) - {"the", "and", "what", "where", "slides", "lecture", "notes", "about"}
    min_sim = getattr(embedder, "min_similarity", 0.5) if qv else 0.0
    scored = []
    for r in rows:
        words = set(_WORD.findall((r["text"] or "").lower() + " " + r["title"].lower()))
        overlap = len(qw & words) / len(qw) if qw else 0.0
        cos = _cos(qv, _unvec(r["embedding"])) if qv else 0.0
        score = 0.65 * cos + 0.35 * overlap if qv else overlap
        if (qv and cos >= min_sim) or overlap >= 0.5:
            scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    import difflib

    out, seen, texts = [], set(), []
    for score, r in scored:
        c = citation(r)
        norm = re.sub(r"\W+", " ", (r["text"] or "").lower())[:300]
        if c in seen:
            continue
        seen.add(c)
        d = json.loads(r["data"])
        dup = next((o for o, t in zip(out, texts) if difflib.SequenceMatcher(None, norm, t).ratio() > 0.9), None)
        hit = {"citation": c, "text": r["text"][:700], "score": round(score, 3), "doc": d.get("doc"),
               "file": r["title"], "unit": d.get("unit", ""), "course": d.get("course", ""), "also": []}
        if dup is not None:  # the same slide in another deck ("Part 1 p.10" and "Part 3 p.10"): one result
            dup["also"].append(hit)
            continue
        out.append(hit)
        texts.append(norm)
        if len(out) >= k:
            break
    return out


def document(db, doc_id) -> dict | None:
    """A file or text document by its real id (the context layer's "open the 1st pdf")."""
    r = db.conn.execute("SELECT * FROM document WHERE id = ? AND source = 'moodle' AND kind IN ('file', 'text')",
                        (int(doc_id),)).fetchone() if str(doc_id).isdigit() else None
    if r is None:
        return None
    d = json.loads(r["data"])
    return {"id": r["id"], "title": r["title"], "kind": r["kind"], "path": r["path"], "course": d.get("course", ""),
            "section": d.get("section", ""), "status": d.get("status", "")}


def vocabulary(db) -> set[str]:
    """Every word in the user's Moodle material (for fixing typos in search terms); cached per chunk count."""
    n = db.conn.execute("SELECT COUNT(*) FROM document WHERE source = 'moodle'").fetchone()[0]
    key = (id(db), n)
    if _VOCAB.get("key") != key:
        words: set[str] = set()
        for r in db.conn.execute("SELECT title, text FROM document WHERE source = 'moodle'"):
            words |= set(re.findall(r"[a-z]{3,}", f"{r['title']} {r['text'] or ''}".lower()))
        _VOCAB.update(key=key, words=words)
    return _VOCAB["words"]


_VOCAB: dict = {}


def find_document(db, said: str, course: str = "") -> dict | None:
    """'lecture 3' / 'Lecture 3.pdf' / 'pointers slides' → the best file or text document (with course filter)."""
    rows = list(_rows(db, "file")) + list(_rows(db, "text"))
    if course:
        rows = [r for r in rows if json.loads(r["data"]).get("course", "").lower() == course.lower()]
    s = re.sub(r"(?i)\b(?:the|my|of|for|in|file|pdf|slides?|notes?|deck)\b", " ", said or "").lower()
    s = re.sub(r"\b(lec(?:ture)?|l|week|lab|unit|chapter|ch)\s*[-.]?\s*(\d+)\b", lambda m: (
        "lecture" if m.group(1).startswith(("lec", "l")) and m.group(1) != "lab" else m.group(1)) + m.group(2), s)
    want = set(re.findall(r"[a-z]+\d*|\d+", s))
    best, top = None, 0.0
    for r in rows:
        d = json.loads(r["data"])
        name = re.sub(r"\b(lec(?:ture)?|week|lab|unit|chapter)\s*[-.]?\s*(\d+)\b", r"\1\2",
                      f"{r['title']} {d.get('module', '')} {d.get('section', '')}".lower())
        have = set(re.findall(r"[a-z]+\d*|\d+", name))
        if not want:
            continue
        score = len(want & have) / len(want) + (0.1 if r["kind"] == "file" else 0)
        if score > top:
            best, top = r, score
    if best is None or top < 0.6:
        return None
    d = json.loads(best["data"])
    return {"id": best["id"], "title": best["title"], "kind": best["kind"], "path": best["path"],
            "course": d.get("course", ""), "section": d.get("section", ""), "status": d.get("status", "")}


# ---------------------------------------------------------------- progress + `robin moodle check`
def progress(db) -> dict:
    files = [json.loads(r["data"]) for r in _rows(db, "file")]
    by = {s: sum(1 for d in files if d.get("status") == s) for s in ("downloaded", "pending", "skipped", "failed",
                                                                       "removed")}
    used = sum(d.get("bytes", 0) for d in files if d.get("status") == "downloaded")
    chunks = db.conn.execute("SELECT COUNT(*) FROM document WHERE kind = 'chunk' AND source = 'moodle'").fetchone()[0]
    indexed = sum(1 for d in files if d.get("indexed"))
    planned = len(json.loads(_meta(db, "planned") or "{}"))
    courses = db.conn.execute("SELECT COUNT(*) FROM course WHERE source = 'moodle'").fetchone()[0]
    return {"files": len(files), **by, "mb": round(used / 2**20, 1), "chunks": chunks, "indexed_files": indexed,
            "planned_courses": planned, "courses": courses,
            "state": _meta(db, "mirror_state") or "not started",
            "skipped_list": [f"{d['course']}/{d['filename']} ({d.get('why') or 'skipped'})" for d in files
                             if d.get("status") == "skipped"][:30]}


def progress_line(db) -> str:
    p = progress(db)
    if not p["files"] and not p["planned_courses"]:
        return ("Moodle mirror: nothing planned yet. Run  uv run robin moodle mirror  (it plans course by course; "
                "Robin also does it in the background while it's open).")
    return (f"Moodle mirror: {p['downloaded']}/{p['files']} files ({p['mb']} MB), {p['pending']} to go, "
            f"{p['skipped']} skipped, {p['failed']} failed; courses planned {p['planned_courses']}/{p['courses']}; "
            f"{p['indexed_files']} read and indexed "
            f"({p['chunks']} passages). State: {p['state']}.")


def check(db) -> list[str]:
    """`robin moodle check`: counts only (safe to paste), never content."""
    from core.moodle import answers

    cs = answers.courses(db)
    past = sum(1 for c in cs if c.data.get("past"))
    sections = sum(c.data.get("sections", 0) for c in cs)
    now = datetime.now().astimezone().isoformat()
    dl = db.conn.execute("SELECT SUM(due_at >= ?) AS up, SUM(due_at < ?) AS past FROM deadline WHERE source = "
                         "'moodle'", (now, now)).fetchone()
    grades = db.conn.execute("SELECT COUNT(*) FROM grade WHERE source = 'moodle'").fetchone()[0]
    ann = db.conn.execute("SELECT COUNT(*) FROM timeline_item WHERE source = 'moodle' AND type = 'announcement'"
                          ).fetchone()[0]
    p = progress(db)
    failed = json.loads(_meta(db, "failed") or "[]")
    lines = [f"courses: {len(cs)} ({len(cs) - past} current, {past} past) · sections: {sections}",
             f"files: {p['files']} planned · {p['downloaded']} downloaded · {p['pending']} pending · {p['skipped']} "
             f"skipped · {p['failed']} failed · {p['mb']} MB",
             f"deadlines: {dl['up'] or 0} upcoming, {dl['past'] or 0} past · grade items: {grades} · announcements: "
             f"{ann}",
             f"indexed: {p['indexed_files']} files, {p['chunks']} passages · mirror: {p['state']}",
             f"last sync: {(_meta(db, 'last_sync') or 'never')[:16].replace('T', ' ')} · mode: "
             f"{_meta(db, 'mode') or 'none'} · token: {_meta(db, 'token_state') or 'unknown'}"]
    lines.insert(2, f"courses planned for the mirror: {p['planned_courses']}/{p['courses']}")
    slow = json.loads(_meta(db, "slow") or "[]")
    if slow:
        worst: dict[str, float] = {}
        for x in slow:
            worst[x["function"]] = max(worst.get(x["function"], 0), float(x["seconds"]))
        lines.append("slow web-service calls (slowest): " + ", ".join(f"{k} {v:g} s" for k, v in sorted(
            worst.items(), key=lambda kv: -kv[1])))
    if failed:
        agg: dict[str, int] = {}
        for f in failed:
            agg[f"{f['function']} ({f['code']})"] = agg.get(f"{f['function']} ({f['code']})", 0) + 1
        lines.append("web-service calls that failed: " + ", ".join(f"{k} ×{v}" if v > 1 else k
                                                                   for k, v in sorted(agg.items())))
    return lines
