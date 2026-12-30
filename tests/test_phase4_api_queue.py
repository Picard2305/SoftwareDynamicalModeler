import json
from contextlib import closing
import sqlite3
import time
from urllib.request import Request, urlopen

import pytest
from google.protobuf.json_format import MessageToDict
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest

from test_phase3_schedule import command, write


MS = 1_000_000
START = 1_000_000_000_000_000_000
END = START + 100 * MS
SCOPE = {'environment': 'local', 'workload': 'mixed'}


def event(kind, at, **fields):
    return dict(kind=kind, scenario='case', event_ns=at, observed_ns=at, **fields)


def write_capture(path, records, profile):
    with path.open('w', encoding='utf-8') as output:
        for received, row in records:
            batch = ExportLogsServiceRequest()
            resource = batch.resource_logs.add()
            for key, value in [('service.name', profile), ('deployment.environment.name', 'local')]:
                resource.resource.attributes.add(key=key).value.string_value = value
            scope = resource.scope_logs.add()
            scope.scope.name, scope.scope.version = 'workload-evaluator', '1'
            log = scope.log_records.add(event_name=row['kind'], time_unix_nano=row['event_ns'],
                                        observed_time_unix_nano=row['observed_ns'])
            log.body.string_value = json.dumps(row)
            output.write(json.dumps({'received_unix_ns': received, 'otlp': MessageToDict(batch)}) + '\n')


def evaluate(tmp_path, profile, records, count=4, *, start=START, width_ms=100, deadline_ms=1000,
             api_deadline_ms=100, lateness_ms=500):
    capture = tmp_path / 'otlp.jsonl'
    if records is not None:
        write_capture(capture, records, profile)
    end = start + width_ms * MS
    final = end + (max(deadline_ms, api_deadline_ms) + lateness_ms) * MS
    source = write(tmp_path / 'source.json', {'capture': capture.name, 'complete_through_ns': final})
    definition = {'profile': profile, 'window_ms': width_ms, 'deadline_ms': deadline_ms,
                  'acceptance_deadline_ms': api_deadline_ms, 'lateness_ms': lateness_ms, 'success_percent': 95,
                  'min_samples': 4, 'scenarios': [{'name': 'case', 'count': count}]}
    manifest = write(tmp_path / 'schedule.json', {
        'rules': [{'rule': 'profile', 'version': '1', 'definition': definition}],
        'windows': [{'rule': 'profile', 'scope': SCOPE, 'source': source.name,
                     'scenario': 'case', 'start_ns': start, 'end_ns': end}],
    })
    db = tmp_path / 'runs.sqlite'
    [run_id] = command(db, 'register', manifest)
    assert command(db, 'tick', '--now-ns', final)['published'] == 2
    result = command(db, 'replay', run_id, 'final')
    provisional = command(db, 'replay', run_id, 'provisional')
    assert provisional['verdict'] == 'insufficient_evidence'
    if profile == 'api_queue':
        assert provisional['measurements']['acceptance']['verdict'] == 'insufficient_evidence'
        assert provisional['measurements']['completion']['verdict'] == 'insufficient_evidence'
    return result


@pytest.mark.parametrize(('fault', 'expected', 'joined'), [
    ('none', 'pass', 4), ('slow', 'fail', 4), ('missing_id', 'insufficient_evidence', 3),
    ('at_cutoff', 'pass', 4), ('late_receipt', 'insufficient_evidence', 3),
    ('late_conflict', 'pass', 4),
])
def test_api_acceptance_and_durable_completion_are_independent(tmp_path, fault, expected, joined):
    ids = [f'operation-{i}' for i in range(4)]
    oracle = write(tmp_path / 'oracle.json', {
        'acknowledged': ids, 'durable_successful': ids[:2] if fault == 'slow' else ids,
    })
    records = [(END, event('inventory', END, start_ns=START, end_ns=END, ids=ids)),
               (END, event('accepted_inventory', END, ids=ids))]
    for index, operation in enumerate(ids):
        submitted = START + (index + 1) * MS
        records += [(END, event('admission', submitted, operation_id=operation)),
                    (END, event('api_result', submitted + MS, operation_id=operation,
                                attempt=1, outcome='success')),
                    (END, event('accepted', submitted, operation_id=operation, required=['a', 'b']))]
        records += [(END, event('api_result', submitted + 2 * MS, operation_id=operation,
                                attempt=2, outcome='success'))]
        for part in ('a', 'b'):
            pending = fault == 'slow' and index >= 2 and part == 'b'
            observed = submitted + (1000 if pending else 10) * MS
            fields = {'operation_id': operation, 'part': part, 'outcome': 'pending' if pending else 'success'}
            cutoff = START + 1504 * MS
            receipt = max(END, observed)
            if index == 3 and part == 'b':
                if fault == 'missing_id':
                    fields.pop('operation_id')
                if fault in ('at_cutoff', 'late_receipt'):
                    receipt = cutoff + (fault == 'late_receipt')
            records.append((receipt, event('child_result', observed, **fields)))
        records.append((END, event('child_result', submitted + 8 * MS,
                                   operation_id=operation, part='optional', outcome='failure')))
    if fault == 'late_conflict':
        records.append((START + 1504 * MS + 1,
                        event('inventory', END, start_ns=START, end_ns=END, ids=ids[:-1])))
    result = evaluate(tmp_path, 'api_queue', records + records[:6])
    actual = json.loads(oracle.read_text(encoding='utf-8'))
    measured = result['measurements']
    assert measured['acceptance']['good'] == len(actual['acknowledged'])
    assert measured['acceptance']['verdict'] == 'pass'
    assert measured['completion']['verdict'] == expected
    assert measured['join']['joined'] == joined
    assert measured['join']['accepted'] == 4
    assert measured['join']['coverage_percent'] == 25 * joined
    if joined == 4:
        assert measured['completion']['good'] == len(actual['durable_successful'])
    assert result['verdict'] == expected


def test_http_retry_reconciles_fanout_plan_after_interruption(tmp_path):
    from pilot.mixed_workload import MixedWorkload

    path = tmp_path / 'queue.sqlite'
    workload = MixedWorkload(path)

    def submit(endpoint):
        request = Request(endpoint + '/reports', data=b'{"operation_id":"report-1"}',
                          headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)

    with workload.serve() as endpoint:
        first = submit(endpoint)
        repeated = submit(endpoint)
    assert first == repeated
    assert first[0] == 202 and first[1]['operation_id'] == 'report-1'
    with closing(sqlite3.connect(path)) as oracle:
        assert oracle.execute('SELECT COUNT(*) FROM parent_plans').fetchone() == (1,)
        assert oracle.execute('SELECT COUNT(*) FROM reports').fetchone() == (0,)
    recovered = MixedWorkload(path)
    recovered.drain()
    recovered.drain()
    with closing(sqlite3.connect(path)) as oracle:
        assert oracle.execute('SELECT COUNT(*) FROM reports').fetchone() == (2,)
        assert oracle.execute('SELECT COUNT(*) FROM operations').fetchone() == (2,)


def test_real_api_and_worker_reconcile_over_otlp(tmp_path):
    from evaluator.profile_transport import encode
    from pilot.mixed_workload import MixedWorkload
    from pilot.telemetry import CaptureBackend, OTLP_CONTENT_TYPE

    queue = tmp_path / 'work.sqlite'
    workload = MixedWorkload(queue)
    admitted, observed = {}, []
    start = time.time_ns()
    with workload.serve() as endpoint:
        for sequence, operation in enumerate(('id-0', 'id-1', 'id-2', 'id-3', 'id-0'), 1):
            at = time.time_ns()
            admitted.setdefault(operation, at)
            body = json.dumps({'operation_id': operation}).encode()
            with urlopen(Request(endpoint + '/reports', data=body), timeout=5) as response:
                assert response.status == 202 and json.load(response)['operation_id'] == operation
            observed.append(event('api_result', time.time_ns(), operation_id=operation, attempt=sequence,
                                  outcome='success'))
    workload.drain()
    with closing(sqlite3.connect(queue)) as oracle:
        plans = oracle.execute('SELECT operation_id,accepted_ns,required FROM parent_plans').fetchall()
        outputs = oracle.execute('SELECT operation_id,committed_ns FROM reports').fetchall()
    assert len(plans) == 4 and len(outputs) == 8
    width_ms = 3000
    end = start + width_ms * MS
    rows = [event('inventory', end, start_ns=start, end_ns=end, ids=list(admitted)),
            event('accepted_inventory', end, ids=[row[0] for row in plans]), *observed]
    rows.extend(event('admission', at, operation_id=operation) for operation, at in admitted.items())
    rows.extend(event('accepted', at, operation_id=operation, required=json.loads(plan))
                for operation, at, plan in plans)
    for key, at in outputs:
        operation, part = key.split('/')
        rows.append(event('child_result', at, operation_id=operation, part=part, outcome='success'))
    with CaptureBackend(tmp_path / 'otlp.jsonl', 0) as backend:
        endpoint = f'http://127.0.0.1:{backend.server_port}/v1/logs'
        request = Request(endpoint, encode('api_queue', 'local', rows), {'Content-Type': OTLP_CONTENT_TYPE})
        with urlopen(request, timeout=5) as response:
            assert response.status == 200
    result = evaluate(tmp_path, 'api_queue', None, start=start, width_ms=width_ms, deadline_ms=5000,
                      api_deadline_ms=3000, lateness_ms=5000)
    assert result['verdict'] == 'pass'
    assert result['measurements']['join']['joined'] == len(plans)
