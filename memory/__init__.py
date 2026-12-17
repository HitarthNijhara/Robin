"""Robin's long-term memory (Step 3): facts the user told Robin, stored only in the private data folder.

    store.py    SQLite (memory_fact) + sqlite-vec embeddings: add, update, forget, search, upcoming dates
    embed.py    local embeddings (Ollama nomic-embed-text; keyword fallback when it isn't installed)
    dates.py    "Jan 10", "next friday", "this month" → real dates
    capture.py  careful auto-capture of facts the user clearly stated + corrections ("actually it's Jan 12")
    safety.py   never store passwords, OTPs, card/bank/ID numbers or tokens
    tools.py    remember, recall, forget, update_memory, list_memories
"""
