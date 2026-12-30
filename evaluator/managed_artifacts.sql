CREATE TABLE IF NOT EXISTS managed_file_deletions (
    path TEXT PRIMARY KEY,
    root TEXT NOT NULL,
    deleted_ns INTEGER
);

CREATE TABLE IF NOT EXISTS managed_backups (
    path TEXT PRIMARY KEY,
    created_ns INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_deletions (
    transition_id TEXT PRIMARY KEY,
    requested_ns INTEGER NOT NULL
);
