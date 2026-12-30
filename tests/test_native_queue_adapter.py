import json
import time
import csv
from datetime import UTC, datetime
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from experiments.queueing_demo.app import QueueingApp
from test_evaluator_integration import cli, evaluator


def client_attempt(app, job_id, attempt):
    payload = {'run_id': app.run_id, 'job_id': job_id, 'job_type': 'cpu',
               'submitted_at': datetime.now(UTC).isoformat()}
    request = Request(f'{app.base_url}/jobs', json.dumps(payload).encode(),
                      {'Content-Type': 'application/json'})
    offered = time.time_ns()
    offered_monotonic = time.monotonic_ns()
    try:
        with urlopen(request, timeout=5) as response:
            status = response.status
    except HTTPError as error:
        with error:
            status = error.code
    return {'job_id': job_id, 'attempt': attempt, 'offered_ns': offered,
            'observed_ns': time.time_ns(), 'http_status': status,
            'offered_monotonic_ns': offered_monotonic, 'observed_monotonic_ns': time.monotonic_ns()}


@pytest.mark.parametrize('fault', ['none', 'lost_terminal', 'contradictory_terminal'])
def test_queue_demo_import_keeps_acknowledgment_and_worker_observation_separate(tmp_path, fault):
    run_dir = tmp_path / 'native run'
    derived = tmp_path / 'derived evaluator output'

    def process(job):
        if job['job_id'] == 'failed':
            raise ValueError('synthetic worker failure')

    app = QueueingApp(port=0, run_id='synthetic-evaluator-test', output_dir=run_dir, processor=process)
    app.start()
    try:
        window_start = time.time_ns()
        attempts = [client_attempt(app, 'ok', 1), client_attempt(app, 'failed', 1),
                    client_attempt(app, 'ok', 2)]
    finally:
        assert app.stop()
    assert [row['http_status'] for row in attempts[:2]] == [202, 202]
    assert attempts[2]['http_status'] != 202

    if fault == 'lost_terminal':
        original_events = run_dir / 'lifecycle-events.jsonl'
        rows = [json.loads(line) for line in original_events.read_text(encoding='utf-8').splitlines()]
        original_events.write_text(''.join(json.dumps(row) + '\n' for row in rows
                                           if row['event_type'] != 'service_completed'), encoding='utf-8')
    if fault == 'contradictory_terminal':
        jobs = run_dir / 'jobs.csv'
        with jobs.open(newline='', encoding='utf-8') as stream:
            reader = csv.DictReader(stream)
            fields, rows = reader.fieldnames, list(reader)
        for row in rows:
            if row['job_id'] == 'ok':
                row['result'] = 'processing_error'
        with jobs.open('w', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    before = {file.name: file.read_bytes() for file in run_dir.iterdir() if file.is_file()}
    ledger = tmp_path / 'caller.json'
    ledger.write_text(json.dumps({'schema': 1, 'run_id': app.run_id,
                                 'window_start_ns': window_start, 'window_ms': 5000,
                                 'attempts': attempts}), encoding='utf-8')
    imported = json.loads(cli('pilot.native_queue', '--run-dir', run_dir, '--attempts', ledger,
                              '--out', derived, '--deadline-ms', 3000,
                              '--acceptance-deadline-ms', 3000).stdout)
    assert before == {file.name: file.read_bytes() for file in run_dir.iterdir() if file.is_file()}
    database = derived / 'evaluator.sqlite'
    [run_id] = evaluator(database, 'register', derived / 'manifest.json')
    assert evaluator(database, 'register', derived / 'manifest.json') == [run_id]
    evaluator(database, 'tick', '--now-ns', imported['complete_through_ns'])
    final = evaluator(database, 'replay', run_id, 'final')
    measurements = final['measurements']
    assert measurements['acceptance']['eligible'] == measurements['acceptance']['good'] == 2
    completion = measurements['completion']
    assert completion['basis'] == 'observed_worker_completion'
    if fault != 'none':
        assert completion['verdict'] == 'insufficient_evidence'
    else:
        assert completion['eligible'] == 2 and completion['good'] == 1
        assert completion['verdict'] == 'fail'
    assert cli('pilot.native_queue', '--run-dir', run_dir, '--attempts', ledger,
               '--out', derived, check=False).returncode != 0


@pytest.mark.parametrize(('lower','upper','expected'), [
    (90, 100, True), (101, 110, False), (90, 110, None),
])
def test_observed_completion_is_held_when_bounds_straddle_deadline(lower, upper, expected):
    from evaluator.profiles import timely_worker_completion

    assert timely_worker_completion('success', lower, upper, 100) is expected


def test_worker_duration_bounds_require_a_shared_native_clock_domain():
    from pilot.native_queue import duration_bounds

    enqueue = {'clock_domain_id': 'app', 'monotonic_ns_lower': 100, 'monotonic_ns_upper': 110}
    terminal = {'clock_domain_id': 'app', 'monotonic_ns': 180}
    assert duration_bounds(enqueue, terminal) == (70, 80)
    assert duration_bounds(enqueue, {**terminal, 'clock_domain_id': 'other'}) is None


def test_synthetic_native_smoke_is_runnable_from_the_repository_root(tmp_path):
    output = tmp_path / 'native smoke'
    summary = json.loads(cli('pilot.native_queue_demo', '--out', output).stdout)
    assert summary['paging_enabled'] is False
    assert summary['acceptance']['good'] == 2 and summary['acceptance']['verdict'] == 'pass'
    assert summary['completion']['good'] == 1 and summary['completion']['verdict'] == 'fail'
    assert (output / 'queue-app' / 'lifecycle-events.jsonl').is_file()
    assert (output / 'caller.json').is_file()
