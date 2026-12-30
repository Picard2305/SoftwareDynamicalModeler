from base64 import b64encode
from contextlib import contextmanager
import json
from threading import Thread
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest

from test_phase3_schedule import HORIZON, PILOTS, command, fixture_manifest, write
from test_phase3_notifications import alert_windows


def test_policy_rejects_unsigned_scope_bindings_and_outside_roots(tmp_path):
    from evaluator.access import SourcePolicy

    allowed = tmp_path / 'allowed'
    allowed.mkdir()
    descriptor = write(allowed / 'source.json', {'capture': 'events.jsonl'})
    scope = {'environment': 'local', 'workload': 'report'}
    policy = SourcePolicy([{'root': str(allowed), 'scope': scope}])
    assert policy.resolve(descriptor, scope) == descriptor
    for path, identity in [(descriptor, {'environment': 'foreign'}), (tmp_path / 'outside.json', scope)]:
        with pytest.raises(ValueError, match='approved source root'):
            policy.resolve(path, identity)


def request(base, path, actor):
    credential = b64encode(f'{actor}:fixture-password'.encode()).decode()
    with urlopen(Request(base + path, headers={'Authorization': f'Basic {credential}'}), timeout=5) as response:
        return json.load(response)


@contextmanager
def governed_server(store, roles):
    from evaluator.access import AccessPolicy
    from evaluator.operator import make_server

    policy = AccessPolicy(roles, secrets={actor.upper(): 'fixture-password' for actor in roles})
    with make_server(store, None, port=0, policy=policy) as listener:
        worker = Thread(target=listener.serve_forever, kwargs={'poll_interval': .02})
        worker.start()
        try:
            yield f'http://127.0.0.1:{listener.server_port}'
        finally:
            listener.shutdown()
            worker.join()


def test_reader_scope_and_evidence_are_checked_on_every_request(tmp_path):
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path, PILOTS)
    chosen = [next(row for row in manifest['windows'] if row['rule'] == name) for name in ('http', 'queue')]
    manifest['windows'] = chosen
    db = tmp_path / 'runs.sqlite'
    http_run, queue_run = command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    command(db, 'tick', '--now-ns', HORIZON)
    def role(actor, permissions, scope):
        return {'permissions': permissions, 'scopes': [scope], 'secret_env': actor.upper()}
    roles = {'reader': role('reader', ['summary'], chosen[0]['scope']),
             'investigator': role('investigator', ['summary', 'evidence'], chosen[0]['scope']),
             'other': role('other', ['summary', 'evidence'], chosen[1]['scope'])}
    with governed_server(RunStore(db), roles) as base:
        rows = request(base, '/api/runs', 'reader')['items']
        assert [row['run_id'] for row in rows] == [http_run]
        with pytest.raises(HTTPError) as denied:
            request(base, f'/api/runs/{queue_run}', 'reader')
        assert denied.value.code == 404
        href = request(base, f'/api/runs/{http_run}/revisions/final', 'investigator')['evidence'][0]['href']
        assert request(base, href, 'investigator')['record']
        for actor in ('reader', 'other'):
            with pytest.raises(HTTPError) as denied:
                request(base, href, actor)
            assert denied.value.code == 404
        with pytest.raises(HTTPError) as denied:
            request(base, '/api/status', 'reader')
        assert denied.value.code == 404
    audit = command(db, 'audit-history')
    assert [(row['actor'], row['outcome']) for row in audit] == [
        ('investigator', 'served'), ('reader', 'denied'), ('other', 'denied'),
    ]


def test_governed_history_and_comparisons_scope_before_pagination_and_totals(tmp_path):
    from evaluator.store import RunStore

    manifest = alert_windows(tmp_path, ['api_error_burst', 'api_error_burst', 'baseline', 'baseline'])
    left = {**manifest['windows'][0]['scope'], 'tenant': 'left'}
    right = {**left, 'tenant': 'right'}
    for window, scope, deployment in zip(manifest['windows'], [left, right, left, right],
                                        ['old', 'old', 'new', 'new'], strict=True):
        window.update(scope=scope, deployment=deployment, traffic_class=scope['tenant'])

    db = tmp_path / 'runs.sqlite'
    left_failure, right_failure, left_recovery, right_recovery = command(
        db, 'register', write(tmp_path / 'schedule.json', manifest))
    for scope in (left, right):
        command(db, 'route', 'http', json.dumps(scope), 'workload', '--owner', 'test-ops',
                '--group', 'test', '--destination', 'test')
    command(db, 'tick', '--now-ns', HORIZON)
    result = command(db, 'dispatch', '--inbox', tmp_path / 'test-inbox.sqlite', '--now-ns', HORIZON)
    assert result['delivered'] == 4

    query = urlencode({'baseline': 'old', 'candidate': 'new', 'start_ns': 1, 'end_ns': HORIZON})
    roles = {
        'reader': {'permissions': ['summary'], 'scopes': [left], 'secret_env': 'READER'},
        'global': {'permissions': ['summary', 'operations'], 'scopes': '*', 'secret_env': 'GLOBAL'},
    }
    with governed_server(RunStore(db), roles) as base:
        with pytest.raises(HTTPError) as denied:
            urlopen(base + '/api/runs', timeout=5)
        assert denied.value.code == 401
        assert 'stale_finals' in request(base, '/api/status', 'global')

        first = request(base, '/api/runs?limit=1', 'reader')
        assert [row['run_id'] for row in first['items']] == [left_failure]
        second = request(base, '/api/runs?' + urlencode({'limit': 1, 'after': first['next']}), 'reader')
        assert [row['run_id'] for row in second['items']] == [left_recovery]
        assert second['next'] is None

        alerts = request(base, '/api/alerts?limit=1', 'reader')
        assert [row['run_id'] for row in alerts['transitions']] == [left_failure]
        page = request(base, f"/api/alerts?limit=1&after={alerts['next']}", 'reader')
        assert [row['run_id'] for row in page['transitions']] == [left_recovery]
        assert page['next'] is None
        all_alerts = request(base, '/api/alerts', 'global')
        assert {row['run_id'] for row in all_alerts['transitions']} == {
            left_failure, right_failure, left_recovery, right_recovery,
        }

        scoped = request(base, '/api/comparisons?' + query, 'reader')
        unscoped = request(base, '/api/comparisons?' + query, 'global')
        for deployment in ('baseline', 'candidate'):
            assert scoped[deployment]['windows'] == 1
            assert scoped[deployment]['eligible'] == 24
            assert set(scoped[deployment]['traffic_mix']) == {'left'}
            assert unscoped[deployment]['windows'] == 2
            assert unscoped[deployment]['eligible'] == 48
            assert set(unscoped[deployment]['traffic_mix']) == {'left', 'right'}


def test_managed_ingress_removes_unknown_fields_before_disk_write(tmp_path):
    from evaluator.profile_transport import encode, ManagedCapture
    from evaluator.operations import Operations
    from evaluator.store import RunStore
    from pilot.telemetry import OTLP_CONTENT_TYPE
    from test_phase4_api_queue import MS, evaluate, event

    database = tmp_path / 'ops.sqlite'
    path = tmp_path / 'otlp.jsonl'
    start = time.time_ns()
    end = start + 200 * MS
    ids = [f'opaque-{index}' for index in range(4)]
    records = [event('inventory', end, ids=ids, start_ns=start, end_ns=end)]
    for index, operation in enumerate(ids):
        records.extend([
            event('admission', start, operation_id=operation, payload='secret-before-persistence'),
            event('response', start + MS, operation_id=operation, outcome='success' if index else 'failure',
                  user_content='secret-before-persistence'),
        ])
    with ManagedCapture(path, 0, 'microservices', 'local', Operations(RunStore(database))) as receiver:
        endpoint = f'http://127.0.0.1:{receiver.server_port}/v1/logs'
        call = Request(endpoint, encode('microservices', 'local', records), {'Content-Type': OTLP_CONTENT_TYPE})
        with urlopen(call, timeout=5) as response:
            assert response.status == 200
    assert b'secret-before-persistence' not in path.read_bytes()
    assert b'opaque-1' in path.read_bytes()
    result = evaluate(tmp_path, 'microservices', None, start=start, width_ms=200, lateness_ms=5000)
    assert result['verdict'] == 'fail'
    db, inbox = tmp_path / 'runs.sqlite', tmp_path / 'test-inbox.sqlite'
    from test_phase4_api_queue import SCOPE
    command(db, 'route', 'profile', json.dumps(SCOPE), 'workload', '--owner', 'fixture-ops',
            '--group', 'fixture', '--destination', 'test')
    assert command(db, 'dispatch', '--inbox', inbox)['delivered'] == 1
    assert 'secret-before-persistence' not in json.dumps(result)
    for persisted in tmp_path.iterdir():
        if persisted.is_file():
            assert b'secret-before-persistence' not in persisted.read_bytes(), persisted.name
