"""Compare published profile results with independently recorded outcomes."""

from collections import defaultdict


VERDICTS = {'pass', 'fail', 'insufficient_evidence', 'no_eligible_work'}


def percentile95(values):
    return sorted(values)[(95 * len(values) + 99) // 100 - 1] if values else None


def summarize(rows):
    count = len(rows)
    agreement = sum(row['expected'] == row['observed'] for row in rows)
    insufficient = sum(row['observed'] == 'insufficient_evidence' for row in rows)
    false_passes = [row for row in rows if row['observed'] == 'pass' and row['truth'] == 'fail']
    return {
        'count': count, 'agreement': agreement, 'agreement_rate': agreement / count if count else None,
        'insufficient': insufficient, 'insufficient_rate': insufficient / count if count else None,
        'false_passes': len(false_passes),
        'false_failures': sum(row['observed'] == 'fail' and row['truth'] == 'pass' for row in rows),
        'predefined_fault_false_passes': sum(bool(row.get('predefined_fault')) for row in false_passes),
        'p95_verdict_delay_ns': percentile95([row['delay_ns'] for row in rows if row.get('delay_ns') is not None]),
        'recovery_ns': [row['recovery_ns'] for row in rows if row.get('recovery_ns') is not None],
    }


def audit(store, cases):
    from evaluator.store import active_rule, scope_key

    seen = set()
    observed = []
    groups = defaultdict(list)
    for case in cases:
        run_id = case['run_id']
        expected, truth = case['expected_verdict'], case['workload_verdict']
        if run_id in seen or expected not in VERDICTS or truth not in VERDICTS - {'insufficient_evidence'}:
            raise ValueError('Invalid or duplicate independent oracle entry')
        seen.add(run_id)
        run = store.inspect(run_id)
        result = run['results'].get('final')
        attempts = run['jobs'].get('final', {}).get('attempts', [])
        usable = result and result['verdict'] != 'insufficient_evidence'
        published = next((row['ended_ns'] for row in attempts if row['outcome'] == 'succeeded'), None)
        interruption = case.get('interruption_ns')
        row = {'run_id': run_id, 'scenario': run['scenario'], 'expected': expected, 'truth': truth,
               'observed': result['verdict'] if result else 'missing',
               'delay_ns': max(0, published - run['end_ns']) if usable and published is not None else None,
               'recovery_ns': published - interruption if usable and published is not None and
               interruption is not None and published >= interruption else None,
               'transport_recovery_ns': case.get('transport_recovery_ns'),
               'predefined_fault': case.get('predefined_fault', False)}
        observed.append(row)
        if 'final' in run['jobs']:
            definition = store.revision(run_id, 'final')['definition']
        else:
            with store.transaction(write=False) as db:
                _, definition = active_rule(db, run['rule'], scope_key(run['scope']), run['start_ns'])
        groups[definition.get('profile', 'legacy')].append(row)
    report = summarize(observed)
    return {**report, 'passes': bool(observed) and report['agreement'] == report['count'] and
            report['false_passes'] == 0 and report['false_failures'] == 0,
            'profiles': {name: summarize(rows) for name, rows in sorted(groups.items())}, 'cases': observed}
