import json
import os
import socket
import subprocess
import sys
import time

from google.protobuf.json_format import MessageToDict
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest

from pilot.telemetry import _encode_batch, read_capture
from test_phase3_operators import get
from test_phase3_schedule import CAPTURES, HORIZON, PILOTS, command, read, write


SECOND = 1_000_000_000
BASE = 1_000_000_000 * SECOND
SCOPE = {'environment': 'local', 'workload': 'http'}
ABSOLUTE_TIMES = ('event_ns', 'observed_ns', 'start_ns', 'end_ns', 'generation_finished_ns')


def alert_windows(tmp_path, scenarios):
    capture = CAPTURES / PILOTS[0]
    source = list(read_capture(capture / 'otlp.jsonl'))
    windows = []
    for index, name in enumerate(scenarios):
        records = [record for record in source if record['scenario'] == name]
        seal = next(record for record in records if record['kind'] == 'window')
        start = BASE + index * 20 * SECOND
        offset = start - seal['start_ns']
        by_receipt = {}
        for record in records:
            payload = {key: value + offset if key in ABSOLUTE_TIMES else value
                       for key, value in record.items() if key != 'received_ns'}
            by_receipt.setdefault(record['received_ns'] + offset, []).append(payload)
        capture_file = tmp_path / f'window-{index}.jsonl'
        with capture_file.open('w', encoding='utf-8') as output:
            for receipt, batch in by_receipt.items():
                envelope = ExportLogsServiceRequest.FromString(_encode_batch(batch, 'http'))
                output.write(json.dumps({'received_unix_ns': receipt, 'otlp': MessageToDict(envelope)}) + '\n')
        descriptor = write(tmp_path / f'source-{index}.json', {'capture': capture_file.name,
                                                               'complete_through_ns': HORIZON})
        windows.append({'rule': 'http', 'scope': SCOPE, 'source': str(descriptor), 'scenario': name,
                        'start_ns': start, 'end_ns': seal['end_ns'] + offset})
    return {'rules': [{'rule': 'http', 'version': 'v1', 'definition': read(capture / 'contract.json')}],
            'windows': windows}


def route(db, kind, *options):
    command(db, 'route', 'http', json.dumps(SCOPE), kind, '--owner', f'{kind}-ops',
            '--group', 'report', '--destination', 'test', *options)


def dispatch(db, inbox, at):
    return command(db, 'dispatch', '--inbox', inbox, '--now-ns', at)


def receipts(db, inbox):
    return command(db, 'receipts', '--inbox', inbox)


def test_routing_groups_alerts_and_suppresses_transitions(tmp_path):
    db, inbox = tmp_path / 'runs.sqlite', tmp_path / 'inbox.sqlite'
    manifest = alert_windows(tmp_path, ['api_error_burst', 'baseline', 'api_error_burst',
                                        'telemetry_interruption', 'baseline'])
    run_ids = command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    route(db, 'workload', '--suppress-from-ns', BASE, '--suppress-until-ns', BASE + 33 * SECOND)
    route(db, 'quality')
    for window in manifest['windows']:
        close = window['end_ns'] + 5 * SECOND
        command(db, 'tick', '--now-ns', window['end_ns'])
        dispatch(db, inbox, window['end_ns'])
        command(db, 'tick', '--now-ns', close)
        dispatch(db, inbox, close)
    transitions = command(db, 'alerts')['transitions']
    assert [(row['kind'], row['state'], row['run_id']) for row in transitions] == [
        ('workload', 'open', run_ids[0]), ('workload', 'resolved', run_ids[1]),
        ('workload', 'open', run_ids[2]), ('quality', 'open', run_ids[3]),
        ('workload', 'resolved', run_ids[4]), ('quality', 'resolved', run_ids[4]),
    ]
    assert [row['delivery_state'] for row in transitions] == ['silenced', 'silenced'] + ['delivered'] * 4
    accepted = receipts(db, inbox)
    assert {row['transition_id'] for row in accepted} == {row['transition_id'] for row in transitions[2:]}
    assert {(row['owner'], row['group']) for row in accepted} == {('workload-ops', 'report'), ('quality-ops', 'report')}
    assert len({row['group_key'] for row in accepted}) == 2


def blocked_dispatch(db, inbox, now, ready, release):
    program = '''
import sys, time
from pathlib import Path
from evaluator.notifications import Notifications, TestInbox
from evaluator.store import RunStore

db, inbox, now, ready, release = sys.argv[1:]
def pause(delivery):
    Path(ready).touch()
    while not Path(release).exists():
        time.sleep(.01)

Notifications(RunStore(db), clock=lambda: int(now)).dispatch(TestInbox(inbox), limit=1, after_accept=pause)
'''
    return subprocess.Popen([sys.executable, '-B', '-c', program, str(db), str(inbox), str(now), str(ready), str(release)])


def await_dispatch(worker, ready):
    deadline = time.monotonic() + 10
    while not ready.exists() and worker.poll() is None and time.monotonic() < deadline:
        time.sleep(.01)
    assert ready.exists(), f'Dispatcher failed before destination commit, exit {worker.poll()}'


def test_one_notification_per_transition_after_ambiguous_ack_and_restart(tmp_path):
    manifest = alert_windows(tmp_path, ['api_error_burst', 'api_error_burst', 'telemetry_interruption', 'baseline'])
    db, inbox = tmp_path / 'runs.sqlite', tmp_path / 'inbox.sqlite'
    command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    route(db, 'workload')
    route(db, 'quality')
    command(db, 'tick', '--now-ns', BASE + 100 * SECOND)
    crashed = blocked_dispatch(db, inbox, BASE + 100 * SECOND, tmp_path / 'first', tmp_path / 'no-release')
    try:
        await_dispatch(crashed, tmp_path / 'first')
        assert len(receipts(db, inbox)) == 1
        crashed.kill()
    finally:
        if crashed.poll() is None:
            crashed.kill()
        crashed.wait(timeout=10)

    ready, release = tmp_path / 'overlap', tmp_path / 'release'
    competing = blocked_dispatch(db, inbox, BASE + 131 * SECOND, ready, release)
    try:
        await_dispatch(competing, ready)
        assert len(receipts(db, inbox)) == 1
        dispatch(db, inbox, BASE + 162 * SECOND)
        release.touch()
        assert competing.wait(timeout=10) == 0
    finally:
        if competing.poll() is None:
            competing.kill()
        competing.wait(timeout=10)

    audit = command(db, 'alerts')
    accepted = receipts(db, inbox)
    assert len(accepted) == len(audit['transitions']) == 4
    assert {row['transition_id'] for row in accepted} == {row['transition_id'] for row in audit['transitions']}
    assert [attempt['outcome'] for attempt in audit['transitions'][0]['attempts']] == ['expired', 'expired', 'delivered']
    dispatch(db, inbox, BASE + 163 * SECOND)
    assert receipts(db, inbox) == accepted


def test_single_service_schedules_serves_and_delivers(tmp_path):
    manifest = alert_windows(tmp_path, ['api_error_burst'])
    db, inbox = tmp_path / 'runs.sqlite', tmp_path / 'inbox.sqlite'
    [run_id] = command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    route(db, 'workload')
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    service = subprocess.Popen([sys.executable, '-B', '-m', 'evaluator', '--db', str(db), 'serve',
                                '--port', str(port), '--test-inbox', str(inbox)],
                               env={**os.environ, 'EVALUATOR_OPERATOR_PASSWORD': 'secret'})
    try:
        deadline = time.monotonic() + 10
        while service.poll() is None and time.monotonic() < deadline:
            try:
                alerts = get(base, '/api/alerts')['transitions']
                if alerts and alerts[0]['delivery_state'] == 'delivered':
                    break
            except OSError:
                pass
            time.sleep(.05)
        else:
            raise AssertionError(f'Evaluator did not serve a delivered notification, exit {service.poll()}')
        assert get(base, f'/api/runs/{run_id}/revisions/final')['verdict'] == 'fail'
        assert 'Workload' in get(base, '/alerts')
        assert len(receipts(db, inbox)) == 1
    finally:
        if service.poll() is None:
            service.terminate()
        service.wait(timeout=10)
