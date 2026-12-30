CREATE TABLE IF NOT EXISTS operation_events (
    kind TEXT PRIMARY KEY,
    count INTEGER NOT NULL,
    last_ns INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS governance_audit (
    ordinal INTEGER PRIMARY KEY,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    object_id TEXT,
    outcome TEXT NOT NULL,
    time_ns INTEGER NOT NULL
);
