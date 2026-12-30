import json
import subprocess
import sys
from contextlib import closing
import sqlite3
from urllib.request import Request, urlopen

import pytest

from phase4_fixtures import outcomes
from test_phase3_schedule import command, write
from test_phase4_api_queue import END, evaluate


def test_scorecard_distinguishes_workload_errors_from_missing_evidence():
    from evaluator.scorecard import summarize

    rows = [
        {'expected': 'insufficient_evidence', 'truth': 'pass', 'observed': 'insufficient_evidence'},
        {'expected': 'fail', 'truth': 'fail', 'observed': 'pass', 'predefined_fault': True, 'delay_ns': 11},
    ]
    report = summarize(rows)
    assert report['agreement'] == report['insufficient'] == report['false_passes'] == 1
    assert report['false_failures'] == 0 and report['p95_verdict_delay_ns'] == 11


def test_release_scorecard_compares_independent_verdicts(tmp_path):
    _, records = outcomes('response')
    observed = evaluate(tmp_path, 'microservices', records)
    db = tmp_path / 'runs.sqlite'
    oracle = {'cases': [{'run_id': observed['run_id'], 'expected_verdict': 'pass',
                         'workload_verdict': 'pass', 'predefined_fault': True}]}
    audit = write(tmp_path / 'release.json', oracle)
    clean = command(db, 'profile-audit', audit)
    assert clean['count'] == clean['agreement'] == 1
    assert clean['false_passes'] == 0
    assert clean['p95_verdict_delay_ns'] > 0
    oracle['cases'][0]['workload_verdict'] = 'fail'
    result = command(db, 'profile-audit', write(audit, oracle), check=False)
    assert result.returncode == 1
    assert json.loads(result.stdout)['false_passes'] == 1
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.execute('DELETE FROM results')
        connection.execute('DELETE FROM attempts')
        connection.execute('DELETE FROM jobs')
    missing = command(db, 'profile-audit', audit, check=False)
    assert missing.returncode == 1
    assert json.loads(missing.stdout)['cases'][0]['observed'] == 'missing'


@pytest.mark.parametrize('profile,kind', [
    ('api_queue', 'child_result'), ('microservices', 'response'), ('batch', 'manifest'),
    ('streaming', 'watermark'), ('serverless', 'trigger_result'), ('edge', 'upload'),
])
def test_profile_records_traverse_real_otlp_receiver(tmp_path, profile, kind):
    from evaluator.profile_transport import encode, read_profile_capture
    from pilot.telemetry import CaptureBackend, OTLP_CONTENT_TYPE

    _, records = outcomes(kind)
    path = tmp_path / 'otlp.jsonl'
    with CaptureBackend(path, 0) as backend:
        endpoint = f'http://127.0.0.1:{backend.server_port}/v1/logs'
        request = Request(endpoint, encode(profile, 'local', [row for _, row in records]),
                          {'Content-Type': OTLP_CONTENT_TYPE})
        with urlopen(request, timeout=5) as response:
            assert response.status == 200
    rows = list(read_profile_capture(path, profile, 'local'))
    assert [row['kind'] for row in rows] == [row['kind'] for _, row in records]
    assert all(row['received_ns'] >= END for row in rows)


def test_receiver_restart_reports_transport_and_usable_verdict_recovery(tmp_path):
    out = tmp_path / 'recovery'
    command = subprocess.run([sys.executable, '-B', '-m', 'pilot.profile_demo', '--out', str(out),
                              '--mode', 'recovery', '--profile', 'microservices'],
                             capture_output=True, text=True, timeout=30)
    assert command.returncode == 0, command.stdout + command.stderr
    summary = json.loads((out / 'summary.json').read_text(encoding='utf-8'))
    observation = summary['ingest_by_profile'][0]
    assert observation['failed_exports'] == 1
    assert 0 < observation['transport_recovery_ns'] <= summary['scorecard']['recovery_ns'][0]
