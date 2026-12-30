import base64
from contextlib import contextmanager
import json
import threading
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest

from test_phase3_schedule import HORIZON, PILOTS, command, fixture_manifest, write


def scope_argument(window):
    return json.dumps(window['scope'])


@contextmanager
def server(db):
    from evaluator.operator import make_server
    from evaluator.store import RunStore

    with make_server(RunStore(db), 'secret', port=0) as http:
        worker = threading.Thread(target=http.serve_forever, kwargs={'poll_interval': .01})
        worker.start()
        try:
            yield f'http://127.0.0.1:{http.server_port}'
        finally:
            http.shutdown()
            worker.join(timeout=5)


def get(base, path, *, authorized=True):
    headers = {}
    if authorized:
        headers['Authorization'] = 'Basic ' + base64.b64encode(b'operator:secret').decode()
    with urlopen(Request(base + path, headers=headers), timeout=10) as response:
        body = response.read().decode()
        return json.loads(body) if response.headers.get_content_type() == 'application/json' else body


def test_stage_activate_and_rollback_rule_at_window_boundary(tmp_path):
    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    manifest['windows'] = manifest['windows'][:3]
    first, second, third = manifest['windows']
    db = tmp_path / 'runs.sqlite'
    first_id, second_id, third_id = command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    now = first['end_ns']
    assert now < second['start_ns']
    command(db, 'tick', '--now-ns', now)
    changed = {**manifest['rules'][0]['definition'], 'p95_ms': 1}
    command(db, 'stage', 'http', 'v2', write(tmp_path / 'changed.json', changed))
    for version, boundary in [('v2', second['start_ns']), ('v1', third['start_ns'])]:
        for _ in range(2):
            command(db, 'activate', 'http', version, scope_argument(first), boundary,
                    '--now-ns', now, '--operator', 'test-ops')
    assert [row['version'] for row in command(db, 'rollouts', 'http', scope_argument(first))] == ['v1', 'v2', 'v1']
    command(db, 'tick', '--now-ns', HORIZON)
    before = command(db, 'inspect', first_id)
    preview = command(db, 'preview', first_id, 'final', 'v2')
    assert preview['verdict'] == 'fail' and preview['rule_version'] == 'v2'
    assert command(db, 'inspect', first_id) == before
    for run_id, version in [(first_id, 'v1'), (second_id, 'v2'), (third_id, 'v1')]:
        assert command(db, 'replay', run_id, 'final')['rule_version'] == version


def test_run_history_api_and_dashboard_evidence(tmp_path):
    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    first = manifest['windows'][0]
    db = tmp_path / 'runs.sqlite'
    run_id, *_ = command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    command(db, 'tick', '--now-ns', first['end_ns'])
    with server(db) as base:
        with pytest.raises(HTTPError) as denied:
            get(base, '/api/runs', authorized=False)
        assert denied.value.code == 401
        [row] = get(base, '/api/runs?finality=provisional')['items']
        assert row['run_id'] == run_id
        assert row['latest']['finality'] == 'provisional'
        assert 'Provisional' in get(base, '/')
        command(db, 'tick', '--now-ns', HORIZON)
        path = f'/api/runs/{run_id}'
        detail = get(base, path)
        assert set(detail['results']) == {'provisional', 'final'}
        assert 'source' not in detail
        final = get(base, path + '/revisions/final')
        link = final['evidence'][0]['href']
        assert get(base, link)['record']['kind'] == final['evidence'][0]['kind']
        assert 'Supporting evidence' in get(base, f'/runs/{run_id}')


def test_deployment_comparison_reports_exposure_and_traffic_mix(tmp_path):
    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    manifest['windows'] = manifest['windows'][:4]
    for window, deployment, traffic in zip(manifest['windows'],
                                            ['old', 'old', 'new', 'new'], ['standard', 'heavy', 'standard', None]):
        window['deployment'] = deployment
        if traffic:
            window['traffic_class'] = traffic
    db = tmp_path / 'runs.sqlite'
    command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    command(db, 'tick', '--now-ns', HORIZON)
    query = urlencode({'baseline': 'old', 'candidate': 'new', 'start_ns': 1, 'end_ns': HORIZON, 'rule': 'http'})
    with server(db) as base:
        comparison = get(base, '/api/comparisons?' + query)
        baseline, candidate = comparison['baseline'], comparison['candidate']
        assert baseline['window_seconds'] == 4
        assert baseline['eligible'] == baseline['observed'] == 144
        assert baseline['traffic_mix']['heavy']['share'] == pytest.approx(120 / 144)
        assert candidate['traffic_mix']['unclassified']['eligible'] == 24
        assert candidate['coverage_percent'] == 100 and not comparison['issues']
        page = get(base, '/comparisons?' + query)
        assert 'Window-seconds' in page and 'unclassified' in page
