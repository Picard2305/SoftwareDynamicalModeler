"""SQLite report queue with leases, durable output, and explicit acknowledgement."""

import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
from threading import local
import time

from pilot.api import report_body


@dataclass(frozen=True)
class Lease:
    operation_id: str
    token: int
    attempt: int
    accepted_ns: int
    claimed_ns: int
    queued_ns: int


class QueueStore:
    def __init__(self, path):
        self.path = path
        self.connections = local()
        with closing(self._connect()) as database:
            database.execute("PRAGMA journal_mode = WAL")
            database.executescript("""
                CREATE TABLE IF NOT EXISTS operations (
                    operation_id TEXT PRIMARY KEY, accepted_ns INTEGER NOT NULL,
                    available_ns INTEGER NOT NULL, queued_ns INTEGER NOT NULL,
                    state TEXT NOT NULL DEFAULT 'ready',
                    token INTEGER NOT NULL DEFAULT 0, attempt INTEGER NOT NULL DEFAULT 0,
                    lease_until_ns INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS reports (
                    operation_id TEXT PRIMARY KEY, committed_ns INTEGER NOT NULL, body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS transitions (
                    operation_id TEXT NOT NULL, sequence INTEGER NOT NULL,
                    event_ns INTEGER NOT NULL, outcome TEXT NOT NULL,
                    PRIMARY KEY (operation_id, sequence)
                );
            """)

    def _connect(self):
        database = sqlite3.connect(self.path, timeout=5)
        database.row_factory = sqlite3.Row
        return database

    @contextmanager
    def live(self):
        with closing(self._connect()) as database:
            self.connections.database = database
            try:
                yield
            finally:
                del self.connections.database

    @contextmanager
    def _session(self):
        database = getattr(self.connections, "database", None)
        if database is None:
            with closing(self._connect()) as transient:
                yield transient
        else:
            yield database

    @contextmanager
    def _write(self):
        with self._session() as database, database:
            database.execute("BEGIN IMMEDIATE")
            yield database

    def accept(self, operation_id, accepted_ns=None, *, available_ns=None, hold_ns=0):
        with self._write() as database:
            if accepted_ns is None:
                accepted_ns = time.time_ns()
            available = accepted_ns + hold_ns if available_ns is None else available_ns
            inserted = database.execute(
                """INSERT INTO operations (operation_id, accepted_ns, available_ns, queued_ns)
                   VALUES (?, ?, ?, ?) ON CONFLICT(operation_id) DO NOTHING""",
                (operation_id, accepted_ns, available, accepted_ns),
            ).rowcount
            actual = database.execute(
                "SELECT accepted_ns FROM operations WHERE operation_id = ?", (operation_id,)
            ).fetchone()["accepted_ns"]
        return actual, bool(inserted)

    def claim(self, lease_ns):
        # Empty polls stay read-only so idle consumers do not contend with the producer.
        with self._session() as database:
            if self._next_available(database, time.time_ns()) is None:
                return None
        with self._write() as database:
            now = time.time_ns()
            row = self._next_available(database, now)
            if row is None:
                return None
            queued = row["lease_until_ns"] if row["state"] == "leased" else row["queued_ns"]
            lease = Lease(
                row["operation_id"], row["token"] + 1, row["attempt"] + 1, row["accepted_ns"], now, queued
            )
            database.execute(
                """UPDATE operations SET state = 'leased', token = ?, attempt = ?, lease_until_ns = ?
                   WHERE operation_id = ?""",
                (lease.token, lease.attempt, now + lease_ns, lease.operation_id),
            )
        return lease

    def _next_available(self, database, now):
        return database.execute(
            """SELECT * FROM operations
               WHERE (state = 'ready' AND available_ns <= ?)
                  OR (state = 'leased' AND lease_until_ns <= ?)
               ORDER BY rowid LIMIT 1""",
            (now, now),
        ).fetchone()

    def _owns_lease(self, database, lease):
        return database.execute(
            "SELECT 1 FROM operations WHERE operation_id = ? AND state = 'leased' AND token = ?",
            (lease.operation_id, lease.token),
        ).fetchone() is not None

    def _transition(self, database, operation_id, stamp, outcome):
        database.execute(
            """INSERT INTO transitions
               SELECT ?, COALESCE(MAX(sequence), 0) + 1, ?, ?
               FROM transitions WHERE operation_id = ?""",
            (operation_id, stamp, outcome, operation_id),
        )

    def complete(self, lease, body):
        with self._write() as database:
            if not self._owns_lease(database, lease):
                return False
            now = time.time_ns()
            inserted = database.execute(
                "INSERT INTO reports VALUES (?, ?, ?) ON CONFLICT(operation_id) DO NOTHING",
                (lease.operation_id, now, body),
            ).rowcount
            if inserted:
                self._transition(database, lease.operation_id, now, "success")
        return bool(inserted)

    def acknowledge(self, lease):
        with self._write() as database:
            updated = database.execute(
                """UPDATE operations SET state = 'done'
                   WHERE operation_id = ? AND state = 'leased' AND token = ?
                   AND EXISTS (SELECT 1 FROM reports WHERE operation_id = ?)""",
                (lease.operation_id, lease.token, lease.operation_id),
            ).rowcount
        return bool(updated)

    def fail(self, lease, *, max_attempts, retry_delay_ns=0):
        with self._write() as database:
            if not self._owns_lease(database, lease):
                return "stale_lease"
            if database.execute(
                "SELECT 1 FROM reports WHERE operation_id = ?", (lease.operation_id,)
            ).fetchone():
                return "already_committed"
            now = time.time_ns()
            state = "dead_letter" if lease.attempt >= max_attempts else "ready"
            if state == "dead_letter":
                self._transition(database, lease.operation_id, now, state)
            database.execute(
                "UPDATE operations SET state = ?, available_ns = ?, queued_ns = ? WHERE operation_id = ?",
                (state, now + retry_delay_ns, now, lease.operation_id),
            )
        return "retry" if state == "ready" else state

    def redrive(self, operation_id):
        with self._write() as database:
            now = time.time_ns()
            updated = database.execute(
                """UPDATE operations SET state = 'ready', attempt = 0, available_ns = ?, queued_ns = ?
                   WHERE operation_id = ? AND state = 'dead_letter'""",
                (now, now, operation_id),
            ).rowcount
        return bool(updated)

    def process_one(self, lease_ns, *, reject=None, delay_ms=0, crash_after_commit=False):
        lease = self.claim(lease_ns)
        if lease is None:
            return None
        started = time.perf_counter_ns()
        if delay_ms:
            time.sleep(delay_ms / 1000)
        outcome = self._process_claim(lease, reject, crash_after_commit)
        stamp = time.time_ns()
        return {
            "event_ns": stamp, "diagnostic": outcome, "operation_id": lease.operation_id,
            "attempt": lease.token, "claimed_ns": lease.claimed_ns,
            "queue_wait_ns": lease.claimed_ns - lease.queued_ns,
            "processing_ns": time.perf_counter_ns() - started,
            "end_to_end_ns": stamp - lease.accepted_ns,
        }

    def _process_claim(self, lease, reject, crash_after_commit):
        if self.acknowledge(lease):
            return "recovered_committed_report"
        budget = reject(lease) if reject else None
        if budget is not None:
            return self.fail(lease, max_attempts=budget, retry_delay_ns=20_000_000)
        try:
            body = report_body(self.path).decode("utf-8")
        except sqlite3.Error:
            return self.fail(lease, max_attempts=3, retry_delay_ns=20_000_000)
        committed = self.complete(lease, body)
        if committed and crash_after_commit:
            os._exit(77)
        if not self.acknowledge(lease):
            return "stale_lease"
        return "report_committed" if committed else "recovered_committed_report"

    def snapshot(self):
        with self._session() as database, database:
            database.execute("BEGIN")
            return {
                "operations": [dict(row) for row in database.execute(
                    "SELECT * FROM operations ORDER BY operation_id"
                )],
                "reports": [dict(row) for row in database.execute(
                    "SELECT * FROM reports ORDER BY operation_id"
                )],
                "transitions": [dict(row) for row in database.execute(
                    "SELECT * FROM transitions ORDER BY operation_id, sequence"
                )],
            }

    def backlog(self):
        stamp = time.time_ns()
        with self._session() as database:
            row = database.execute("""
                SELECT count(*) AS backlog, min(accepted_ns) AS oldest,
                       min(CASE WHEN state = 'ready' AND available_ns <= ? THEN available_ns END) AS ready,
                       count(CASE WHEN state = 'leased' THEN 1 END) AS in_flight
                FROM operations WHERE state IN ('ready', 'leased')
            """, (stamp,)).fetchone()
        return {
            "event_ns": stamp, "diagnostic": "queue_state", "backlog": row["backlog"],
            "in_flight": row["in_flight"],
            "message_age_ns": max(0, stamp - row["oldest"]) if row["oldest"] is not None else 0,
            "consumer_lag_ns": stamp - row["ready"] if row["ready"] is not None else 0,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--crash-after-commit", action="store_true")
    args = parser.parse_args()
    QueueStore(args.database).process_one(150_000_000, crash_after_commit=args.crash_after_commit)


if __name__ == "__main__":
    main()
