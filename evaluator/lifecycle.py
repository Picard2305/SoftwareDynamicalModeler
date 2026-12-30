"""Audited policy changes, protected retention and consistent database recovery."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
import time

from evaluator.inputs import canonical
from evaluator.operations import audit_entry
from evaluator.store import RunStore, checked_name


DAY_NS = 86_400_000_000_000
BLOCKED = "('pending','leased','suppressed','exhausted')"


def expire(db, run_id, now):
    db.execute('INSERT OR IGNORE INTO expired_runs VALUES (?,?)', (run_id, now))
    db.execute('''INSERT OR IGNORE INTO inbox_deletions
        SELECT transition_id,? FROM alert_transitions WHERE run_id=?''', (now, run_id))
    for table in ('delivery_attempts', 'delivery_retries', 'outbox'):
        db.execute(f'''DELETE FROM {table} WHERE transition_id IN
            (SELECT transition_id FROM alert_transitions WHERE run_id=?)''', (run_id,))
    db.execute("UPDATE alert_transitions SET payload='{}' WHERE run_id=?", (run_id,))
    for table in ('retries', 'attempts', 'results', 'jobs'):
        db.execute(f'DELETE FROM {table} WHERE run_id=?', (run_id,))


def validate_config(policy):
    fields = {'retention_days', 'delivery', 'audit_days', 'backup_days'}
    if not isinstance(policy, dict) or policy.keys() - fields or policy.get('delivery') not in ('disabled', 'test'):
        raise ValueError('Configuration requires disabled or test delivery and recognized lifecycle settings')
    for name in fields - {'delivery'}:
        if name in policy or name == 'retention_days':
            value = policy.get(name)
            if type(value) is not int or not 1 <= value <= 3650:
                raise ValueError(f'{name} must be between 1 and 3650')
    return canonical(policy)


def check_database(db):
    if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or db.execute(
        'PRAGMA foreign_key_check'
    ).fetchone() is not None:
        raise ValueError('Backup integrity or foreign-key validation failed')


def copy_database(source, destination, prepare=None):
    destination = Path(destination)
    if destination.exists() or any(Path(str(destination) + suffix).exists() for suffix in ('-wal', '-shm')):
        raise ValueError('Backup or restore destination must be unused')
    with NamedTemporaryFile(dir=destination.parent, prefix='.evaluator-', suffix='.sqlite', delete=False) as file:
        temp = Path(file.name)
    try:
        with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as reader:
            with closing(sqlite3.connect(temp)) as writer:
                reader.backup(writer)
                writer.execute('PRAGMA foreign_keys=ON')
                if prepare is not None:
                    prepare(writer)
                check_database(writer)
        os.link(temp, destination)
    finally:
        temp.unlink(missing_ok=True)


def capture_paths(descriptor, root):
    descriptor = Path(descriptor).resolve()
    if descriptor.suffix != '.json' or not descriptor.is_relative_to(root):
        return set()
    try:
        value = json.loads(descriptor.read_text(encoding='utf-8'))
        capture = (descriptor.parent / value['capture']).resolve()
    except (OSError, ValueError, KeyError, TypeError):
        return {descriptor}
    if capture.suffix != '.jsonl' or not capture.is_relative_to(root):
        return {descriptor}
    return {descriptor, capture}


def stage_capture_deletions(db, root):
    sources = db.execute('''SELECT r.source, count(x.run_id)=count(*) AS expired
        FROM runs r LEFT JOIN expired_runs x USING(run_id) GROUP BY r.source''').fetchall()
    candidates, retained = set(), set()
    for descriptor, expired in sources:
        selection = candidates if expired else retained
        selection.update(capture_paths(descriptor, root))
    for path in sorted(candidates - retained):
        db.execute('INSERT OR IGNORE INTO managed_file_deletions (path,root) VALUES (?,?)',
                   (str(path), str(root)))


def delete_inbox_rows(db, inbox, now):
    path = Path(inbox).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True)) as destination, destination:
        destination.execute('PRAGMA secure_delete=ON')
        ids = db.execute('SELECT transition_id FROM inbox_deletions WHERE requested_ns<=?', (now,))
        destination.executemany('DELETE FROM receipts WHERE transition_id=?', ids)


class Lifecycle:
    def __init__(self, store, *, clock=time.time_ns):
        self.store = store
        self.clock = clock

    def config(self):
        with self.store.transaction(write=False) as db:
            row = db.execute('''SELECT c.version,c.policy,h.activated_ns FROM operational_config_history h
                JOIN operational_configs c USING(version) ORDER BY h.ordinal DESC LIMIT 1''').fetchone()
        return {'version': row['version'], 'policy': json.loads(row['policy']),
                'activated_ns': row['activated_ns']} if row else None

    def activate(self, version, actor, policy=None):
        checked_name(version)
        checked_name(actor)
        now = self.clock()
        with self.store.transaction() as db:
            if policy is not None:
                encoded = validate_config(policy)
                db.execute('INSERT OR IGNORE INTO operational_configs VALUES (?,?)', (version, encoded))
                content = db.execute('SELECT policy FROM operational_configs WHERE version=?', (version,)).fetchone()
                if content['policy'] != encoded:
                    raise ValueError('Configuration version is immutable')
            if db.execute('SELECT 1 FROM operational_configs WHERE version=?', (version,)).fetchone() is None:
                raise ValueError('Unknown operational configuration')
            db.execute('INSERT INTO operational_config_history (version,activated_ns) VALUES (?,?)', (version, now))
            action = 'config_rollback' if policy is None else 'config_activate'
            audit_entry(db, actor, action, version, 'committed', now)
        return self.config()

    def purge(self, cutoff, actor, *, dry_run=False, managed_root=None, inbox=None):
        checked_name(actor)
        now = self.clock()
        with self.store.transaction(write=not dry_run) as db:
            runs = [row[0] for row in db.execute(f'''SELECT r.run_id FROM runs r WHERE r.end_ns<?
                AND EXISTS(SELECT 1 FROM results f WHERE f.run_id=r.run_id AND f.slot='final')
                AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.run_id=r.run_id AND j.state!='succeeded')
                AND NOT EXISTS(SELECT 1 FROM alert_transitions t JOIN outbox o USING(transition_id)
                    WHERE t.run_id=r.run_id AND o.state IN {BLOCKED})
                AND NOT EXISTS(SELECT 1 FROM alert_routes ar WHERE (ar.rule,ar.scope)=(r.rule,r.scope)
                    AND COALESCE(json_extract(r.metadata,'$.alerting'),1)
                    AND NOT EXISTS(SELECT 1 FROM alert_cursors c WHERE (c.rule,c.scope)=(r.rule,r.scope)
                                   AND (c.start_ns,c.run_id)>=(r.start_ns,r.run_id)))
                ORDER BY r.end_ns,r.run_id''', (cutoff,))]
            if not dry_run:
                db.execute('PRAGMA secure_delete=ON')
                for run_id in runs:
                    expire(db, run_id, now)
                    audit_entry(db, actor, 'purge', run_id, 'committed', now)
                if managed_root is not None:
                    stage_capture_deletions(db, Path(managed_root).resolve(strict=True))
        if not dry_run:
            self.checkpoint()
            if inbox is not None:
                if Path(inbox).resolve() == self.store.path.resolve():
                    raise ValueError('Inbox must be a separate database')
                with self.store.transaction(write=False) as db:
                    delete_inbox_rows(db, inbox, now)
        if not dry_run and managed_root is not None:
            self.delete_managed_files(managed_root, actor)
        return {'runs': runs, 'dry_run': dry_run}

    def delete_managed_files(self, managed_root, actor):
        root = Path(managed_root).resolve(strict=True)
        deleted = 0
        with self.store.transaction() as db:
            retained = set()
            for row in db.execute('''SELECT DISTINCT r.source FROM runs r WHERE NOT EXISTS
                (SELECT 1 FROM expired_runs x WHERE x.run_id=r.run_id)'''):
                retained.update(capture_paths(row['source'], root))
            pending = db.execute('''SELECT path FROM managed_file_deletions
                WHERE root=? AND deleted_ns IS NULL ORDER BY path''', (str(root),)).fetchall()
            for (name,) in pending:
                path = Path(name)
                if path.resolve() != path or not path.is_relative_to(root) or path in retained:
                    continue
                path.unlink(missing_ok=True)
                now = self.clock()
                db.execute('UPDATE managed_file_deletions SET deleted_ns=? WHERE path=?', (now, name))
                audit_entry(db, actor, 'managed_file_deleted', None, 'committed', now)
                deleted += 1
        return deleted

    def maintain(self, actor, *, managed_root=None, backup_root=None, inbox=None):
        policy = self.config()
        if policy is None:
            raise ValueError('Retention maintenance requires an active configuration')
        policy = policy['policy']
        now = self.clock()
        result = self.purge(now - policy['retention_days'] * DAY_NS, actor,
                            managed_root=managed_root, inbox=inbox)
        if 'audit_days' in policy:
            with self.store.transaction() as db:
                db.execute('PRAGMA secure_delete=ON')
                removed = db.execute('DELETE FROM governance_audit WHERE time_ns<?',
                                     (now - policy['audit_days'] * DAY_NS,)).rowcount
                audit_entry(db, actor, 'audit_retention', None, 'committed', now)
            result['audit_records_removed'] = removed
            self.checkpoint()
        if 'backup_days' in policy and backup_root is not None:
            root = Path(backup_root).resolve(strict=True)
            with self.store.transaction() as db:
                for (name,) in db.execute('SELECT path FROM managed_backups WHERE created_ns<?',
                                          (now - policy['backup_days'] * DAY_NS,)):
                    path = Path(name)
                    if path.is_relative_to(root):
                        db.execute('INSERT OR IGNORE INTO managed_file_deletions (path,root) VALUES (?,?)',
                                   (name, str(root)))
            result['backup_files_removed'] = self.delete_managed_files(root, actor)
        return result

    def checkpoint(self):
        with closing(self.store.connect()) as db:
            return db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0] == 0

    def backup(self, destination, actor):
        checked_name(actor)
        copy_database(self.store.path, destination)
        with self.store.transaction() as db:
            now = self.clock()
            path = str(Path(destination).resolve())
            db.execute('INSERT INTO managed_backups VALUES (?,?) ON CONFLICT(path) DO UPDATE SET created_ns=?',
                       (path, now, now))
            db.execute('DELETE FROM managed_file_deletions WHERE path=?', (path,))
            audit_entry(db, actor, 'backup', None, 'committed', now)
        return {'backed_up': True, 'bytes': Path(destination).stat().st_size}

    def restore(self, source, destination, actor):
        checked_name(actor)
        start = self.clock()
        with self.store.transaction() as live:
            identity = live.execute('SELECT store_id FROM database_identity').fetchone()[0]
            tombstones = live.execute('SELECT run_id,deleted_ns FROM expired_runs').fetchall()

            def reconcile(restored):
                backup_identity = restored.execute('SELECT store_id FROM database_identity').fetchone()[0]
                if identity != backup_identity:
                    raise ValueError('Backup belongs to another evaluator store')
                restored.execute('PRAGMA secure_delete=ON')
                with restored:
                    for run_id, deleted in tombstones:
                        if restored.execute('SELECT 1 FROM runs WHERE run_id=?', (run_id,)).fetchone():
                            expire(restored, run_id, deleted)
                    audit_entry(restored, actor, 'restore', None, 'committed', self.clock())

            copy_database(Path(source), destination, reconcile)
            audit_entry(live, actor, 'restore', None, 'committed', self.clock())
        return {'restored': True, 'reconciled_deletions': len(tombstones), 'elapsed_ns': self.clock() - start}

    def history(self, after=0, limit=100):
        if not 0 <= after < 2**63 or not 1 <= limit <= 100:
            raise ValueError('Invalid audit history pagination')
        with self.store.transaction(write=False) as db:
            return [dict(row) for row in db.execute('''SELECT * FROM governance_audit
                WHERE ordinal>? ORDER BY ordinal LIMIT ?''', (after, limit))]
