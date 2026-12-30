CREATE TABLE IF NOT EXISTS rules (
    rule TEXT NOT NULL,
    version TEXT NOT NULL,
    definition TEXT NOT NULL,
    digest TEXT NOT NULL,
    PRIMARY KEY (rule, version)
);
CREATE TABLE IF NOT EXISTS activations (
    rule TEXT NOT NULL,
    scope TEXT NOT NULL,
    effective_ns INTEGER NOT NULL,
    version TEXT NOT NULL,
    recorded_ns INTEGER NOT NULL,
    operator TEXT NOT NULL,
    PRIMARY KEY (rule, scope, effective_ns),
    FOREIGN KEY (rule, version) REFERENCES rules (rule, version)
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    rule TEXT NOT NULL,
    scope TEXT NOT NULL,
    start_ns INTEGER NOT NULL,
    end_ns INTEGER NOT NULL CHECK (end_ns > start_ns),
    scenario TEXT NOT NULL,
    source TEXT NOT NULL,
    metadata TEXT NOT NULL,
    UNIQUE (rule, scope, start_ns, end_ns),
    UNIQUE (rule, scope, source, scenario)
);
CREATE INDEX IF NOT EXISTS run_due ON runs (end_ns, run_id);
CREATE TABLE IF NOT EXISTS jobs (
    run_id TEXT NOT NULL REFERENCES runs,
    slot TEXT NOT NULL CHECK (slot IN ('provisional', 'final')),
    as_of_ns INTEGER NOT NULL,
    rule_version TEXT NOT NULL,
    evaluator_build TEXT NOT NULL,
    available_ns INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    token INTEGER NOT NULL DEFAULT 0,
    cycle_attempts INTEGER NOT NULL DEFAULT 0,
    lease_until_ns INTEGER,
    snapshot TEXT,
    PRIMARY KEY (run_id, slot)
);
CREATE INDEX IF NOT EXISTS job_due ON jobs (state, available_ns, lease_until_ns);
CREATE TABLE IF NOT EXISTS attempts (
    run_id TEXT NOT NULL,
    slot TEXT NOT NULL,
    token INTEGER NOT NULL,
    started_ns INTEGER NOT NULL,
    ended_ns INTEGER,
    outcome TEXT NOT NULL DEFAULT 'running',
    error TEXT,
    PRIMARY KEY (run_id, slot, token),
    FOREIGN KEY (run_id, slot) REFERENCES jobs (run_id, slot)
);
CREATE TABLE IF NOT EXISTS retries (
    run_id TEXT NOT NULL,
    slot TEXT NOT NULL,
    time_ns INTEGER NOT NULL,
    FOREIGN KEY (run_id, slot) REFERENCES jobs (run_id, slot)
);
CREATE TABLE IF NOT EXISTS results (
    run_id TEXT NOT NULL,
    slot TEXT NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY (run_id, slot),
    FOREIGN KEY (run_id, slot) REFERENCES jobs (run_id, slot)
);
