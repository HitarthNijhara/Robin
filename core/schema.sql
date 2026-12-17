-- Robin's database, version 1. Lives in the user's data folder (db/robin.db), never in the repo.
-- Shared entity types (see docs/ARCHITECTURE.md "Data model"). Features are views over these, never new tables.
-- Every table has a free-form `data` JSON column, so skills can store extra fields without new columns.

CREATE TABLE IF NOT EXISTS person (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT,                -- professor, TA, friend, family…
    email TEXT,
    phone TEXT,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,              -- where it came from (user, moodle, outlook…)
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS course (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT NOT NULL,
    semester TEXT,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS project (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS event (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    starts_at TEXT,
    ends_at TEXT,
    location TEXT,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS task (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    due_at TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    priority INTEGER,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS deadline (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    due_at TEXT,
    course_id INTEGER REFERENCES course(id),
    status TEXT NOT NULL DEFAULT 'open',
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS document (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    path TEXT,
    kind TEXT,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS message (
    id INTEGER PRIMARY KEY,
    channel TEXT NOT NULL,     -- email, whatsapp, telegram, fake…
    direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    counterpart TEXT,          -- who it was from / to
    body TEXT,
    sent_at TEXT,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS grade (
    id INTEGER PRIMARY KEY,
    course_id INTEGER REFERENCES course(id),
    item TEXT NOT NULL,
    score REAL,
    max_score REAL,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS attendance (
    id INTEGER PRIMARY KEY,
    course_id INTEGER REFERENCES course(id),
    date TEXT NOT NULL,
    status TEXT NOT NULL,      -- present, absent, late, excused
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS "transaction" (
    id INTEGER PRIMARY KEY,
    amount REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR',
    description TEXT,
    category TEXT,
    occurred_at TEXT,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS log_entry (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,        -- habit, gym, study, journal…
    text TEXT,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- Long-term memory (Step 3 adds embeddings). Can link to any entity above.
CREATE TABLE IF NOT EXISTS memory_fact (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    entity_type TEXT,          -- e.g. 'course', 'person' (NULL = general fact)
    entity_id INTEGER,
    importance INTEGER NOT NULL DEFAULT 1,
    data TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- Every tool call Robin makes. Arguments and results are stored with secrets redacted.
CREATE TABLE IF NOT EXISTS action_log (
    id INTEGER PRIMARY KEY,
    time TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL DEFAULT '{}',
    result TEXT,
    status TEXT NOT NULL CHECK (status IN ('ok', 'error', 'blocked', 'dry_run', 'denied')),
    needed_confirmation INTEGER NOT NULL DEFAULT 0,
    user_confirmed INTEGER,    -- NULL when no confirmation was needed
    source TEXT NOT NULL DEFAULT 'user'  -- 'user' or 'outside content: <where>'
);

CREATE INDEX IF NOT EXISTS idx_action_log_time ON action_log(time);
CREATE INDEX IF NOT EXISTS idx_message_counterpart ON message(direction, counterpart);
CREATE INDEX IF NOT EXISTS idx_memory_entity ON memory_fact(entity_type, entity_id);
