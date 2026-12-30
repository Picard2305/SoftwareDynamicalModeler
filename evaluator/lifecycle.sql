CREATE TABLE IF NOT EXISTS expired_runs (
    run_id TEXT PRIMARY KEY REFERENCES runs,
    deleted_ns INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS operational_configs (
    version TEXT PRIMARY KEY,
    policy TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS operational_config_history (
    ordinal INTEGER PRIMARY KEY,
    version TEXT NOT NULL REFERENCES operational_configs,
    activated_ns INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS database_identity (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    store_id TEXT NOT NULL
);

INSERT OR IGNORE INTO database_identity VALUES (1,lower(hex(randomblob(16))));
