"""Durable window inventory, revision jobs, and fenced publication."""

from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import time

from pilot.evaluate import MS

from evaluator.inputs import build_for, canonical, digest, final_frontier, scenario_for, validate_rule
from evaluator.operations import audit_entry, increment


MAX_ATTEMPTS = 3
NAME = re.compile(r'[A-Za-z0-9_./-]{1,100}')
CLAIM_DETAILS = '''
    SELECT j.*, r.rule, r.scope, r.start_ns, r.end_ns, r.scenario, r.source,
           v.definition, v.digest AS rule_digest
    FROM jobs j JOIN runs r USING (run_id)
    JOIN rules v ON v.rule = r.rule AND v.version = j.rule_version
    WHERE j.run_id = ? AND j.slot = ?
'''


def checked_name(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError(f'Invalid label {value!r}')
    return value


def scope_key(scope):
    if not isinstance(scope, dict) or not 1 <= len(scope) <= 8:
        raise ValueError('Scope requires one to eight labels')
    for name, value in scope.items():
        checked_name(name)
        checked_name(value)
    return canonical(scope)


def store_definition(db, entry):
    rule, version = checked_name(entry['rule']), checked_name(entry['version'])
    definition = validate_rule(entry['definition'])
    encoded = canonical(definition)
    db.execute('INSERT OR IGNORE INTO rules VALUES (?, ?, ?, ?)',
               (rule, version, encoded, digest(definition)))
    stored = db.execute('SELECT definition FROM rules WHERE rule=? AND version=?',
                        (rule, version)).fetchone()
    if stored['definition'] != encoded:
        raise ValueError('Rule version already has a different definition')


def active_rule(db, rule, scope, window_start):
    row = db.execute('''SELECT a.version, v.definition FROM activations a JOIN rules v USING(rule, version)
                        WHERE a.rule=? AND a.scope=? AND effective_ns<=?
                        ORDER BY effective_ns DESC LIMIT 1''', (rule, scope, window_start)).fetchone()
    if row is None:
        raise ValueError('No active rule version for window start')
    return row['version'], json.loads(row['definition'])


class RunStore:
    def __init__(self, path):
        self.path = path
        self.actor = None
        with closing(self.connect()) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version > 5:
                raise ValueError(f'Unsupported evaluator database schema {version}')
            if version < 5:
                db.execute('PRAGMA journal_mode=WAL')
                files = [(1, 'schema.sql'), (2, 'alerts.sql'), (3, 'operations.sql'), (4, 'lifecycle.sql'),
                         (5, 'managed_artifacts.sql')]
                scripts = '\n'.join(Path(__file__).with_name(name).read_text(encoding='utf-8')
                                    for target, name in files if version < target)
                db.executescript(f'BEGIN IMMEDIATE;\n{scripts}\nPRAGMA user_version=5;\nCOMMIT;')

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        return db

    @contextmanager
    def transaction(self, *, write=True):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    def register(self, manifest):
        initial = {}
        with self.transaction() as db:
            for entry in manifest['rules']:
                store_definition(db, entry)
                if initial.setdefault(entry['rule'], entry['version']) != entry['version']:
                    raise ValueError('Multiple initial versions for a rule')
            registered = [self._register_window(db, window, initial) for window in manifest['windows']]
            if self.actor:
                for run_id in registered:
                    audit_entry(db, self.actor, 'register', run_id, 'committed', time.time_ns())
            return registered

    def _register_window(self, db, window, initial):
        rule, scope = checked_name(window['rule']), scope_key(window['scope'])
        start, end = window['start_ns'], window['end_ns']
        if type(start) is not int or type(end) is not int or not 0 < start < end < 2**63:
            raise ValueError('Invalid half-open window bounds')
        if rule in initial:
            existing = db.execute('SELECT version FROM activations WHERE rule=? AND scope=? AND effective_ns=0',
                                  (rule, scope)).fetchone()
            if existing and existing['version'] != initial[rule]:
                raise ValueError('Initial rule version is immutable')
            db.execute('INSERT OR IGNORE INTO activations VALUES (?, ?, 0, ?, 0, ?)',
                       (rule, scope, initial[rule], 'bootstrap'))
        _, definition = active_rule(db, rule, scope, start)
        if db.execute('SELECT 1 FROM activations WHERE rule=? AND scope=? AND effective_ns>? AND effective_ns<?',
                      (rule, scope, start, end)).fetchone():
            raise ValueError('Window straddles an existing rule activation')
        scenario = scenario_for(definition, window['scenario'])
        if end - start != definition['window_ms'] * MS:
            raise ValueError('Window width disagrees with the active rule')
        if final_frontier(definition, scenario, end) >= 2**63:
            raise ValueError('Window evaluation frontier exceeds supported time range')
        run_id = digest([rule, window['scope'], start, end])
        source = str(Path(window['source']).resolve())
        metadata = {key: window[key] for key in ('deployment', 'traffic_class', 'alerting') if key in window}
        for key in ('deployment', 'traffic_class'):
            if key in metadata:
                checked_name(metadata[key])
        if 'alerting' in metadata and type(metadata['alerting']) is not bool:
            raise ValueError('Window alerting flag must be boolean')
        record = (run_id, rule, scope, start, end, window['scenario'], source, canonical(metadata))
        cursor = db.execute('SELECT start_ns, run_id FROM alert_cursors WHERE rule=? AND scope=?', (rule, scope)).fetchone()
        if (cursor and metadata.get('alerting', True) and (start, run_id) <= tuple(cursor)
                and not db.execute('SELECT 1 FROM runs WHERE run_id=?', (run_id,)).fetchone()):
            raise ValueError('Window is behind the alert cursor; register it with alerting disabled')
        db.execute('INSERT OR IGNORE INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)', record)
        stored = db.execute('SELECT * FROM runs WHERE run_id=?', (run_id,)).fetchone()
        if stored is None or tuple(stored) != record:
            raise ValueError('Ambiguous capture selector or changed window binding')
        return run_id

    def _materialize(self, db, now):
        due = db.execute('''SELECT * FROM runs r WHERE end_ns<=?
                            AND NOT EXISTS(SELECT 1 FROM expired_runs x WHERE x.run_id=r.run_id) AND NOT EXISTS
                            (SELECT 1 FROM jobs j WHERE j.run_id=r.run_id)
                            ORDER BY end_ns, run_id LIMIT 128''', (now,)).fetchall()
        for run in due:
            version, definition = active_rule(db, run['rule'], run['scope'], run['start_ns'])
            scenario = scenario_for(definition, run['scenario'])
            final = final_frontier(definition, scenario, run['end_ns'])
            db.executemany('''INSERT INTO jobs (run_id, slot, as_of_ns, rule_version, evaluator_build, available_ns)
                              VALUES (?, ?, ?, ?, ?, ?)''',
                           [(run['run_id'], slot, stamp, version, build_for(definition), stamp)
                            for slot, stamp in (('provisional', run['end_ns']), ('final', final))])

    def claim(self, now, *, lease_ns):
        with self.transaction() as db:
            self._materialize(db, now)
            for job in db.execute('''SELECT * FROM jobs WHERE state='leased' AND lease_until_ns<=?
                                     ORDER BY lease_until_ns LIMIT 128''', (now,)).fetchall():
                self._end_attempt(db, job, now, 'expired', 'Lease expired before publication')
                self._schedule_retry(db, job, now, delay_ns=0)
            job = db.execute('''SELECT * FROM jobs WHERE state='pending' AND available_ns<=?
                                ORDER BY as_of_ns, run_id, slot LIMIT 1''', (now,)).fetchone()
            if job is None:
                return None
            key = job['run_id'], job['slot']
            token = job['token'] + 1
            db.execute('''UPDATE jobs SET state='leased', token=?, cycle_attempts=cycle_attempts+1,
                          lease_until_ns=? WHERE run_id=? AND slot=?''', (token, now + lease_ns, *key))
            db.execute('INSERT INTO attempts (run_id, slot, token, started_ns) VALUES (?, ?, ?, ?)',
                       (*key, token, now))
            return self._revision(db, *key)

    def _revision(self, db, run_id, slot):
        row = db.execute(CLAIM_DETAILS, (run_id, slot)).fetchone()
        if row is None:
            raise ValueError('Unknown revision')
        return {**dict(row), **{name: json.loads(row[name]) if row[name] else None
                               for name in ('definition', 'scope', 'snapshot')}}

    def revision(self, run_id, slot):
        with self.transaction(write=False) as db:
            return self._revision(db, run_id, slot)

    @staticmethod
    def _owns(db, claim, now):
        return db.execute('''SELECT 1 FROM jobs WHERE run_id=? AND slot=? AND token=?
                             AND state='leased' AND lease_until_ns>?''',
                          (claim['run_id'], claim['slot'], claim['token'], now)).fetchone() is not None

    def pin(self, claim, now, snapshot):
        encoded = canonical(snapshot)
        with self.transaction() as db:
            if not self._owns(db, claim, now):
                return False
            key = claim['run_id'], claim['slot']
            pinned = db.execute('SELECT snapshot FROM jobs WHERE run_id=? AND slot=?', key).fetchone()[0]
            if pinned is not None:
                return pinned == encoded
            db.execute('UPDATE jobs SET snapshot=? WHERE run_id=? AND slot=?', (encoded, *key))
            return True

    @staticmethod
    def _end_attempt(db, claim, now, outcome, error=None):
        db.execute('UPDATE attempts SET ended_ns=?, outcome=?, error=? WHERE run_id=? AND slot=? AND token=?',
                   (now, outcome, error, claim['run_id'], claim['slot'], claim['token']))

    @staticmethod
    def _schedule_retry(db, claim, now, *, delay_ns):
        state = 'exhausted' if claim['cycle_attempts'] >= MAX_ATTEMPTS else 'pending'
        db.execute('UPDATE jobs SET state=?, available_ns=?, lease_until_ns=NULL WHERE run_id=? AND slot=?',
                   (state, now + delay_ns, claim['run_id'], claim['slot']))

    def fail(self, claim, now, error, *, category='rule'):
        with self.transaction() as db:
            if self._owns(db, claim, now):
                self._end_attempt(db, claim, now, 'failed', f'{category}:{type(error).__name__}')
                increment(db, category, 1, now)
                self._schedule_retry(db, claim, now, delay_ns=1_000_000_000 * 2**(claim['cycle_attempts'] - 1))

    def publish(self, claim, now, result):
        encoded = canonical(result)
        with self.transaction() as db:
            if not self._owns(db, claim, now):
                return False
            key = claim['run_id'], claim['slot']
            if not db.execute('SELECT snapshot FROM jobs WHERE run_id=? AND slot=?', key).fetchone()[0]:
                return False
            db.execute('INSERT INTO results VALUES (?, ?, ?)', (*key, encoded))
            db.execute("UPDATE jobs SET state='succeeded', lease_until_ns=NULL WHERE run_id=? AND slot=?", key)
            self._end_attempt(db, claim, now, 'succeeded')
            return True

    def retry(self, run_id, slot, now):
        with self.transaction() as db:
            updated = db.execute('''UPDATE jobs SET state='pending', cycle_attempts=0, available_ns=?
                                    WHERE run_id=? AND slot=? AND state='exhausted' ''', (now, run_id, slot))
            if updated.rowcount != 1:
                raise ValueError('Only exhausted revisions can be retried')
            db.execute('INSERT INTO retries VALUES (?, ?, ?)', (run_id, slot, now))
            if self.actor:
                audit_entry(db, self.actor, 'retry', run_id, 'committed', now)

    def inspect(self, run_id=None):
        with self.transaction(write=False) as db:
            if run_id is not None:
                run = db.execute('SELECT * FROM runs WHERE run_id=?', (run_id,)).fetchone()
                if run is None:
                    raise ValueError('Unknown run')
                if db.execute('SELECT 1 FROM expired_runs WHERE run_id=?', (run_id,)).fetchone():
                    raise ValueError('Run evidence was removed by retention')
                return self._inspect_run(db, run)
            return [self._inspect_run(db, row) for row in db.execute('''SELECT * FROM runs r WHERE NOT EXISTS
                (SELECT 1 FROM expired_runs x WHERE x.run_id=r.run_id) ORDER BY start_ns,run_id''')]

    @staticmethod
    def _inspect_run(db, run):
        key = (run['run_id'],)
        results = {row['slot']: json.loads(row['result']) for row in db.execute(
            'SELECT slot, result FROM results WHERE run_id=?', key)}
        jobs = {}
        for job in db.execute('SELECT slot, state, as_of_ns FROM jobs WHERE run_id=?', key):
            slot_key = (*key, job['slot'])
            jobs[job['slot']] = {
                'state': job['state'], 'as_of_ns': job['as_of_ns'],
                'attempts': [dict(row) for row in db.execute('''SELECT token, started_ns, ended_ns, outcome, error
                     FROM attempts WHERE run_id=? AND slot=? ORDER BY token''', slot_key)],
                'retries': [row[0] for row in db.execute('SELECT time_ns FROM retries WHERE run_id=? AND slot=? ORDER BY rowid',
                                                         slot_key)],
            }
        return {**dict(run), 'scope': json.loads(run['scope']), 'metadata': json.loads(run['metadata']),
                'results': results, 'jobs': jobs}
