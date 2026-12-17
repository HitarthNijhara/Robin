"""Memory tools: remember, recall, forget, update_memory, list_memories (kind "local": they only change
Robin's own data, so no confirmation, but every call is logged in the action log).

"Forget everything" is NOT a tool: only the user can trigger it, typed directly, with two confirmations.
"""

from datetime import date

from core.tools.base import Tool, ToolError, params
from memory import dates
from memory.store import MemoryStore

_EVERYTHING = {"everything", "all", "all memories", "everything you know", "all of it", "*"}


def _brief(m) -> dict:
    out = {"id": m.id, "text": m.text, "kind": m.kind}
    if m.event_date:
        out["date"] = dates.fmt(m.event_date)
    return out


def memory_tools(store: MemoryStore) -> list[Tool]:
    def remember(args: dict) -> dict:
        r = store.add(str(args.get("text", "")), source="user")
        if r.status == "refused":
            return {"status": "refused", "reason": r.reason,
                    "note": "Not stored. Tell the user why; secrets belong in the Keychain or a password manager."}
        out = {"status": r.status, "memory": _brief(r.memory)}
        if r.status == "updated":
            out["was"] = r.old_text
        return out

    def recall(args: dict) -> dict:
        query = str(args.get("query", "")).strip()
        found = [m for m, _ in store.search(query, k=5)] if query else []
        window = dates.period_window(query or str(args.get("period", "")), date.today())
        if window:
            for m in store.upcoming(window[0], window[1]):
                if m not in found:
                    found.append(m)
        store.mark_used([m.id for m in found])
        if found:
            store.last_touched = found[0].id
        return {"memories": [_brief(m) for m in found]} if found else {"memories": [], "note": "nothing saved about that"}

    def forget(args: dict) -> dict:
        match = str(args.get("match", "")).strip()
        if match.lower() in _EVERYTHING:
            raise ToolError("forgetting everything needs the user to type 'forget everything' themselves, "
                            "and confirm twice")
        mid = args.get("id")
        m = store.get(int(mid)) if isinstance(mid, int | str) and str(mid).isdigit() else None
        m = m or (store.find(match) if match else store.touched())
        if m is None:
            raise ToolError("there's no matching memory to forget")
        store.forget(m.id)
        return {"forgotten": m.text}

    def update_memory(args: dict) -> dict:
        new_text = str(args.get("new_text", "")).strip()
        if not new_text:
            raise ToolError("no new text given")
        mid = args.get("id")
        m = store.get(int(mid)) if isinstance(mid, int | str) and str(mid).isdigit() else None
        match = str(args.get("match", "")).strip()
        m = m or (store.find(match) if match else store.touched())
        if m is None:
            raise ToolError("there's no matching memory to update")
        updated = store.update(m.id, new_text)
        if updated is None:
            raise ToolError("that can't be stored (it looks like a secret, or it's empty)")
        return {"status": "updated", "was": m.text, "memory": _brief(updated)}

    def list_memories(args: dict) -> dict:
        query = str(args.get("query", "")).strip()
        if query and query.lower() not in ("me", "myself", "everything", "all"):
            items = [m for m, _ in store.search(query, k=10)]
        else:
            items = store.all()[-30:]
        return {"count": store.count(), "memories": [_brief(m) for m in items]}

    return [
        Tool(
            name="remember",
            description="Save a fact about the user to long-term memory. Use this when the user says "
                        "'remember'/'note that'/'don't forget', or states a lasting personal fact, preference, plan "
                        "or date. Example: 'my bio exam is on jan 10' → text='Bio exam is on 10 January'",
            parameters=params({"text": {"type": "string", "description": "The fact, short and self-contained"}},
                              ["text"]),
            kind="local", func=remember, group="memory",
            tags=["remember", "note that", "save", "don't forget", "keep in mind", "prefer", "birthday", "my favourite",
                  "allergic"],
        ),
        Tool(
            name="recall",
            description="Search what the user told you before. Use this when the user asks what you know or remember "
                        "about something, or about their own saved dates and plans and the answer isn't already "
                        "given to you. Example: 'what's coming up this month?' → query='this month'",
            parameters=params({"query": {"type": "string", "description": "What to look for, e.g. 'bio exam'"}},
                              ["query"]),
            kind="read", func=recall, group="memory",
            tags=["recall", "do you remember", "did i tell you", "what do you know", "coming up", "upcoming"],
        ),
        Tool(
            name="forget",
            description="Delete one saved memory. Use this when the user says 'forget that' (the memory just "
                        "discussed) or 'forget my …'. Example: 'forget my bio exam' → match='bio exam'",
            parameters=params({"match": {"type": "string", "description": "Words in the memory to delete; "
                                                                          "empty = the one just discussed"}}),
            kind="local", func=forget, group="memory",
            tags=["forget", "delete memory", "remove memory", "don't remember"],
        ),
        Tool(
            name="update_memory",
            description="Correct a saved memory. Use this when the user corrects something they told you before. "
                        "Example: 'actually my gym days are Tuesday and Thursday' → match='gym days', "
                        "new_text='Gym on Tuesday and Thursday'",
            parameters=params({"match": {"type": "string", "description": "Words in the memory to change; "
                                                                          "empty = the one just discussed"},
                               "new_text": {"type": "string", "description": "The full corrected fact"}},
                              ["new_text"]),
            kind="local", func=update_memory, group="memory",
            tags=["actually", "correction", "update", "change", "not anymore", "moved", "instead", "i meant"],
        ),
        Tool(
            name="list_memories",
            description="List what Robin remembers about the user. Use this when the user asks what you know "
                        "about them or wants to see their memories. Example: 'what do you know about me?'",
            parameters=params({"query": {"type": "string", "description": "Optional topic, e.g. 'exams'"}}),
            kind="read", func=list_memories, group="memory",
            tags=["memories", "what do you know", "know about me", "remember about me"],
        ),
    ]
