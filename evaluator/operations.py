"""Persist bounded operational counters and report scheduling health."""

from evaluator.inputs import final_frontier, scenario_for
from evaluator.scorecard import percentile95


COUNTERS = ('query', 'rule', 'accepted', 'rejected', 'reported_dropped')


def increment(db, kind, count, now):
    if kind not in COUNTERS or type(count) is not int or count < 0:
        raise ValueError('Invalid operational sample')
    db.execute('''INSERT INTO operation_events VALUES (?,?,?) ON CONFLICT(kind) DO UPDATE
        SET count=count+excluded.count,last_ns=max(last_ns,excluded.last_ns)''', (kind, count, now))


def audit_entry(db, actor, action, object_id, outcome, now):
    db.execute('INSERT INTO governance_audit (actor,action,object_id,outcome,time_ns) VALUES (?,?,?,?,?)',
               (actor, action, object_id, outcome, now))


class Operations:
    def __init__(self, store):
        self.store = store

    def ingress(self, *, accepted, rejected, now):
        with self.store.transaction() as db:
            increment(db, 'accepted', accepted, now)
            increment(db, 'rejected', rejected, now)

    def report_drops(self, count, *, now):
        with self.store.transaction() as db:
            increment(db, 'reported_dropped', count, now)

    def status(self, now, *, stale_ns=0):
        from evaluator.store import active_rule

        if type(stale_ns) is not int or stale_ns < 0:
            raise ValueError('Stale threshold must be nonnegative')
        due = []
        with self.store.transaction(write=False) as db:
            for run in db.execute('''SELECT r.*, j.as_of_ns FROM runs r
                    LEFT JOIN jobs j ON j.run_id=r.run_id AND j.slot='final'
                    WHERE r.end_ns<=? AND (j.state IS NULL OR j.state!='succeeded')
                    AND NOT EXISTS(SELECT 1 FROM expired_runs x WHERE x.run_id=r.run_id)''', (now,)):
                frontier = run['as_of_ns']
                if frontier is None:
                    _, rule = active_rule(db, run['rule'], run['scope'], run['start_ns'])
                    frontier = final_frontier(rule, scenario_for(rule, run['scenario']), run['end_ns'])
                if frontier <= now:
                    due.append(frontier)
            delays = db.execute('''SELECT a.ended_ns-r.end_ns AS delay,a.ended_ns FROM attempts a
                JOIN runs r USING(run_id) WHERE a.slot='final' AND a.outcome='succeeded'
                ORDER BY a.ended_ns DESC LIMIT 1000''').fetchall()
            counters = {row['kind']: row for row in db.execute('SELECT * FROM operation_events')}
        dropped = counters.get('reported_dropped')
        drop_state = 'unknown' if dropped is None else 'fresh' if now - dropped['last_ns'] <= stale_ns else 'stale'
        return {
            'due_finals': len(due), 'stale_finals': sum(now - stamp >= stale_ns for stamp in due),
            'oldest_final_lag_ns': now - min(due) if due else 0,
            'latest_final_age_ns': max(0, now - delays[0]['ended_ns']) if delays else None,
            'publication_delay_samples': len(delays),
            'p95_publication_delay_ns': percentile95([row['delay'] for row in delays]),
            'failures': {key: counters[key]['count'] if key in counters else 0 for key in ('query', 'rule')},
            'telemetry': {**{key: counters[key]['count'] if key in counters else 0
                             for key in ('accepted', 'rejected')},
                          'reported_dropped': dropped['count'] if dropped else None, 'drop_state': drop_state,
                          'drop_last_report_ns': dropped['last_ns'] if dropped else None},
        }
