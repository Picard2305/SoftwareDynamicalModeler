"""Bounded operator projections over the local run store."""

from collections import defaultdict
import json

from evaluator.inputs import digest
from evaluator.store import scope_key
from evaluator.access import scope_filter


RUN_COLUMNS = 'r.run_id, r.rule, r.scope, r.start_ns, r.end_ns, r.scenario, r.metadata'
RESULT_JOIN = '''LEFT JOIN results f ON f.run_id=r.run_id AND f.slot='final'
                 LEFT JOIN results p ON p.run_id=r.run_id AND p.slot='provisional' '''
FIELDS = ('run_id', 'rule', 'scope', 'rule_version', 'rule_digest', 'evaluator_build', 'snapshot_digest',
          'window_start_ns', 'window_end_ns', 'as_of_ns', 'cutoff_ns', 'cutoff_basis', 'finality',
          'verdict', 'quality', 'objective', 'measurements', 'eligible', 'expected_eligible', 'observed', 'covered',
          'coverage_percent', 'workload_unit')
EVIDENCE_FIELDS = frozenset('kind scenario request_id operation_id event_ns observed_ns received_ns '
                            'start_ns end_ns duration_ns outcome status generation write dependency_ns '
                            'sequence through_ns expected_count deadline_ms diagnostic backlog part required '
                            'attempt valid due_ns watermark_ns delivered_count latest_input_ns latest_output_ns '
                            'clock_skew_ns region version category duration_lower_ns duration_upper_ns '
                            'source_event_id enqueue_event_id clock_domain_id'.split())


def summary(result):
    projection = {key: result[key] for key in FIELDS}
    projection['measurements'] = {key: value for key, value in result['measurements'].items()
                                  if key != 'partitions'}
    return projection


def filters_for(params):
    conditions, values = [], []
    for name, column, transform in (
        ('rule', 'r.rule=?', str), ('scope', 'r.scope=?', lambda value: scope_key(json.loads(value))),
        ('start_ns', 'r.end_ns>?', int), ('end_ns', 'r.start_ns<?', int),
    ):
        if name in params and params[name] != '':
            value = transform(params[name])
            if type(value) is int and not 0 <= value < 2**63:
                raise ValueError('Window filter outside supported time range')
            conditions.append(column)
            values.append(value)
    return conditions, values


def project_run(row):
    result = dict(row)
    result['scope'] = json.loads(row['scope'])
    result['metadata'] = json.loads(row['metadata'])
    latest = result.pop('result', None)
    result['latest'] = summary(json.loads(latest)) if latest else None
    return result


class OperatorQueries:
    def __init__(self, store, *, scopes=None, evidence_allowed=True):
        self.store = store
        self.scopes = scopes
        self.evidence_allowed = evidence_allowed

    def list_runs(self, params):
        conditions, values = filters_for(params)
        scope_sql, scope_values = scope_filter('r.scope', self.scopes)
        conditions.extend((scope_sql, 'NOT EXISTS(SELECT 1 FROM expired_runs x WHERE x.run_id=r.run_id)'))
        values.extend(scope_values)
        finality = params.get('finality', '')
        if finality not in ('', 'provisional', 'final'):
            raise ValueError('Unsupported finality filter')
        result = {'provisional': 'p.result', 'final': 'f.result', '': 'COALESCE(f.result,p.result)'}[finality]
        if finality:
            conditions.append(f'{result} IS NOT NULL')
        if params.get('verdict'):
            conditions.append(f"json_extract({result}, '$.verdict')=?")
            values.append(params['verdict'])
        limit = int(params.get('limit', 30))
        if not 1 <= limit <= 100:
            raise ValueError('Limit must be between 1 and 100')
        if params.get('after'):
            stamp, separator, run_id = params['after'].partition(':')
            if not separator or not 0 < int(stamp) < 2**63:
                raise ValueError('Invalid pagination cursor')
            conditions.append('(r.start_ns,r.run_id)>(?,?)')
            values.extend((int(stamp), run_id))
        where = ' AND '.join(conditions) if conditions else '1'
        with self.store.transaction(write=False) as db:
            rows = db.execute(f'''SELECT {RUN_COLUMNS}, {result} AS result,
                 (SELECT state FROM jobs WHERE run_id=r.run_id AND slot='final') AS final_state,
                 (SELECT state FROM jobs WHERE run_id=r.run_id AND slot='provisional') AS provisional_state
                 FROM runs r {RESULT_JOIN} WHERE {where} ORDER BY r.start_ns,r.run_id LIMIT ?''',
                              (*values, limit + 1)).fetchall()
        items = [project_run(row) for row in rows[:limit]]
        next_page = f"{items[-1]['start_ns']}:{items[-1]['run_id']}" if len(rows) > limit else None
        return {'items': items, 'next': next_page}

    def require_run(self, run_id):
        predicate, values = scope_filter('scope', self.scopes)
        with self.store.transaction(write=False) as db:
            if db.execute(f'SELECT 1 FROM runs WHERE run_id=? AND {predicate}',
                          (run_id, *values)).fetchone() is None:
                raise LookupError('Unknown run')
            if db.execute('SELECT 1 FROM expired_runs WHERE run_id=?', (run_id,)).fetchone():
                raise LookupError('Run evidence was removed by retention')

    def run(self, run_id):
        self.require_run(run_id)
        try:
            run = self.store.inspect(run_id)
        except ValueError as error:
            raise LookupError('Unknown run') from error
        run.pop('source')
        for job in run['jobs'].values():
            for attempt in job['attempts']:
                if attempt['error']:
                    attempt['error'] = 'Source or evaluation error. See the local inspection command.'
        run['results'] = {slot: summary(result) for slot, result in run['results'].items()}
        return run

    def _result(self, run_id, slot):
        if slot not in ('provisional', 'final'):
            raise LookupError('Unknown revision')
        self.require_run(run_id)
        try:
            result = self.store.inspect(run_id)['results'].get(slot)
        except ValueError as error:
            raise LookupError('Unknown run') from error
        if result is None:
            raise LookupError('Unknown revision')
        return result

    def revision(self, run_id, slot, offset=0):
        if offset < 0:
            raise ValueError('Invalid evidence offset')
        result = self._result(run_id, slot)
        base = f'/api/runs/{run_id}/revisions/{slot}'
        refs = result['evidence'] if self.evidence_allowed else []
        return {**summary(result), 'evidence': [
            {**ref, 'href': f"{base}/evidence/{ref['index']}"} for ref in refs[offset:offset + 50]],
            'next_evidence': f'{base}?offset={offset + 50}' if offset + 50 < len(refs) else None}

    def evidence(self, run_id, slot, index):
        if not self.evidence_allowed:
            raise LookupError('Unknown evidence reference')
        result = self._result(run_id, slot)
        ref = next((ref for ref in result['evidence'] if ref['index'] == index), None)
        if ref is None:
            raise LookupError('Unknown evidence reference')
        snapshot = self.store.revision(run_id, slot)['snapshot']
        if digest(snapshot) != result['snapshot_digest']:
            raise ValueError('Evidence snapshot digest mismatch')
        row = snapshot['records'][index]
        return {**ref, 'record': {k: row[k] for k in EVIDENCE_FIELDS & row.keys()}}

    def comparison(self, params):
        baseline, candidate = params.get('baseline'), params.get('candidate')
        if not baseline or not candidate or baseline == candidate:
            raise ValueError('Choose two distinct deployments')
        with self.store.transaction(write=False) as db:
            left = comparison_side(db, 'baseline', baseline, params, self.scopes)
            right = comparison_side(db, 'candidate', candidate, params, self.scopes)
        issues = []
        if not left['windows'] or not right['windows']:
            issues.append('no scheduled windows in a deployment')
        if left['missing_windows'] or right['missing_windows']:
            issues.append('missing final results')
        if left['unknown_eligible_windows'] or right['unknown_eligible_windows']:
            issues.append('unknown eligible exposure')
        if len(set(left['units'] + right['units'])) > 1:
            issues.append('incompatible workload units')
        if left['rules'] != right['rules'] or len(left['rules']) > 1:
            issues.append('different rule versions or workloads')
        return {'baseline': left, 'candidate': right, 'issues': issues}


def comparison_side(db, side, deployment, params, scopes=None):
    start = params.get(f'{side}_start_ns') or params.get('start_ns')
    end = params.get(f'{side}_end_ns') or params.get('end_ns')
    if not start or not end or int(start) >= int(end):
        raise ValueError('Choose an explicit comparison window for each deployment')
    conditions, values = filters_for({**params, 'start_ns': start, 'end_ns': end})
    predicate, grants = scope_filter('r.scope', scopes)
    conditions.extend((predicate, 'NOT EXISTS(SELECT 1 FROM expired_runs x WHERE x.run_id=r.run_id)'))
    values.extend(grants)
    where = ' AND '.join(conditions)
    rows = db.execute(f'''SELECT {RUN_COLUMNS}, f.result FROM runs r
        LEFT JOIN results f ON f.run_id=r.run_id AND f.slot='final' WHERE {where}
        AND json_extract(r.metadata,'$.deployment')=? LIMIT 10001''', (*values, deployment)).fetchall()
    if len(rows) > 10000:
        raise ValueError('Use a smaller comparison window')
    return {**exposure(deployment, [project_run(row) for row in rows]), 'start_ns': int(start), 'end_ns': int(end)}


def exposure(name, rows):
    counts = defaultdict(int)
    known = [row['latest'] for row in rows if row['latest'] and row['latest']['eligible'] is not None]
    finals = [row['latest'] for row in rows if row['latest']]
    for row in rows:
        result = row['latest']
        if result and result['eligible'] is not None:
            counts[row['metadata'].get('traffic_class', 'unclassified')] += result['eligible']
    eligible = sum(result['eligible'] for result in known)
    observed = sum(result['observed'] for result in known)
    covered = sum(result['covered'] for result in known)
    missing_seconds = sum(row['end_ns'] - row['start_ns'] for row in rows if not row['latest']) / 1e9
    return {'deployment': name, 'windows': len(rows), 'missing_windows': len(rows) - len(finals),
            'window_seconds': sum(row['end_ns'] - row['start_ns'] for row in rows) / 1e9,
            'missing_window_seconds': missing_seconds, 'eligible': eligible if known else None,
            'observed': observed if known else None, 'covered': covered if known else None,
            'unknown_eligible_windows': len(rows) - len(known),
            'expected_eligible_with_missing_inventory': sum(r['expected_eligible'] for r in finals if r['eligible'] is None),
            'coverage_percent': 100 * covered / eligible if eligible else None,
            'traffic_mix': {kind: {'eligible': count, 'share': count / eligible if eligible else None}
                            for kind, count in sorted(counts.items())},
            'units': sorted({result['workload_unit'] for result in finals}),
            'rules': sorted({f"{result['rule']}@{result['rule_version']}" for result in finals})}
