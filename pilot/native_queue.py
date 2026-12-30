"""Import a closed Python-project queue demo run and an independent caller ledger."""

import argparse
from collections import defaultdict
import csv
from datetime import UTC, datetime
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import time

from google.protobuf.json_format import MessageToDict

from evaluator.inputs import digest, validate_rule
from evaluator.profile_transport import batch_for
from evaluator.profiles import frontier, identifier
from experiments.queueing_demo.events import EVENT_SCHEMA_VERSION, validate_event_stream


PROFILE = 'queue_demo'
ENVIRONMENT = 'local'
MS = 1_000_000
NANOSECONDS = 1_000_000_000
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
TERMINAL_TYPES = {'service_completed': 'success', 'processing_failed': 'failure'}


def save_json(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, sort_keys=True, indent=2)
        stream.write('\n')


def utc_ns(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('Queue timestamps must include a timezone')
    elapsed = stamp.astimezone(UTC) - EPOCH
    return (elapsed.days * 86_400 + elapsed.seconds) * NANOSECONDS + elapsed.microseconds * 1000


def monotonic_bounds(row):
    point = row.get('monotonic_ns')
    lower, upper = ((point, point) if point is not None else
                    (row.get('monotonic_ns_lower'), row.get('monotonic_ns_upper')))
    if type(lower) is not int or type(upper) is not int or not 0 <= lower <= upper:
        return None
    return lower, upper


def duration_bounds(enqueue, terminal):
    if not enqueue.get('clock_domain_id') or enqueue['clock_domain_id'] != terminal.get('clock_domain_id'):
        return None
    start, end = monotonic_bounds(enqueue), monotonic_bounds(terminal)
    if start is None or end is None or end[0] < start[1]:
        return None
    return end[0] - start[1], end[1] - start[0]


def signal(kind, run_id, event_ns, **fields):
    return {'kind': kind, 'scenario': run_id, 'event_ns': event_ns, 'observed_ns': event_ns, **fields}


def caller_signals(ledger, run_id, start, end):
    by_job = defaultdict(dict)
    for row in ledger['attempts']:
        job, attempt = row['job_id'], row['attempt']
        offered, observed, status = row['offered_ns'], row['observed_ns'], row['http_status']
        mono_offer, mono_observed = row['offered_monotonic_ns'], row['observed_monotonic_ns']
        if (not isinstance(job, str) or not job or type(attempt) is not int or attempt < 1
                or type(offered) is not int or type(observed) is not int or not start <= offered <= observed < 2**63
                or type(mono_offer) is not int or type(mono_observed) is not int
                or not 0 <= mono_offer <= mono_observed < 2**63
                or (status is not None and (type(status) is not int or not 100 <= status <= 599))):
            raise ValueError('Invalid caller attempt or timestamp')
        fact = offered, observed, status, mono_offer, mono_observed
        if by_job[job].setdefault(attempt, fact) != fact:
            raise ValueError('Conflicting caller attempt')

    ids = {job: digest([run_id, job]) for job in by_job}
    rows = [signal('inventory', run_id, end, start_ns=start, end_ns=end, ids=sorted(ids.values()))]
    for job, attempts in sorted(by_job.items()):
        first_offer, _, _, first_mono, _ = min(attempts.values(), key=lambda fact: fact[3])
        if first_offer >= end or first_offer != min(fact[0] for fact in attempts.values()):
            raise ValueError('First offer is outside the window or conflicts with the caller clock')
        rows.append(signal('admission', run_id, first_offer, operation_id=ids[job]))
        for attempt, (_, observed, status, _, mono_observed) in sorted(attempts.items()):
            outcome = 'success' if status == 202 else 'timeout' if status is None else 'failure'
            rows.append(signal('api_result', run_id, observed, operation_id=ids[job],
                               attempt=attempt, outcome=outcome, duration_ns=mono_observed - first_mono))
    return ids, rows


def worker_signals(metadata, jobs, events, ids, run_id, end):
    job_ids = [row['job_id'] for row in jobs]
    if (any(row['run_id'] != run_id for row in jobs) or len(set(job_ids)) != len(job_ids)
            or not set(job_ids) <= ids.keys()):
        raise ValueError('Job inventory cannot be reconciled with the caller ledger')
    if metadata.get('clean_shutdown') is not True or metadata.get('accepted_total') != len(job_ids):
        return [], ['unverified_job_inventory']

    rows = [signal('accepted_inventory', run_id, end, ids=sorted(ids[job] for job in job_ids))]
    recording = metadata['event_recording']
    if (recording.get('event_data_eligible') is not True or recording.get('written_events') != len(events)
            or not recording.get('clock_domain_id')
            or any(event.get('run_id') != run_id or event.get('event_schema_version') != EVENT_SCHEMA_VERSION
                   or event.get('clock_domain_id') != recording['clock_domain_id']
                   for event in events) or validate_event_stream(events)):
        return rows, ['unverified_event_stream']

    enqueued = {event['job_id']: event for event in events if event['event_type'] == 'enqueued'}
    terminal = {event['job_id']: event for event in events if event['event_type'] in TERMINAL_TYPES}
    if set(enqueued) != set(job_ids) or not terminal.keys() <= enqueued.keys():
        return rows, ['lifecycle_inventory_mismatch']
    recorded_outcomes = {'success': 'success', 'processing_error': 'failure'}
    job_outcomes = {job['job_id']: recorded_outcomes.get(job['result']) for job in jobs}
    findings = set()
    for job, event in sorted(terminal.items()):
        outcome = TERMINAL_TYPES[event['event_type']]
        if outcome != job_outcomes[job]:
            findings.add('conflicting_worker_outcome')
            continue
        bounds = duration_bounds(enqueued[job], event)
        if bounds is None:
            findings.add('unverified_worker_clock')
            continue
        rows.append(signal('observed_worker_result', run_id, utc_ns(event['timestamp_utc']),
                           operation_id=ids[job], outcome=outcome, duration_lower_ns=bounds[0],
                           duration_upper_ns=bounds[1], source_event_id=event['event_id'],
                           enqueue_event_id=enqueued[job]['event_id'],
                           clock_domain_id=digest(recording['clock_domain_id'])))
    return rows, sorted(findings)


def materialize(run_dir, attempts_path, output, deadline_ms, acceptance_deadline_ms, lateness_ms):
    if output.resolve().is_relative_to(run_dir.resolve()) or attempts_path.resolve().is_relative_to(output.resolve()):
        raise ValueError('Keep derived output separate from the input artifacts')
    source_paths = {'caller_ledger': attempts_path, 'run_metadata': run_dir/'run_metadata.json',
                    'job_inventory': run_dir/'jobs.csv', 'lifecycle_events': run_dir/'lifecycle-events.jsonl'}
    raw = {key: path.read_bytes() for key, path in source_paths.items()}
    metadata = json.loads(raw['run_metadata'])
    ledger = json.loads(raw['caller_ledger'])
    run_id = metadata['run_id']
    if ledger['schema'] != 1 or ledger['run_id'] != run_id or not identifier(run_id):
        raise ValueError('Expected matching queue run and caller ledger identities')
    start, width = ledger['window_start_ns'], ledger['window_ms']
    if type(start) is not int or start <= 0 or type(width) is not int or width <= 0:
        raise ValueError('Invalid evaluation window')
    end = start + width * MS
    ids, rows = caller_signals(ledger, run_id, start, end)
    jobs = list(csv.DictReader(io.StringIO(raw['job_inventory'].decode('utf-8'))))
    events = [json.loads(line) for line in raw['lifecycle_events'].splitlines()]
    terminals, findings = worker_signals(metadata, jobs, events, ids, run_id, end)
    definition = validate_rule({'profile': PROFILE, 'window_ms': width, 'deadline_ms': deadline_ms,
                                'acceptance_deadline_ms': acceptance_deadline_ms, 'lateness_ms': lateness_ms,
                                'success_percent': 95, 'min_samples': 1,
                                'scenarios': [{'name': run_id, 'count': len(ids)}]})
    horizon = frontier(definition, end)
    if horizon >= 2**63:
        raise ValueError('Evaluation frontier exceeds supported time range')
    fingerprints = {key: sha256(content).hexdigest() for key, content in raw.items()}
    generation = digest(fingerprints)
    batch = batch_for(PROFILE, ENVIRONMENT, [*rows, *terminals])
    output.mkdir(parents=True, exist_ok=False)
    received_ns = time.time_ns()
    with (output/'queue-capture.jsonl').open('x', encoding='utf-8') as capture:
        capture.write(json.dumps({'received_unix_ns': received_ns, 'otlp': MessageToDict(batch)}) + '\n')
    complete_through = max(horizon, received_ns)
    save_json(output/'queue-source.json', {'capture': 'queue-capture.jsonl', 'generation': generation,
                                          'complete_through_ns': complete_through})
    save_json(output/'provenance.json', {'run_id': run_id, 'input_sha256': fingerprints,
                                        'findings': findings, 'received_ns': received_ns,
                                        'generation': generation, 'completion_basis': 'observed_worker_completion'})
    save_json(output/'manifest.json', {'rules': [{'rule': PROFILE, 'version': 'v1', 'definition': definition}],
                                      'windows': [{'rule': PROFILE, 'scope': {'environment': ENVIRONMENT,
                                                   'workload': PROFILE, 'run': digest(run_id)},
                                                   'source': 'queue-source.json', 'scenario': run_id,
                                                   'start_ns': start, 'end_ns': end, 'alerting': False}]})
    return {'manifest': str(output/'manifest.json'), 'complete_through_ns': complete_through}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--attempts', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--deadline-ms', type=int, default=1000)
    parser.add_argument('--acceptance-deadline-ms', type=int, default=500)
    parser.add_argument('--lateness-ms', type=int, default=5000)
    args = parser.parse_args()
    try:
        result = materialize(args.run_dir, args.attempts, args.out, args.deadline_ms,
                             args.acceptance_deadline_ms, args.lateness_ms)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'Native queue import failed: {error}', file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
