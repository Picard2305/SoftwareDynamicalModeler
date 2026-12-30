"""Reproducible profile fixtures, governed OTLP capture, and local capacity measurement."""

import argparse
from collections import Counter
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import sqlite3
import sys
import time
from urllib.request import Request, urlopen
from urllib.error import URLError

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceResponse

from evaluator.lifecycle import Lifecycle
from evaluator.notifications import Notifications, TestInbox
from evaluator.operations import Operations
from evaluator.operator_queries import OperatorQueries
from evaluator.profile_transport import ManagedCapture, encode
from evaluator.profiles import MS, PROFILE_SIGNALS
from evaluator.rules import Rollouts
from evaluator.scheduler import Scheduler
from evaluator.scorecard import audit
from evaluator.store import RunStore
from pilot.telemetry import OTLP_CONTENT_TYPE


PROFILES = ('api_queue', *PROFILE_SIGNALS)
WINDOW_MS = 100
DEADLINE_MS = 1000
ALLOWANCE_MS = 5000


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True), encoding='utf-8')


def scope_for(profile):
    return {'environment': 'local', 'workload': profile}


def record(kind, case, at, **fields):
    return {'kind': kind, 'scenario': case, 'event_ns': at, 'observed_ns': at, **fields}


def work_ledger(profile, case, start, injection):
    """Generate workload facts before choosing what the pipeline publishes."""
    end = start + WINDOW_MS * MS
    units = [{'id': f'unit-{index}', 'started': start + index * MS,
              'finished': start + (index + 10) * MS,
              'successful': injection != 'workload_fault' or index != 3} for index in range(4)]
    return {'profile': profile, 'case': case, 'start': start, 'end': end, 'units': units,
            'injection': injection, 'faulted': any(not unit['successful'] for unit in units)}


def signal_records(work):
    profile, case, start, end = (work[key] for key in ('profile', 'case', 'start', 'end'))
    units = work['units']
    identities = [unit['id'] for unit in units]
    rows = [record('inventory', case, end, ids=identities, start_ns=start, end_ns=end)]
    kind, secondary = ('child_result', 'accepted_inventory') if profile == 'api_queue' else PROFILE_SIGNALS[profile][1:]
    if secondary:
        rows.append(record(secondary, case, end, ids=identities))
    for index, unit in enumerate(units):
        identity = unit['id']
        admitted, completed = unit['started'], unit['finished']
        status = 'success' if unit['successful'] else 'failure'
        deadline = admitted + DEADLINE_MS * MS
        admission = {'operation_id': identity}
        if profile == 'batch':
            admission['due_ns'] = deadline
        rows.append(record('admission', case, admitted, **admission))
        outcome = {'operation_id': identity, 'outcome': status}
        if profile == 'api_queue':
            rows.extend([
                record('api_result', case, admitted + MS, operation_id=identity, attempt=1, outcome='success'),
                record('accepted', case, admitted, operation_id=identity, required=['report']),
            ])
            outcome['part'] = 'report'
        elif profile == 'batch':
            outcome['valid'] = unit['successful']
        elif profile == 'streaming':
            outcome.update(watermark_ns=end - MS, expected_count=10,
                           delivered_count=10 if unit['successful'] else 9,
                           latest_input_ns=admitted, latest_output_ns=end)
            completed = end
        elif profile == 'edge':
            outcome['clock_skew_ns'] = 0
        if work['injection'] == 'telemetry_loss' and index == len(units) - 1:
            continue
        rows.append(record(kind, case, completed, **outcome))
    return rows


def post(endpoint, profile, rows, *, timeout=10):
    payload = encode(profile, 'local', rows)
    request = Request(endpoint, payload, {'Content-Type': OTLP_CONTENT_TYPE})
    with urlopen(request, timeout=timeout) as response:
        acknowledgement = ExportLogsServiceResponse.FromString(response.read())
        if response.status != 200 or acknowledgement.partial_success.rejected_log_records:
            raise RuntimeError('Managed receiver did not accept the fixture batch')
    return len(payload)


def metrics(samples):
    keys = ('records', 'wire_bytes', 'records_accepted', 'capture_bytes', 'evaluation_ns', 'windows')
    return {**{key: sum(sample.get(key, 0) for sample in samples) for key in keys},
            'label_cardinality': {'profile': len({row['profile'] for row in samples}), 'environment': 1}}


def ingest(profile, ledgers, store, directory, collector_endpoint=None, *, cadence=0, recovery=False):
    path = directory / f'{profile}.jsonl'
    operation = Operations(store)
    wire_bytes = count = 0
    began = time.perf_counter_ns()
    port = 14319 if collector_endpoint else 0
    observation = {}
    if recovery:
        with ManagedCapture(path, port, profile, 'local', operation) as stopped:
            port = stopped.server_port
        interrupted = time.time_ns()
        try:
            post(f'http://127.0.0.1:{port}/v1/logs', profile, signal_records(ledgers[0]), timeout=.2)
        except URLError:
            observation = {'failed_exports': 1, 'interruption_ns': interrupted}
        else:
            raise RuntimeError('Expected the stopped local receiver to reject the export')
    with ManagedCapture(path, port, profile, 'local', operation) as receiver:
        endpoint = collector_endpoint or f'http://127.0.0.1:{receiver.server_port}/v1/logs'
        for index in range(0, len(ledgers), 20):
            if index and cadence:
                time.sleep(cadence)
            records = [row for work in ledgers[index:index + 20] for row in signal_records(work)]
            wire_bytes += post(endpoint, profile, records)
            if recovery and index == 0:
                observation['transport_recovery_ns'] = time.time_ns() - interrupted
            count += len(records)
    return {'profile': profile, 'records': count, 'records_accepted': count, 'wire_bytes': wire_bytes,
            'capture_bytes': path.stat().st_size, 'ingest_ns': time.perf_counter_ns() - began, **observation}


def schedule_inputs(directory, ledgers, rules_per_profile, horizon):
    rules, windows = [], []
    for profile, workloads in ledgers.items():
        source = directory / f'{profile}-source.json'
        save(source, {'capture': f'{profile}.jsonl', 'complete_through_ns': horizon, 'generation': 'demo-v1'})
        for ordinal in range(rules_per_profile):
            rule_id = f'{profile}-{ordinal}'
            definition = {'profile': profile, 'window_ms': WINDOW_MS, 'deadline_ms': DEADLINE_MS,
                          'acceptance_deadline_ms': 100, 'lateness_ms': ALLOWANCE_MS, 'success_percent': 95,
                          'min_samples': 4, 'scenarios': [{'name': work['case'], 'count': 4} for work in workloads]}
            rules.append({'rule': rule_id, 'version': 'v1', 'definition': definition})
            windows.extend({'rule': rule_id, 'scope': scope_for(profile), 'source': source.name,
                            'scenario': work['case'], 'start_ns': work['start'], 'end_ns': work['end'],
                            'deployment': 'first' if index % 2 == 0 else 'second',
                            'alerting': ordinal == 0} for index, work in enumerate(workloads))
    return {'rules': rules, 'windows': windows}


def benchmark_environment(collector):
    return {'platform': platform.platform(), 'cpu_count': os.cpu_count(), 'processor': platform.processor(),
            'python': platform.python_version(), 'sqlite': sqlite3.sqlite_version,
            'protobuf': version('protobuf'), 'collector_endpoint': collector}


def drain_backlog(scheduler, query, path, start, end):
    began = time.perf_counter_ns()
    backlog, queries = [], Counter()
    wal = path.with_name(path.name + '-wal')
    peak_wal = 0
    while (tick := scheduler.tick(limit=128))['claimed']:
        backlog.append({'elapsed_ns': time.perf_counter_ns() - began, **tick})
        peak_wal = max(peak_wal, wal.stat().st_size if wal.exists() else 0)
        query.list_runs({'limit': '10'})
        queries['list'] += 1
        query.comparison({'baseline': 'first', 'candidate': 'second', 'start_ns': str(start), 'end_ns': str(end)})
        queries['comparison'] += 1
    return {'evaluation_ns': time.perf_counter_ns() - began, 'backlog_observations': backlog,
            'peak_sampled_wal_bytes': peak_wal, 'queries': queries}


def scorecard_cases(run_ids, windows, ledgers, transport):
    exam = []
    for run_id, window in zip(run_ids, windows, strict=True):
        profile = window['scope']['workload']
        work = ledgers[profile][int(window['scenario'].split('-')[-1])]
        truth = 'fail' if work['faulted'] else 'pass'
        expected = 'insufficient_evidence' if work['injection'] == 'telemetry_loss' else truth
        entry = {'run_id': run_id, 'workload_verdict': truth, 'expected_verdict': expected,
                 'predefined_fault': work['injection'] != 'healthy'}
        if work['case'] == 'window-0' and window['alerting'] and 'interruption_ns' in transport[profile]:
            entry.update({key: transport[profile][key] for key in ('interruption_ns', 'transport_recovery_ns')})
        exam.append(entry)
    return exam


def review_threshold(store, scheduler, cases, query, query_counts):
    candidate = next((case for case in cases if case['expected_verdict'] == 'fail'), None)
    if candidate is None:
        return None
    run_id = candidate['run_id']
    view = store.inspect(run_id)
    original = store.revision(run_id, 'final')['definition']
    rollouts = Rollouts(store)
    rollouts.stage(view['rule'], 'candidate', {**original, 'success_percent': 75})
    comparison = rollouts.preview(scheduler, run_id, 'final', 'candidate')
    query.evidence(run_id, 'final', 0)
    query_counts['evidence'] += 1
    return {'run_id': run_id, 'baseline': view['results']['final']['verdict'],
            'candidate': comparison['verdict'], 'candidate_threshold_percent': 75}


def run(directory, profiles, windows_per_profile, rules_per_profile, mode, collector):
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    store = RunStore(directory / 'runs.sqlite')
    began = time.time_ns()
    offset = 1000 * MS if mode != 'backfill' else 3000 * MS
    ledgers = {profile: [work_ledger(profile, f'window-{index}', began - offset + index * MS,
                                   ('healthy', 'workload_fault', 'telemetry_loss')[index % 3])
                         for index in range(windows_per_profile)] for profile in profiles}
    save(directory / 'workload-ledger.json', ledgers)
    cadence = {'steady': .05, 'burst': .01}.get(mode, 0)
    measured = [ingest(profile, ledgers[profile], store, directory, collector, cadence=cadence,
                       recovery=mode == 'recovery')
                for profile in profiles]
    transport = {item['profile']: item for item in measured}
    before = max(work['end'] for workloads in ledgers.values() for work in workloads)
    horizon = before + (DEADLINE_MS + ALLOWANCE_MS) * MS
    scheduled = schedule_inputs(directory, ledgers, rules_per_profile, horizon)
    save(directory / 'schedule.json', scheduled)
    absolute = {**scheduled, 'windows': [{**row, 'source': str(directory / row['source'])}
                                         for row in scheduled['windows']]}
    run_ids = store.register(absolute)
    notifications = Notifications(store)
    lifecycle = Lifecycle(store)
    lifecycle.activate('shadow', 'local-demo', {'retention_days': 30, 'delivery': 'test'})
    for profile in profiles:
        notifications.route(f'{profile}-0', scope_for(profile), 'workload', 'demo-ops', 'reports', 'test')
        notifications.route(f'{profile}-0', scope_for(profile), 'quality', 'demo-ops', 'reports', 'test')
    real_publication = mode in ('steady', 'burst', 'recovery')
    if real_publication:
        time.sleep(max(0, horizon - time.time_ns()) / 1_000_000_000)
    scheduler = Scheduler(store, clock=time.time_ns if real_publication
                          else lambda: max(horizon, time.time_ns()))
    query = OperatorQueries(store)
    evaluation = drain_backlog(scheduler, query, store.path, began - offset, before)
    exam = scorecard_cases(run_ids, scheduled['windows'], ledgers, transport)
    save(directory / 'oracle.json', {'cases': exam})
    score = audit(store, exam)
    inbox = TestInbox(directory / 'test-inbox.sqlite')
    while True:
        delivery = notifications.dispatch(inbox, limit=128)
        if not delivery['consumed'] and not delivery['delivered']:
            break
    shadow = review_threshold(store, scheduler, exam, query, evaluation['queries'])
    lifecycle.checkpoint()
    result = {'environment': benchmark_environment(collector), 'mode': mode, 'profiles': list(profiles),
              'windows_per_profile': windows_per_profile, 'rules_per_profile': rules_per_profile,
              'rules': len(scheduled['rules']), **evaluation,
              'ingest_by_profile': measured, 'scorecard': score, 'shadow': shadow,
              'test_receipts': len(inbox.receipts()), 'paging_enabled': False,
              'elapsed_ns': time.time_ns() - began, 'sqlite_bytes': store.path.stat().st_size,
              'configured_inter_batch_s': cadence,
              'query_comparison_window_count': len(run_ids),
              'time_basis': ('synthetic event timestamps, real publication clock' if real_publication
                             else 'synthetic event timestamps and scheduled frontier, real process durations'),
              **metrics([*measured, {'profile': profiles[0], 'evaluation_ns': evaluation['evaluation_ns'],
                                    'windows': len(run_ids)}])}
    save(directory / 'summary.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--profile', choices=PROFILES, action='append')
    parser.add_argument('--windows', type=int, default=3)
    parser.add_argument('--rules', type=int, default=1)
    parser.add_argument('--mode', choices=('demo', 'steady', 'burst', 'backfill', 'recovery'), default='demo')
    parser.add_argument('--collector-endpoint')
    args = parser.parse_args()
    if not 3 <= args.windows <= 300 or not 1 <= args.rules <= 4:
        parser.error('Choose 3–300 windows and 1–4 rules per profile')
    if args.mode == 'recovery' and args.collector_endpoint:
        parser.error('The receiver restart drill uses direct OTLP')
    selected = tuple(dict.fromkeys(args.profile or PROFILES))
    report = run(args.out, selected, args.windows, args.rules, args.mode, args.collector_endpoint)
    print(json.dumps({'summary': str(args.out / 'summary.json'), 'passes': report['scorecard']['passes']}))
    sys.exit(0 if report['scorecard']['passes'] else 1)


if __name__ == '__main__':
    main()
