"""Versioned workload records and shared evaluation primitives."""

import json
import re
from collections import Counter
from datetime import UTC, datetime
from zoneinfo import ZoneInfo


BUILD = 'phase4-profiles-1'
QUEUE_DEMO_BUILD = 'queue-demo-1'
SCOPE = 'workload-evaluator'
VERSION = '1'
MS = 1_000_000
IDENTIFIER = re.compile(r'[A-Za-z0-9._:-]{1,100}')
TYPES = {}

FIELDS = {
    'inventory': {'start_ns', 'end_ns', 'ids'},
    'accepted_inventory': {'ids'},
    'admission': {'operation_id'},
    'api_result': {'operation_id', 'attempt', 'outcome', 'duration_ns'},
    'accepted': {'operation_id', 'required'},
    'child_result': {'operation_id', 'part', 'outcome'},
    'observed_worker_result': {'operation_id', 'outcome', 'duration_lower_ns', 'duration_upper_ns',
                               'source_event_id', 'enqueue_event_id', 'clock_domain_id'},
    'response': {'operation_id', 'outcome'},
    'manifest': {'operation_id', 'outcome', 'valid'},
    'watermark': {'operation_id', 'outcome', 'watermark_ns', 'expected_count',
                  'delivered_count', 'latest_input_ns', 'latest_output_ns'},
    'platform_inventory': {'ids'},
    'trigger_result': {'operation_id', 'outcome'},
    'sync_inventory': {'ids'},
    'upload': {'operation_id', 'outcome', 'clock_skew_ns', 'region', 'version'},
    'diagnostic': {'operation_id', 'category', 'attempt', 'duration_ns'},
}
FIELDS['admission'].add('due_ns')
DIAGNOSTICS = {'dependency_success', 'dependency_failure', 'cold_start', 'throttle', 'retry',
               'reprocess', 'sampled_error', 'queue_wait', 'worker_state'}


def identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def inventory_ids(value):
    return (isinstance(value, list) and all(identifier(item) for item in value)
            and len(set(value)) == len(value))


def positive(value):
    return type(value) is int and value > 0


def validate(definition):
    if definition['profile'] not in TYPES:
        raise ValueError('Unsupported workload profile')
    for name in ('window_ms', 'deadline_ms', 'acceptance_deadline_ms', 'min_samples'):
        if not positive(definition[name]):
            raise ValueError(f'{name} must be a positive integer')
    for name, maximum in [('lateness_ms', 86_400_000), ('success_percent', 100)]:
        value = definition[name]
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError(f'{name} is outside its supported range')
    scenarios = definition['scenarios']
    if not isinstance(scenarios, list) or not scenarios:
        raise ValueError('At least one profile scenario is required')
    names = set()
    for scenario in scenarios:
        name, count = scenario['name'], scenario['count']
        if not identifier(name) or name in names or type(count) is not int or count < 0:
            raise ValueError('Invalid profile scenario identity or count')
        names.add(name)
    return definition


def decode(resource, scope, log, expected_profile, environment):
    attributes = {item.key: item.value.string_value for item in resource.attributes}
    if (scope.name != SCOPE or scope.version != VERSION
            or attributes.get('service.name') != expected_profile
            or attributes.get('deployment.environment.name') != environment):
        raise ValueError('Profile telemetry identity does not match the source binding')
    raw = json.loads(log.body.string_value)
    kind = raw['kind']
    if (kind not in FIELDS or kind != log.event_name or not identifier(raw['scenario'])
            or not positive(raw['event_ns']) or not positive(raw['observed_ns'])
            or raw['event_ns'] != log.time_unix_nano or raw['observed_ns'] != log.observed_time_unix_nano):
        raise ValueError('Unexpected profile telemetry schema')
    cleaned = {name: raw[name] for name in ('kind', 'scenario', 'event_ns', 'observed_ns')}
    for name in FIELDS[kind] & raw.keys():
        value = raw[name]
        if name in ('ids', 'required'):
            if inventory_ids(value):
                cleaned[name] = sorted(value)
        elif name == 'valid':
            if type(value) is bool:
                cleaned[name] = value
        elif name.endswith('_ns') or name.endswith('_count') or name == 'attempt':
            minimum = -2**63 if name == 'clock_skew_ns' else 0
            if type(value) is int and minimum <= value < 2**63:
                cleaned[name] = value
        elif name == 'category':
            if value in DIAGNOSTICS:
                cleaned[name] = value
        elif name == 'outcome':
            if value in ('success', 'failure', 'timeout', 'pending'):
                cleaned[name] = value
        elif identifier(value):
            cleaned[name] = value
    return cleaned


def reconcile(records, kind, fields, cutoff):
    candidates = {}
    conflicts = set()
    for record in sorted(records, key=lambda row: row['received_ns']):
        if record['kind'] != kind or record['received_ns'] > cutoff:
            continue
        if any(field not in record for field in fields):
            conflicts.add(None)
            continue
        key = tuple(record[field] for field in fields)
        existing = candidates.setdefault(key, record)
        metadata = {'received_ns', 'observed_ns'}
        if any(existing.get(field) != record.get(field)
               for field in (existing.keys() | record.keys()) - metadata):
            conflicts.add(key)
    return {key: row for key, row in candidates.items() if key not in conflicts}, bool(conflicts)


def inventory(records, kind, cutoff, *, bounds=None):
    rows, conflict = reconcile(records, kind, (), cutoff)
    row = rows.get((), {})
    ids = row.get('ids')
    if conflict or not inventory_ids(ids):
        return None
    if bounds is not None and bounds != (row.get('start_ns'), row.get('end_ns')):
        return None
    return set(ids)


def ratio(part, total):
    return 100 * part / total if total else None


def objective(rule, good, total, reasons):
    reasons = list(reasons)
    if total and total < rule['min_samples']:
        reasons.append('eligible population below minimum')
    if reasons or total is None:
        verdict = 'insufficient_evidence'
    elif total == 0:
        verdict = 'no_eligible_work'
    else:
        verdict = 'pass' if 100 * good >= rule['success_percent'] * total else 'fail'
    return {'good': good, 'eligible': total, 'percent': ratio(good, total), 'verdict': verdict,
            'quality': {'status': 'insufficient' if reasons else 'verified', 'reasons': sorted(set(reasons))}}


def frontier(rule, end):
    horizon = max(rule['deadline_ms'], rule['acceptance_deadline_ms'])
    return end + (horizon + rule['lateness_ms']) * MS


def cohort(rule, records, claim, cutoff):
    start, end = claim['start_ns'], claim['end_ns']
    expected = inventory(records, 'inventory', cutoff, bounds=(start, end))
    rows, conflict = reconcile(records, 'admission', ('operation_id',), cutoff)
    admissions = {key[0]: row['event_ns'] for key, row in rows.items() if start <= row['event_ns'] < end}
    reasons = []
    if expected is None or set(admissions) != expected or conflict:
        reasons.append('unverified admission inventory')
    return expected, admissions, reasons


def stage_cutoff(rule, claim, admissions, deadline_ms, coverage):
    end = claim['end_ns']
    deadline = max(admissions.values()) + deadline_ms * MS if admissions else end
    if coverage:
        deadline = end + deadline_ms * MS
    return max(deadline, end) + rule['lateness_ms'] * MS


def acceptance(rule, records, admissions, expected, reasons, cutoff):
    attempts, conflict = reconcile(records, 'api_result', ('operation_id', 'attempt'), cutoff)
    observed, timely = set(), set()
    for (operation, _), row in attempts.items():
        start = admissions.get(operation)
        outcome = row.get('outcome')
        if start is None or row['event_ns'] < start or outcome not in ('success', 'failure', 'timeout'):
            conflict = True
            continue
        elapsed = (row.get('duration_ns') if rule.get('profile') == 'queue_demo' else row['event_ns'] - start)
        if type(elapsed) is not int or elapsed < 0:
            conflict = True
            continue
        observed.add(operation)
        if outcome == 'success' and elapsed <= rule['acceptance_deadline_ms'] * MS:
            timely.add(operation)
    if conflict or observed != set(admissions):
        reasons = [*reasons, 'unverified API outcomes']
    result = objective(rule, len(timely), len(expected) if expected is not None else None, reasons)
    return {**result, 'observed': len(observed), 'cutoff_ns': cutoff}


def completion(rule, records, admissions, reasons, cutoff):
    expected = inventory(records, 'accepted_inventory', cutoff)
    plans, conflict = reconcile(records, 'accepted', ('operation_id',), cutoff)
    if conflict or expected is None or {key[0] for key in plans} != expected:
        reasons = [*reasons, 'unverified durable acceptance inventory']
    outcomes, conflict = reconcile(records, 'child_result', ('operation_id', 'part'), cutoff)
    if conflict or any((operation,) not in plans for operation, _ in outcomes):
        reasons = [*reasons, 'unverified outcome correlation']
    joined = good = terminal = 0
    for (operation,), plan in plans.items():
        start = admissions.get(operation)
        required = plan.get('required')
        if start is None or plan['event_ns'] < start or not required:
            continue
        deadline = start + rule['deadline_ms'] * MS
        children = [outcomes.get((operation, part)) for part in required]
        if not all(child_is_covered(child, plan['event_ns'], deadline) for child in children):
            continue
        joined += 1
        terminal += all(child['outcome'] != 'pending' for child in children)
        good += all(child['outcome'] == 'success' and child['event_ns'] <= deadline for child in children)
    total = len(expected) if expected is not None else None
    if joined != total:
        reasons = [*reasons, 'incomplete required child evidence']
    result = objective(rule, good, total, reasons)
    return ({**result, 'observed': terminal, 'cutoff_ns': cutoff},
            {'joined': joined, 'accepted': total, 'coverage_percent': ratio(joined, total)})


def child_is_covered(row, accepted, deadline):
    if row is None or row['event_ns'] < accepted:
        return False
    outcome = row.get('outcome')
    return outcome in ('success', 'failure') or (outcome == 'pending' and row['event_ns'] >= deadline)


def mixed(rule, records, claim, *, evaluate_completion=completion):
    intake_cutoff = claim['end_ns'] + rule['lateness_ms'] * MS
    expected, starts, coverage = cohort(rule, records, claim, intake_cutoff)
    api_cutoff = stage_cutoff(rule, claim, starts, rule['acceptance_deadline_ms'], coverage)
    work_cutoff = stage_cutoff(rule, claim, starts, rule['deadline_ms'], coverage)
    api = acceptance(rule, records, starts, expected, coverage, api_cutoff)
    work, join = evaluate_completion(rule, records, starts, coverage, work_cutoff)
    verdicts = {api['verdict'], work['verdict']}
    if 'fail' in verdicts:
        verdict = 'fail'
    elif 'insufficient_evidence' in verdicts:
        verdict = 'insufficient_evidence'
    elif verdicts == {'pass'} or verdicts == {'no_eligible_work'}:
        verdict = api['verdict']
    else:
        verdict = 'insufficient_evidence'
    reasons = sorted({reason for stage in (api, work) for reason in stage['quality']['reasons']})
    if verdict == 'insufficient_evidence' and not reasons:
        reasons.append('workflow objectives are not both evaluable')
    return {'verdict': verdict, 'reasons': reasons, 'eligible': api['eligible'], 'observed': api['observed'],
            'covered': api['observed'], 'coverage_percent': ratio(api['observed'], api['eligible']),
            'cutoff_ns': max(api_cutoff, work_cutoff), 'workload_unit': 'operation',
            'measurements': {'acceptance': api, 'completion': work, 'join': join,
                             'acceptance_percent': ratio(join['accepted'], api['eligible'])
                             if join['accepted'] is not None else None}}


TYPES['api_queue'] = mixed


def timely_worker_completion(outcome, lower_ns, upper_ns, deadline_ns):
    if type(lower_ns) is not int or type(upper_ns) is not int or not 0 <= lower_ns <= upper_ns:
        return None
    if outcome == 'failure':
        return False
    if outcome != 'success':
        return None
    if upper_ns <= deadline_ns:
        return True
    return False if lower_ns > deadline_ns else None


def observed_worker_completion(rule, records, admissions, reasons, cutoff):
    accepted = inventory(records, 'accepted_inventory', cutoff)
    outcomes, conflict = reconcile(records, 'observed_worker_result', ('operation_id',), cutoff)
    if accepted is None or not accepted <= admissions.keys():
        reasons = [*reasons, 'unverified observed acceptance inventory']
    if conflict or accepted is None or {key[0] for key in outcomes} != accepted:
        reasons = [*reasons, 'incomplete observed worker outcomes']

    accounted = []
    for (operation,), row in outcomes.items():
        if accepted is not None and operation in accepted and operation in admissions:
            timely = timely_worker_completion(row.get('outcome'), row.get('duration_lower_ns'),
                                               row.get('duration_upper_ns'), rule['deadline_ms'] * MS)
            if timely is None:
                reasons = [*reasons, 'worker timing does not establish the deadline outcome']
            else:
                accounted.append(timely)
    total = len(accepted) if accepted is not None else None
    joined = len(accounted)
    result = objective(rule, sum(accounted), total, reasons)
    return ({**result, 'observed': len(outcomes), 'cutoff_ns': cutoff, 'basis': 'observed_worker_completion'},
            {'joined': joined, 'accepted': total, 'coverage_percent': ratio(joined, total)})


def queue_demo(rule, records, claim):
    return mixed(rule, records, claim, evaluate_completion=observed_worker_completion)


TYPES['queue_demo'] = queue_demo


def utc_instances(wall_time, zone):
    """Expand a naive wall time using an explicit skip-gap, retain-both-folds policy."""
    tz = ZoneInfo(zone)
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    instances = set()
    for fold in (0, 1):
        instant = wall_time.replace(tzinfo=tz, fold=fold).astimezone(UTC)
        if instant.astimezone(tz).replace(tzinfo=None) == wall_time:
            delta = instant - epoch
            instances.add((delta.days * 86_400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000)
    return sorted(instances)


def partition_result(rule, row, end):
    names = ('expected_count', 'delivered_count', 'watermark_ns', 'latest_input_ns', 'latest_output_ns')
    if any(name not in row for name in names):
        return None
    expected, delivered, watermark, input_time, output_time = (row[name] for name in names)
    if not (0 <= delivered <= expected and watermark <= end and input_time <= output_time <= row['event_ns']):
        return None
    return {'good': expected == delivered and end - watermark <= rule['deadline_ms'] * MS,
            'event_lag_ns': end - watermark, 'processing_lag_ns': output_time - input_time,
            'delivered_count': delivered, 'expected_count': expected}


def outcome_measurement(rule, profile, row, admission, claim):
    start = admission['event_ns']
    stamp = row['event_ns']
    outcome = row.get('outcome')
    deadline = start + rule['deadline_ms'] * MS
    if stamp < start or outcome not in ('success', 'timeout', 'failure', 'pending'):
        return None
    if profile == 'streaming':
        return partition_result(rule, row, claim['end_ns'])
    if profile == 'batch':
        due = admission.get('due_ns')
        if due is None or not start <= due <= deadline:
            return None
        if outcome == 'pending':
            return {'good': False} if stamp >= due else None
        if outcome == 'success' and 'valid' not in row:
            return None
        return {'good': outcome == 'success' and row.get('valid') and stamp <= due,
                'duration_ns': stamp - start}
    if outcome == 'pending':
        return None
    result = {'good': outcome == 'success' and stamp <= deadline, 'duration_ns': stamp - start}
    if profile == 'edge':
        skew = row.get('clock_skew_ns')
        if skew is None or abs(skew) > rule.get('max_clock_skew_ms', 100) * MS or row['observed_ns'] < stamp:
            return None
        result['upload_delay_ns'] = row['observed_ns'] - stamp
    return result


PROFILE_SIGNALS = {
    'microservices': ('entry_request', 'response', None),
    'batch': ('run_partition', 'manifest', None),
    'streaming': ('partition_checkpoint', 'watermark', None),
    'serverless': ('trigger', 'trigger_result', 'platform_inventory'),
    'edge': ('client_operation', 'upload', 'sync_inventory'),
}


def observed_work(rule, records, claim):
    profile = rule['profile']
    unit, signal, secondary = PROFILE_SIGNALS[profile]
    intake_cutoff = claim['end_ns'] + rule['lateness_ms'] * MS
    expected, admissions, reasons = cohort(rule, records, claim, intake_cutoff)
    horizon = rule['deadline_ms']
    cutoff = stage_cutoff(rule, claim, admissions, horizon, reasons)
    if secondary and (expected is None or inventory(records, secondary, cutoff) != expected):
        reasons.append('unverified authoritative source coverage')
    starts, _ = reconcile(records, 'admission', ('operation_id',), intake_cutoff)
    outcomes, conflict = reconcile(records, signal, ('operation_id',), cutoff)
    if conflict or expected is None or {key[0] for key in outcomes} != expected:
        reasons.append('unverified outcome inventory')
    verified = {}
    for key in sorted(starts.keys() & outcomes.keys()):
        measurement = outcome_measurement(rule, profile, outcomes[key], starts[key], claim)
        if measurement is None:
            reasons.append('unsupported or incomplete outcome evidence')
        else:
            verified[key[0]] = measurement
    total = len(expected) if expected is not None else None
    outcome = objective(rule, sum(bool(item['good']) for item in verified.values()), total, reasons)
    diagnostics, _ = reconcile(records, 'diagnostic', ('operation_id', 'category', 'attempt'), cutoff)
    measurements = {'good': outcome['good'], 'percent': outcome['percent'],
                    'diagnostics': dict(Counter(row['category'] for row in diagnostics.values()))}
    for name in ('event_lag_ns', 'processing_lag_ns', 'upload_delay_ns', 'duration_ns'):
        values = [item[name] for item in verified.values() if name in item]
        if values:
            measurements[name] = max(values)
    if profile == 'streaming':
        measurements['partitions'] = verified
    return {'verdict': outcome['verdict'], 'reasons': outcome['quality']['reasons'], 'eligible': total,
            'observed': len(outcomes), 'covered': len(verified), 'cutoff_ns': cutoff, 'workload_unit': unit,
            'coverage_percent': ratio(len(verified), total), 'measurements': measurements}


TYPES.update(dict.fromkeys(PROFILE_SIGNALS, observed_work))
