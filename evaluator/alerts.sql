CREATE TABLE IF NOT EXISTS alert_routes (
    rule TEXT NOT NULL,
    scope TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('workload', 'quality')),
    owner TEXT NOT NULL,
    group_name TEXT NOT NULL,
    destination TEXT NOT NULL,
    suppress_from_ns INTEGER,
    suppress_until_ns INTEGER,
    PRIMARY KEY (rule, scope, kind)
);
CREATE TABLE IF NOT EXISTS alert_cursors (
    rule TEXT NOT NULL,
    scope TEXT NOT NULL,
    start_ns INTEGER NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs,
    PRIMARY KEY (rule, scope)
);
CREATE TABLE IF NOT EXISTS alert_transitions (
    ordinal INTEGER PRIMARY KEY,
    transition_id TEXT NOT NULL UNIQUE,
    rule TEXT NOT NULL,
    scope TEXT NOT NULL,
    kind TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    before_state TEXT NOT NULL,
    state TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs,
    created_ns INTEGER NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE (rule, scope, kind, sequence)
);
CREATE TABLE IF NOT EXISTS outbox (
    transition_id TEXT PRIMARY KEY REFERENCES alert_transitions(transition_id),
    state TEXT NOT NULL,
    destination TEXT NOT NULL,
    available_ns INTEGER NOT NULL,
    suppressed_until_ns INTEGER,
    token INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_until_ns INTEGER,
    receipt TEXT
);
CREATE INDEX IF NOT EXISTS delivery_due ON outbox (state, available_ns, lease_until_ns);
CREATE TABLE IF NOT EXISTS delivery_attempts (
    transition_id TEXT NOT NULL REFERENCES outbox,
    token INTEGER NOT NULL,
    started_ns INTEGER NOT NULL,
    ended_ns INTEGER,
    outcome TEXT NOT NULL DEFAULT 'running',
    error TEXT,
    PRIMARY KEY (transition_id, token)
);
CREATE TABLE IF NOT EXISTS delivery_retries (
    transition_id TEXT NOT NULL REFERENCES outbox,
    time_ns INTEGER NOT NULL
);
