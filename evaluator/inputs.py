"""Freeze local OTLP inputs and evaluate them with the pinned pilot calculator."""

import hashlib
import json
from pathlib import Path

from pilot.evaluate import MS, calculate, validate_rule as validate_pilot
from pilot.telemetry import read_capture

from evaluator import profiles
from evaluator.profile_transport import read_profile_capture


BUILD = 'phase3-pilot-1'
SNAPSHOT_SCHEMA = 1
QUEUE = 'queue_report'


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def validate_rule(definition):
    return profiles.validate(definition) if 'profile' in definition else validate_pilot(definition)


def build_for(definition):
    if definition.get('profile') == 'queue_demo':
        return profiles.QUEUE_DEMO_BUILD
    return profiles.BUILD if 'profile' in definition else BUILD


def workload_for(definition):
    return definition.get('profile', definition.get('workload'))


def read_snapshot(claim, *, source_policy=None):
    descriptor_path = Path(claim['source'])
    if source_policy is not None:
        descriptor_path = source_policy.resolve(descriptor_path, claim['scope'])
    descriptor = json.loads(descriptor_path.read_text(encoding='utf-8'))
    frontier = descriptor['complete_through_ns']
    if type(frontier) is not int or frontier < claim['as_of_ns']:
        raise ValueError('Capture frontier has not reached revision as-of')
    capture = descriptor_path.parent / descriptor['capture']
    if source_policy is not None:
        capture = source_policy.resolve(capture, claim['scope'])
    records = []
    definition = claim.get('definition', {})
    source = (read_profile_capture(capture, definition['profile'], claim['scope'].get('environment'))
              if 'profile' in definition else read_capture(capture))
    for record in source:
        if type(record['received_ns']) is not int or record['received_ns'] <= 0:
            raise ValueError('Invalid OTLP envelope receipt timestamp')
        if record['scenario'] == claim['scenario'] and record['received_ns'] <= claim['as_of_ns']:
            records.append(record)
    if 'profile' in definition:
        records = sorted(records, key=lambda row: (row['received_ns'], canonical(row)))
    return {'schema': SNAPSHOT_SCHEMA, 'generation': descriptor.get('generation', capture.name),
            'scenario': claim['scenario'], 'as_of_ns': claim['as_of_ns'], 'records': records}


def scenario_for(definition, name):
    for scenario in definition['scenarios']:
        if scenario['name'] == name:
            return scenario
    raise ValueError(f'Rule definition has no scenario {name!r}')


def final_frontier(definition, scenario, end_ns):
    if 'profile' in definition:
        return profiles.frontier(definition, end_ns)
    allowance = definition['lateness_ms']
    if definition.get('workload') == QUEUE and scenario['count']:
        allowance += scenario.get('deadline_ms', definition['deadline_ms'])
    return end_ns + allowance * MS


def evaluate_snapshot(claim, snapshot):
    definition = claim['definition']
    if claim['evaluator_build'] != build_for(definition):
        raise ValueError(f"Unavailable evaluator build {claim['evaluator_build']}")
    if snapshot['schema'] != SNAPSHOT_SCHEMA:
        raise ValueError('Unsupported normalized input schema')
    scenario = scenario_for(definition, claim['scenario'])
    if 'profile' in definition:
        return evaluate_profile(claim, snapshot, scenario)
    queue = definition.get('workload') == QUEUE
    seal_kind = 'queue_window' if queue else 'window'
    fallback = final_frontier(definition, scenario, claim['end_ns'])
    records = snapshot['records']
    [evaluation] = calculate({**definition, 'scenarios': [scenario]}, records,
                             as_of_ns=claim['as_of_ns'])
    cutoff = evaluation.get('cutoff_unix_ns')
    if (evaluation.get('window_start_unix_ns'), evaluation.get('window_end_unix_ns')) != (
        claim['start_ns'], claim['end_ns']
    ):
        cutoff = None
    # Once the queue rule establishes its cutoff, later evidence cannot alter cohort identity.
    timely_limit = cutoff or fallback
    reasons = set(evaluation['quality'])
    if any(row['kind'] == seal_kind and row['received_ns'] <= timely_limit and
           (row['start_ns'], row['end_ns']) != (claim['start_ns'], claim['end_ns'])
           for row in records):
        reasons.add('window seal does not match the scheduled cohort')
    if cutoff is None and any(row['kind'] == seal_kind for row in records):
        reasons.add('no usable seal for the scheduled cohort')
    if queue and claim['slot'] == 'final' and evaluation['finality'] == 'provisional':
        reasons.add('queue result is provisional at the scheduled final frontier')
    verdict = evaluation['verdict'] if claim['slot'] == 'final' and not reasons else 'insufficient_evidence'
    eligible = evaluation.get('eligible')
    covered = len(evaluation.get('outcomes', {})) if queue else len(evaluation.get('caller_evidence', {}))
    observed = covered - evaluation.get('missing', 0) if queue else covered
    measurements = {key: evaluation[key] for key in ('success', 'errors', 'timeouts', 'p95_ms', 'p99_ms',
                    'timely_percent', 'throughput_per_s', 'missing', 'late', 'terminal_failure') if key in evaluation}
    evidence = [{'index': index, 'kind': row['kind'],
                 'role': 'diagnostic' if row['kind'] in ('server_result', 'queue_diagnostic') else 'supporting'}
                for index, row in enumerate(records) if row['received_ns'] <= timely_limit]
    return {
        'run_id': claim['run_id'], 'rule': claim['rule'], 'scope': claim['scope'],
        'rule_version': claim['rule_version'], 'rule_digest': claim['rule_digest'],
        'evaluator_build': claim['evaluator_build'], 'snapshot_digest': digest(snapshot),
        'snapshot_schema': snapshot['schema'], 'source_generation': snapshot['generation'],
        'window_start_ns': claim['start_ns'], 'window_end_ns': claim['end_ns'],
        'as_of_ns': claim['as_of_ns'], 'cutoff_ns': timely_limit,
        'cutoff_basis': 'pilot' if cutoff is not None else 'scheduled_fallback',
        'finality': claim['slot'], 'verdict': verdict,
        'quality': {'status': 'insufficient' if reasons else 'verified', 'reasons': sorted(reasons)},
        'objective': {name: definition[name] for name in ('success_percent', 'p95_ms') if name in definition},
        'eligible': eligible, 'expected_eligible': scenario['count'], 'measurements': measurements,
        'observed': observed if eligible is not None else None, 'covered': covered if eligible is not None else None,
        'coverage_percent': evaluation.get('coverage_percent'), 'workload_unit': 'operation' if queue else 'request',
        'evidence': evidence, 'evaluation': evaluation,
    }


def evaluate_profile(claim, snapshot, scenario):
    definition = claim['definition']
    records = snapshot['records']
    data = profiles.TYPES[definition['profile']](definition, records, claim)
    cutoff = data['cutoff_ns']
    reasons = data.pop('reasons')
    evidence = []
    seen = set()
    for index, row in sorted(enumerate(records), key=lambda pair: pair[1]['received_ns']):
        identity = canonical({key: value for key, value in row.items()
                              if key not in ('received_ns', 'observed_ns')})
        if row['received_ns'] <= cutoff and identity not in seen:
            seen.add(identity)
            evidence.append({'index': index, 'kind': row['kind'], 'role':
                             'diagnostic' if row['kind'] == 'diagnostic' else 'supporting'})
    if claim['slot'] == 'provisional':
        data['verdict'] = 'insufficient_evidence'
        provisional_reason = 'evaluation frontier has not closed'
        reasons = sorted({*reasons, provisional_reason})
        for name in ('acceptance', 'completion'):
            stage = data['measurements'].get(name)
            if stage is not None:
                stage['verdict'] = 'insufficient_evidence'
                stage['quality'] = {'status': 'insufficient',
                                    'reasons': sorted({*stage['quality']['reasons'], provisional_reason})}
    return {
        **data, **{key: claim[key] for key in ('run_id', 'rule', 'scope', 'rule_version',
                                              'rule_digest', 'evaluator_build', 'as_of_ns')},
        'snapshot_digest': digest(snapshot), 'snapshot_schema': snapshot['schema'],
        'source_generation': snapshot['generation'], 'window_start_ns': claim['start_ns'],
        'window_end_ns': claim['end_ns'], 'cutoff_basis': 'profile', 'finality': claim['slot'],
        'quality': {'status': 'insufficient' if reasons else 'verified', 'reasons': reasons},
        'objective': {key: definition[key] for key in ('success_percent', 'deadline_ms')},
        'expected_eligible': scenario['count'], 'evidence': evidence,
    }
