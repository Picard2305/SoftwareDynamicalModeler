"""Ordered alert state, transactional delivery work and durable test receipts."""

from contextlib import closing
import json
import sqlite3
import time

from evaluator.inputs import canonical, digest
from evaluator.store import MAX_ATTEMPTS, checked_name, scope_key
from evaluator.access import scope_filter
from evaluator.operations import audit_entry


KINDS = ('workload', 'quality')
LEASE_NS = 30_000_000_000
STREAM = 'rule, scope, kind'
BLOCKING = "('pending','leased','suppressed','exhausted')"
NEXT_WINDOW = '''SELECT r.run_id, r.start_ns, f.result, j.state FROM runs r
    LEFT JOIN alert_cursors c ON c.rule=r.rule AND c.scope=r.scope
    LEFT JOIN results f ON f.run_id=r.run_id AND f.slot='final'
    LEFT JOIN jobs j ON j.run_id=r.run_id AND j.slot='final'
    WHERE r.rule=? AND r.scope=? AND COALESCE(json_extract(r.metadata,'$.alerting'),1)
      AND NOT EXISTS(SELECT 1 FROM expired_runs x WHERE x.run_id=r.run_id)
      AND (c.run_id IS NULL OR (r.start_ns,r.run_id)>(c.start_ns,c.run_id))
    ORDER BY r.start_ns,r.run_id LIMIT 1'''
EARLIER_DELIVERY = f'''NOT EXISTS (SELECT 1 FROM alert_transitions prev
    JOIN outbox work ON work.transition_id=prev.transition_id
    WHERE (prev.rule,prev.scope,prev.kind)=(t.rule,t.scope,t.kind)
    AND prev.sequence<t.sequence AND work.state IN {BLOCKING})'''


class TestInbox:
    """An independent local test destination with transactional idempotency."""

    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS receipts (
                transition_id TEXT PRIMARY KEY, payload TEXT NOT NULL, accepted_ns INTEGER NOT NULL)''')

    def accept(self, payload, now):
        encoded = canonical(payload)
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR IGNORE INTO receipts VALUES (?, ?, ?)', (payload['transition_id'], encoded, now))
            saved, accepted = db.execute('SELECT payload, accepted_ns FROM receipts WHERE transition_id=?',
                                         (payload['transition_id'],)).fetchone()
            if saved != encoded:
                raise ValueError('Destination received a conflicting transition payload')
        return {**payload, 'accepted_ns': accepted}

    def receipts(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            return [{**json.loads(payload), 'accepted_ns': seen} for payload, seen in db.execute(
                'SELECT payload, accepted_ns FROM receipts ORDER BY rowid')]


def desired_states(result):
    workload = {'fail': 'open', 'pass': 'resolved'}.get(result['verdict'])
    quality = {'insufficient': 'open', 'verified': 'resolved'}.get(result['quality']['status'])
    return {'workload': workload, 'quality': quality}


class Notifications:
    def __init__(self, store, *, clock=time.time_ns):
        self.store = store
        self.clock = clock

    def route(self, rule, scope, kind, owner, group, destination, suppress_from=None, suppress_until=None):
        for value in (rule, owner, group, destination):
            checked_name(value)
        if kind not in KINDS:
            raise ValueError('Unknown alert kind')
        if (suppress_from, suppress_until) != (None, None) and (
            type(suppress_from) is not int or type(suppress_until) is not int
            or not 0 <= suppress_from < suppress_until < 2**63
        ):
            raise ValueError('Suppression requires an ordered half-open UTC interval')
        with self.store.transaction() as db:
            key = rule, scope_key(scope)
            if not db.execute('SELECT 1 FROM activations WHERE rule=? AND scope=? LIMIT 1', key).fetchone():
                raise ValueError('Unknown rule and scope for notification route')
            db.execute('''INSERT INTO alert_routes VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (rule,scope,kind) DO UPDATE SET owner=excluded.owner, group_name=excluded.group_name,
                destination=excluded.destination, suppress_from_ns=excluded.suppress_from_ns,
                suppress_until_ns=excluded.suppress_until_ns''',
                       (*key, kind, owner, group, destination, suppress_from, suppress_until))
            if self.store.actor:
                audit_entry(db, self.store.actor, 'notification_route', rule, 'committed', self.clock())

    def consume(self, *, limit=32):
        processed = 0
        with self.store.transaction() as db:
            for rule, scope in self._streams(db):
                while processed < limit:
                    window = db.execute(NEXT_WINDOW, (rule, scope)).fetchone()
                    if window is None or window['result'] is None:
                        break
                    result = json.loads(window['result'])
                    now = self.clock()
                    for kind, state in desired_states(result).items():
                        if state is not None:
                            self._transition(db, rule, scope, kind, state, window['run_id'], now)
                    db.execute('''INSERT INTO alert_cursors VALUES (?, ?, ?, ?)
                        ON CONFLICT(rule,scope) DO UPDATE SET start_ns=excluded.start_ns,run_id=excluded.run_id''',
                               (rule, scope, window['start_ns'], window['run_id']))
                    processed += 1
                if processed == limit:
                    break
        return processed

    @staticmethod
    def _streams(db):
        return db.execute('SELECT DISTINCT rule,scope FROM alert_routes ORDER BY rule,scope').fetchall()

    @staticmethod
    def _transition(db, rule, scope, kind, state, run_id, now):
        key = rule, scope, kind
        prior = db.execute('''SELECT state, sequence FROM alert_transitions WHERE rule=? AND scope=? AND kind=?
                              ORDER BY sequence DESC LIMIT 1''', key).fetchone()
        before = prior['state'] if prior else 'resolved'
        if state == before:
            return
        seq = prior['sequence'] + 1 if prior else 1
        transition_id = digest([*key, seq, run_id, 'final'])
        payload = {'transition_id': transition_id, 'rule': rule, 'scope': json.loads(scope), 'kind': kind,
                   'sequence': seq, 'before_state': before, 'state': state, 'run_id': run_id,
                   'revision': 'final', 'created_ns': now}
        route = db.execute('SELECT * FROM alert_routes WHERE rule=? AND scope=? AND kind=?', key).fetchone()
        if route:
            owner, group, destination = route['owner'], route['group_name'], route['destination']
            group_key = digest([destination, owner, group, kind])
            payload.update(owner=owner, group=group, group_key=group_key, destination=destination)
        db.execute(f'''INSERT INTO alert_transitions (transition_id, {STREAM}, sequence, before_state,
                      state, run_id, created_ns, payload) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                   (transition_id, *key, seq, before, state, run_id, now, canonical(payload)))
        if route:
            until = route['suppress_until_ns']
            suppressed = until is not None and route['suppress_from_ns'] <= now < until
            db.execute('''INSERT INTO outbox (transition_id,state,destination,available_ns,suppressed_until_ns)
                          VALUES (?, ?, ?, ?, ?)''', (transition_id, 'suppressed' if suppressed else 'pending',
                                                     destination, until if suppressed else now, until if suppressed else None))

    @staticmethod
    def _reconcile(db, now):
        candidates = db.execute(f'''SELECT t.*, o.destination,o.suppressed_until_ns FROM alert_transitions t
            JOIN outbox o USING(transition_id) WHERE o.state='suppressed' AND o.available_ns<=?
            AND {EARLIER_DELIVERY} ORDER BY t.ordinal LIMIT 128''', (now,)).fetchall()
        for first in candidates:
            key = tuple(first[k] for k in ('rule', 'scope', 'kind'))
            rows = db.execute('''SELECT t.transition_id,t.state AS alert_state,o.state,o.destination,o.suppressed_until_ns
                FROM alert_transitions t JOIN outbox o USING(transition_id) WHERE t.rule=? AND t.scope=? AND t.kind=?
                AND t.sequence>=? ORDER BY t.sequence''', (*key, first['sequence']))
            group = []
            for row in rows:
                if (row['state'], row['destination'], row['suppressed_until_ns']) != (
                    'suppressed', first['destination'], first['suppressed_until_ns']
                ):
                    break
                group.append(row)
            seen = db.execute('''SELECT t.state FROM alert_transitions t JOIN outbox o USING(transition_id)
                WHERE t.rule=? AND t.scope=? AND t.kind=? AND o.destination=? AND t.sequence<?
                AND o.state='delivered' ORDER BY t.sequence DESC LIMIT 1''',
                              (*key, first['destination'], first['sequence'])).fetchone()
            last = group[-1]
            db.executemany("UPDATE outbox SET state='silenced' WHERE transition_id=?",
                           [(row['transition_id'],) for row in group])
            if last['alert_state'] != (seen['state'] if seen else 'resolved'):
                db.execute("UPDATE outbox SET state='pending',available_ns=? WHERE transition_id=?",
                           (now, last['transition_id']))

    def _claim_delivery(self, now):
        with self.store.transaction() as db:
            for row in db.execute('''SELECT * FROM outbox WHERE state='leased' AND lease_until_ns<=?
                                     ORDER BY lease_until_ns LIMIT 128''', (now,)).fetchall():
                self._end_delivery(db, row, now, 'expired', 'Lease expired before acknowledgment')
            self._reconcile(db, now)
            job = db.execute(f'''SELECT o.*,t.payload FROM outbox o JOIN alert_transitions t USING(transition_id)
                WHERE o.state='pending' AND o.available_ns<=? AND {EARLIER_DELIVERY}
                ORDER BY t.ordinal LIMIT 1''', (now,)).fetchone()
            if job is None:
                return None
            token = job['token'] + 1
            db.execute("UPDATE outbox SET state='leased', attempts=attempts+1, token=?, lease_until_ns=? WHERE transition_id=?",
                       (token, now + LEASE_NS, job['transition_id']))
            db.execute('INSERT INTO delivery_attempts (transition_id, token, started_ns) VALUES (?, ?, ?)',
                       (job['transition_id'], token, now))
            return {**dict(job), 'token': token, 'attempts': job['attempts'] + 1, 'payload': json.loads(job['payload'])}

    @staticmethod
    def _end_delivery(db, job, now, outcome, error=None, receipt=None):
        state = 'delivered' if receipt else 'exhausted' if job['attempts'] >= MAX_ATTEMPTS else 'pending'
        delay = 2 ** (job['attempts'] - 1) * 1_000_000_000 if outcome == 'failed' else 0
        db.execute('''UPDATE outbox SET state=?, available_ns=?, lease_until_ns=NULL, receipt=?
                      WHERE transition_id=?''', (state, now + delay, canonical(receipt) if receipt else None,
                                                 job['transition_id']))
        db.execute('''UPDATE delivery_attempts SET ended_ns=?, outcome=?, error=?
                      WHERE transition_id=? AND token=?''', (now, outcome, error, job['transition_id'], job['token']))

    def _settle(self, job, *, receipt=None, error=None):
        now = self.clock()
        with self.store.transaction() as db:
            current = db.execute('''SELECT 1 FROM outbox WHERE transition_id=? AND token=?
                AND state='leased' AND lease_until_ns>?''', (job['transition_id'], job['token'], now)).fetchone()
            if current is None:
                return False
            self._end_delivery(db, job, now, 'delivered' if receipt else 'failed', error, receipt)
            return True

    def dispatch(self, inbox, *, limit=32, after_accept=None):
        if not 1 <= limit <= 1024:
            raise ValueError('Dispatch limit must be between 1 and 1024')
        consumed = self.consume(limit=limit)
        sent = 0
        for _ in range(limit):
            job = self._claim_delivery(self.clock())
            if job is None:
                break
            try:
                receipt = inbox.accept(job['payload'], self.clock())
            except (OSError, ValueError, sqlite3.Error) as error:
                self._settle(job, error=type(error).__name__)
                continue
            if after_accept:
                after_accept(job)
            sent += self._settle(job, receipt=receipt)
        return {'consumed': consumed, 'delivered': sent}

    def retry(self, transition_id):
        now = self.clock()
        with self.store.transaction() as db:
            updated = db.execute("UPDATE outbox SET state='pending',attempts=0,available_ns=? WHERE transition_id=? AND state='exhausted'",
                                 (now, transition_id))
            if updated.rowcount != 1:
                raise ValueError('Only exhausted deliveries can be retried')
            db.execute('INSERT INTO delivery_retries VALUES (?, ?)', (transition_id, now))
            if self.store.actor:
                audit_entry(db, self.store.actor, 'retry_delivery', transition_id, 'committed', now)

    def history(self, *, after=0, limit=100, scopes=None):
        if not 0 <= after < 2**63 or not 1 <= limit <= 100:
            raise ValueError('Invalid alert history pagination')
        with self.store.transaction(write=False) as db:
            predicate, values = scope_filter('t.scope', scopes)
            rows = db.execute(f'''SELECT t.ordinal,t.transition_id,t.payload,o.state,o.suppressed_until_ns,o.receipt
                FROM alert_transitions t LEFT JOIN outbox o USING(transition_id) WHERE t.ordinal>? AND {predicate}
                AND NOT EXISTS(SELECT 1 FROM expired_runs x WHERE x.run_id=t.run_id)
                ORDER BY t.ordinal LIMIT ?''', (after, *values, limit + 1)).fetchall()
            transitions = []
            for row in rows[:limit]:
                key = (row['transition_id'],)
                attempts = [dict(attempt) for attempt in db.execute(
                    'SELECT token,started_ns,ended_ns,outcome,error FROM delivery_attempts WHERE transition_id=? ORDER BY token', key)]
                retries = [retry[0] for retry in db.execute('SELECT time_ns FROM delivery_retries WHERE transition_id=? ORDER BY rowid', key)]
                transitions.append({**json.loads(row['payload']), 'delivery_state': row['state'] or 'unrouted',
                                    'suppressed_until_ns': row['suppressed_until_ns'], 'attempts': attempts,
                                    'retries': retries, 'receipt': json.loads(row['receipt']) if row['receipt'] else None})
            blocked = []
            for rule, scope in self._streams(db):
                if scopes is not None and scope not in scopes:
                    continue
                window = db.execute(NEXT_WINDOW, (rule, scope)).fetchone()
                if window and not window['result']:
                    blocked.append({'rule': rule, 'scope': json.loads(scope), 'run_id': window['run_id'],
                                    'state': window['state'] or 'scheduled'})
            return {'transitions': transitions, 'blocked': blocked,
                    'next': rows[limit - 1]['ordinal'] if len(rows) > limit else None}
