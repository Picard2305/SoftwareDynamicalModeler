import json
import subprocess
import sys

from test_phase3_notifications import BASE, SECOND, alert_windows, route
from test_phase3_schedule import command, write


def test_shadow_config_disables_delivery_until_test_mode(tmp_path):
    db, inbox = tmp_path / 'runs.sqlite', tmp_path / 'inbox.sqlite'
    manifest = alert_windows(tmp_path, ['api_error_burst'])
    command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    route(db, 'workload')
    command(db, 'tick', '--now-ns', BASE + 100 * SECOND)
    for delivery in ('disabled', 'test'):
        policy = write(tmp_path / f'{delivery}.json', {'retention_days': 30, 'delivery': delivery})
        command(db, 'config', 'activate', delivery, '--file', policy, '--operator', 'test-ops')
        command(db, 'dispatch', '--inbox', inbox)
        assert len(command(db, 'receipts', '--inbox', inbox)) == (1 if delivery == 'test' else 0)


def test_demo_exercises_profiles_and_produces_independent_scorecard(tmp_path):
    directory = tmp_path / 'demo'
    result = subprocess.run([sys.executable, '-B', '-m', 'pilot.profile_demo', '--out', str(directory)],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    summary = json.loads((directory / 'summary.json').read_text(encoding='utf-8'))
    assert summary['scorecard']['passes']
    assert summary['scorecard']['false_passes'] == 0
    assert len(summary['scorecard']['profiles']) == 6
    assert summary['test_receipts'] > 0 and summary['paging_enabled'] is False


def test_benchmark_summary_uses_measured_samples_and_labels():
    from pilot.profile_demo import metrics

    result = metrics([{'profile': 'batch', 'records': 5, 'wire_bytes': 99, 'records_accepted': 4,
                       'capture_bytes': 200, 'evaluation_ns': 11, 'windows': 1}])
    assert result['records'] == 5 and result['records_accepted'] == 4
    assert result['wire_bytes'] == 99 and result['label_cardinality']['profile'] == 1
    assert result['evaluation_ns'] == 11
