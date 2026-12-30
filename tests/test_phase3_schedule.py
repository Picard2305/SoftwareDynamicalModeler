from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import pytest

from pilot.telemetry import read_capture


CAPTURES = Path(__file__).resolve().parents[1] / 'captures'
PILOTS = ('pilot-collector-5000ms', 'queue-pilot-v1')
HORIZON = 2_000_000_000_000_000_000


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, data):
    path.write_text(json.dumps(data), encoding='utf-8')
    return path


def command(db, *args, check=True):
    result = subprocess.run(
        [sys.executable, '-B', '-m', 'evaluator', '--db', str(db), *map(str, args)],
        capture_output=True, text=True, timeout=30,
    )
    if check:
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)
    return result


def fixture_manifest(tmp_path, names=PILOTS):
    rules, windows, expected = [], [], {}
    for name in names:
        capture = CAPTURES / name
        rule = read(capture / 'contract.json')
        kind = 'queue' if rule.get('workload') == 'queue_report' else 'http'
        rules.append({'rule': kind, 'version': 'v1', 'definition': rule})
        source = write(tmp_path / f'{kind}.json', {
            'capture': str(capture / 'otlp.jsonl'), 'complete_through_ns': HORIZON,
        })
        seals = {row['scenario']: row for row in read_capture(capture / 'otlp.jsonl')
                 if row['kind'] in ('window', 'queue_window')}
        for result in read(capture / 'results.json'):
            scenario = result['scenario']
            seal = seals[scenario]
            entry = {'rule': kind, 'scope': {'environment': 'local', 'workload': kind},
                     'source': str(source), 'scenario': scenario,
                     'start_ns': seal['start_ns'], 'end_ns': seal['end_ns']}
            identity = [kind, entry['scope'], entry['start_ns'], entry['end_ns']]
            canonical = json.dumps(identity, sort_keys=True, separators=(',', ':'))
            expected[hashlib.sha256(canonical.encode()).hexdigest()] = result
            windows.append(entry)
    return {'rules': rules, 'windows': windows}, expected


def waiting_worker(db, now, ready, release):
    program = '''
import sys, time
from pathlib import Path
from evaluator.scheduler import Scheduler
from evaluator.store import RunStore

db, now, ready, release = sys.argv[1:]
def pause(claim):
    marker = Path(ready).with_suffix('.tmp')
    marker.write_text(claim['run_id'] + '/' + claim['slot'])
    marker.replace(ready)
    while not Path(release).exists():
        time.sleep(.01)

Scheduler(RunStore(db), clock=lambda: int(now), before_publish=pause).tick(limit=1)
'''
    return subprocess.Popen([sys.executable, '-B', '-c', program, str(db), str(now),
                             str(ready), str(release)])


def wait_for_claim(worker, ready):
    until = time.monotonic() + 10
    while not ready.exists() and worker.poll() is None and time.monotonic() < until:
        time.sleep(.01)
    assert ready.exists(), f'No committed claim, worker exit {worker.poll()}'
    return ready.read_text().split('/')


def test_both_pilots_recover_overlapping_runs_and_replay(tmp_path):
    manifest, expected = fixture_manifest(tmp_path)
    db = tmp_path / 'runs.sqlite'
    paths = write(tmp_path / 'schedule.json', manifest)
    assert set(command(db, 'register', paths)) == set(expected)
    first_due = min(window['end_ns'] for window in manifest['windows'])
    assert any(window['end_ns'] > first_due for window in manifest['windows'])
    ready, release = tmp_path / 'crash-claim', tmp_path / 'crash-release'
    first = waiting_worker(db, first_due, ready, release)
    try:
        interrupted_id, interrupted_slot = wait_for_claim(first, ready)
        assert interrupted_slot == 'provisional'
        first.kill()
    finally:
        if first.poll() is None:
            first.kill()
        first.wait(timeout=10)

    ready, release = tmp_path / 'overlap-claim', tmp_path / 'overlap-release'
    resumed = waiting_worker(db, HORIZON, ready, release)
    try:
        run_id, slot = wait_for_claim(resumed, ready)
        assert (run_id, slot) == (interrupted_id, interrupted_slot)
        command(db, 'tick', '--now-ns', HORIZON + 120_000_000_000, '--limit', 100)
        published = command(db, 'inspect', run_id)
        release.touch()
        assert resumed.wait(timeout=10) == 0
        assert command(db, 'inspect', run_id) == published
        assert [a['outcome'] for a in published['jobs']['provisional']['attempts']] == [
            'expired', 'expired', 'succeeded',
        ]
    finally:
        if resumed.poll() is None:
            resumed.kill()
        resumed.wait(timeout=10)

    records = command(db, 'inspect')
    assert len(records) == len(expected)
    assert {row['run_id'] for row in records} == set(expected)
    for row in records:
        assert set(row['results']) == {'provisional', 'final'}
        for revision, stored in row['results'].items():
            assert command(db, 'replay', row['run_id'], revision) == stored
        final = row['results']['final']
        assert final['evaluation'] == expected[row['run_id']]
        assert final['evidence']
        assert row['results']['provisional']['verdict'] == 'insufficient_evidence'
    with closing(sqlite3.connect(db)) as connection:
        persisted = connection.execute('SELECT run_id,slot,COUNT(*) FROM results GROUP BY run_id,slot').fetchall()
    assert set(persisted) == {(run_id, slot, 1) for run_id in expected for slot in ('provisional', 'final')}
    for capture, key in zip(PILOTS, ('checks', 'scenarios')):
        oracle = read(CAPTURES / capture / 'audit.json')[key]
        actual = {row['scenario']: row['results']['final'] for row in records
                  if row['rule'] == ('http' if key == 'checks' else 'queue')}
        for row in oracle:
            assert not row['discrepancies'] and not row['false_pass']
            assert actual[row['scenario']]['verdict'] == row['expected_verdict']


def test_retry_budget_survives_restart_and_operator_retry(tmp_path):
    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    manifest['windows'] = manifest['windows'][:1]
    source = Path(manifest['windows'][0]['source'])
    descriptor = read(source)
    write(source, {**descriptor, 'complete_through_ns': 0})
    db = tmp_path / 'runs.sqlite'
    [run_id] = command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    for offset in (0, 10, 20, 30):
        command(db, 'tick', '--now-ns', HORIZON + offset * 1_000_000_000)
    exhausted = command(db, 'inspect', run_id)
    assert exhausted['results'] == {}
    assert exhausted['jobs']['final']['state'] == 'exhausted'
    assert len(exhausted['jobs']['final']['attempts']) == 3
    write(source, descriptor)
    command(db, 'retry', run_id, 'final', '--now-ns', HORIZON + 31_000_000_000)
    command(db, 'tick', '--now-ns', HORIZON + 31_000_000_000)
    result = command(db, 'inspect', run_id)
    assert set(result['results']) == {'final'}
    assert len(result['jobs']['final']['attempts']) == 4
    assert result['jobs']['final']['retries'] == [HORIZON + 31_000_000_000]


def test_frozen_snapshot_replays_after_source_replacement(tmp_path):
    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    manifest['windows'] = manifest['windows'][:1]
    db = tmp_path / 'runs.sqlite'
    [run_id] = command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    command(db, 'tick', '--now-ns', HORIZON)
    Path(manifest['windows'][0]['source']).unlink()
    final = command(db, 'inspect', run_id)['results']['final']
    assert command(db, 'replay', run_id, 'final') == final
    assert final['rule_version'] == 'v1' and final['evaluator_build']
    assert final['snapshot_digest'] and final['evidence']


@pytest.mark.parametrize('capture,scenario,expected', [
    ('queue-pilot-outage-v1', 'collector_recovery', 'pass'),
    ('queue-pilot-outage-v1', 'collector_post_cutoff', 'insufficient_evidence'),
    ('collector-outage-post-5000ms/control', None, 'pass'),
    ('collector-outage-post-5000ms/outage', None, 'insufficient_evidence'),
])
def test_delayed_and_missing_evidence_across_both_pilots(tmp_path, capture, scenario, expected):
    manifest, _ = fixture_manifest(tmp_path, [capture])
    if scenario:
        manifest['windows'] = [w for w in manifest['windows'] if w['scenario'] == scenario]
    db = tmp_path / 'runs.sqlite'
    [run_id] = command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    command(db, 'tick', '--now-ns', HORIZON)
    revisions = command(db, 'inspect', run_id)['results']
    assert revisions['provisional']['verdict'] == 'insufficient_evidence'
    assert revisions['final']['verdict'] == expected
    if expected == 'insufficient_evidence':
        assert revisions['final']['quality']['reasons']
        original = Path(manifest['windows'][0]['source'])
        write(original, {**read(original), 'capture': str(CAPTURES / capture / 'at-cutoff' / 'otlp.jsonl')})
        command(db, 'tick', '--now-ns', HORIZON + 1)
        assert command(db, 'replay', run_id, 'final') == revisions['final']
        cutoff_db = tmp_path / 'cutoff.sqlite'
        assert command(cutoff_db, 'register', tmp_path / 'schedule.json') == [run_id]
        command(cutoff_db, 'tick', '--now-ns', HORIZON)
        at_cutoff = command(cutoff_db, 'inspect', run_id)['results']['final']
        assert at_cutoff['evaluation'] == revisions['final']['evaluation']


@pytest.mark.parametrize('capture', PILOTS)
def test_legacy_cli_keeps_both_pilot_contracts(capture):
    for action in ('validate', 'evaluate', 'replay', 'audit'):
        result = subprocess.run([sys.executable, '-B', '-m', 'pilot.evaluate', action,
                                 str(CAPTURES / capture)], capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stderr
        parsed = json.loads(result.stdout)
        if action == 'evaluate':
            assert parsed == read(CAPTURES / capture / 'results.json')
        if action == 'replay':
            assert all(parsed.values())
