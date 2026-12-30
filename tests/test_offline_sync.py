from contextlib import closing
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sqlite3
from threading import Event, Thread
import time
from urllib.request import Request, urlopen

import pytest

from sdmodeler_offline import (
    ClockObservation, HttpSyncTransport, OfflineReportClient, ProtocolError,
    Receipt, SyncRejection, SyncResponse,
)
from pilot.api import seed_database
from evaluator.operations import Operations
from evaluator.profile_transport import ManagedCapture, encode
from evaluator.store import RunStore
from pilot.collector_outage import Collector, ENDPOINT
from pilot.telemetry import OTLP_CONTENT_TYPE
from test_phase3_schedule import command, write
from test_phase4_api_queue import MS, evaluate, event


def acknowledge(operation):
    return Receipt(operation.device_id, operation.operation_id, operation.sequence,
                   operation.digest, f'receipt-{operation.sequence}', 100)


@pytest.fixture
def client(tmp_path):
    source = tmp_path / 'source.sqlite'
    seed_database(source)
    return OfflineReportClient(tmp_path / 'journal.sqlite', 'device-01', source)


def test_bounded_partial_sync_and_retry(client):
    for number in range(4):
        client.record_report(f'op-{number}')

    class Receiver:
        def send(self, operations):
            assert [item.operation_id for item in operations] == ['op-0', 'op-1', 'op-2']
            return SyncResponse((acknowledge(operations[0]),), (SyncRejection('op-1', 'conflict'),))

    result = client.sync(transport=Receiver(), limit=3)
    assert (result.attempted, result.synced, result.remaining, result.error) == (3, 1, 3, None)
    assert result.rejected == (SyncRejection('op-1', 'conflict'),)
    assert client.record_report('op-0').status == 'synced'
    assert all(client.record_report(f'op-{number}').status == 'pending' for number in range(1, 4))

    class Retry:
        def send(self, operations):
            assert [item.operation_id for item in operations] == ['op-1', 'op-2', 'op-3']
            return SyncResponse(tuple(map(acknowledge, operations)))

    assert client.sync(transport=Retry()).remaining == 0
    assert client.sync(transport=Retry()).attempted == 0
    for limit in (0, 101, True, 1.5):
        with pytest.raises(ValueError):
            client.sync(transport=Retry(), limit=limit)


@pytest.mark.parametrize('change', [
    {'device_id': 'foreign'}, {'operation_id': 'foreign'}, {'sequence': 10},
    {'digest': '0' * 64}, {'receipt_ns': True}, {'receipt_id': 'receipt-1'},
])
def test_invalid_receipt_leaves_entire_batch_pending(client, change):
    client.record_report('first')
    client.record_report('second')

    class Receiver:
        def send(self, operations):
            first, second = map(acknowledge, operations)
            return SyncResponse((first, replace(second, **change)))

    with pytest.raises(ProtocolError):
        client.sync(transport=Receiver())
    assert client.record_report('first').status == client.record_report('second').status == 'pending'


def test_clock_observation_only_applies_to_covered_work(client):
    for identifier, covered in [('covered', True), ('uncovered', False)]:
        client.record_report(identifier)

        class Receiver:
            def send(self, operations):
                operation, = operations
                start = min(operation.started_ns, operation.finished_ns)
                finish = max(operation.started_ns, operation.finished_ns)
                observed = finish + 10
                clock = ClockObservation(observed, start if covered else finish + 1, finish + 1, 120_000_000)
                return SyncResponse((replace(acknowledge(operation), receipt_ns=observed, clock=clock),))

        assert client.sync(transport=Receiver()).synced == 1
        record = client.record_report(identifier)
        assert record.status == 'synced'
        assert record.verified_clock_skew_ns == (120_000_000 if covered else None)


@pytest.fixture
def receiver(tmp_path):
    ledger = tmp_path / 'receiver.sqlite'
    with sqlite3.connect(ledger) as conn:
        conn.execute('CREATE TABLE receipts (device TEXT, operation TEXT, evidence TEXT, receipt TEXT, PRIMARY KEY (device, operation))')
    messages = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path == '/redirect':
                self.send_response(307)
                self.send_header('Location', '/receive')
                self.end_headers()
                return
            raw = self.rfile.read(int(self.headers['Content-Length']))
            request = json.loads(raw)
            messages.append((request, self.headers.get('Authorization')))
            receipts = []
            rejected = []
            with closing(sqlite3.connect(ledger)) as conn, conn:
                for item in request['operations']:
                    key = item['device_id'], item['operation_id']
                    prior = conn.execute('SELECT evidence, receipt FROM receipts WHERE device = ? AND operation = ?', key).fetchone()
                    evidence = json.dumps(item, sort_keys=True)
                    if prior and prior[0] != evidence:
                        rejected.append({'operation_id': item['operation_id'], 'code': 'conflict'})
                        continue
                    observed = time.time_ns()
                    clock = None
                    if self.path in ('/buffered', '/skew', '/late'):
                        skew = 150 * MS if self.path == '/skew' else 0
                        clock = ClockObservation(observed, item['started_ns'], item['finished_ns'], skew)
                    receipt = prior[1] if prior else json.dumps(asdict(Receipt(
                        *key, item['sequence'], item['digest'], f"receipt-{item['sequence']}", observed, clock,
                    )))
                    if not prior:
                        conn.execute('INSERT INTO receipts VALUES (?, ?, ?, ?)', (*key, evidence, receipt))
                    receipts.append(json.loads(receipt))
            if self.path == '/lose-first' and len(messages) == 1:
                self.close_connection = True
                return
            if self.path == '/timeout':
                self.server.release.wait(2)
                return
            response = json.dumps({'version': 1, 'receipts': receipts, 'rejected': rejected}).encode()
            if self.path == '/malformed':
                response = b'{'
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        server.release = Event()
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01})
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', ledger, messages
        finally:
            server.release.set()
            server.shutdown()
            thread.join()


def test_lost_ack_retries_identical_evidence_after_reopen(client, receiver, tmp_path):
    base, ledger, messages = receiver
    transport = HttpSyncTransport(f'{base}/lose-first', allow_loopback_http=True, authorization='Bearer test-key')
    initial = client.record_report('same-logical-work')
    result = client.sync(transport=transport)
    assert (result.synced, result.remaining, result.error) == (0, 1, 'transport_unavailable')
    with sqlite3.connect(ledger) as conn:
        original_receipt, = conn.execute('SELECT receipt FROM receipts').fetchone()
    client = OfflineReportClient(tmp_path / 'journal.sqlite', 'device-01', tmp_path / 'source.sqlite')
    assert client.record_report(initial.operation_id) == initial
    assert client.sync(transport=transport).synced == 1
    client = OfflineReportClient(tmp_path / 'journal.sqlite', 'device-01', tmp_path / 'source.sqlite')
    receipt = client.record_report(initial.operation_id).receipt
    assert asdict(receipt) == json.loads(original_receipt)
    with sqlite3.connect(ledger) as conn:
        assert conn.execute('SELECT count(*) FROM receipts').fetchone() == (1,)
    assert len(messages) == 2 and messages[0] == messages[1]
    assert messages[0] == ({'version': 1, 'operations': [asdict(initial.evidence)]}, 'Bearer test-key')
    assert b'test-key' not in (tmp_path / 'journal.sqlite').read_bytes()


def test_http_timeout_invalid_response_and_redirect_leave_pending(client, receiver):
    base, _, messages = receiver
    client.record_report('work')
    with pytest.raises(ValueError):
        HttpSyncTransport(base)
    with pytest.raises(ValueError):
        HttpSyncTransport('https://user:secret@example.test/receive')
    for path in ('timeout', 'redirect'):
        transport = HttpSyncTransport(f'{base}/{path}', allow_loopback_http=True, timeout=0.2)
        assert client.sync(transport=transport).error == 'transport_unavailable'
    assert len(messages) == 1
    transport = HttpSyncTransport(f'{base}/malformed', allow_loopback_http=True)
    with pytest.raises(ProtocolError):
        client.sync(transport=transport)
    assert client.record_report('work').status == 'pending'


def test_disconnected_endpoint_preserves_pending_work(client):
    client.record_report('work')
    with socket.socket() as endpoint:
        endpoint.bind(('127.0.0.1', 0))
        port = endpoint.getsockname()[1]
        transport = HttpSyncTransport(f'http://127.0.0.1:{port}', allow_loopback_http=True)
        assert client.sync(transport=transport).error == 'transport_unavailable'
    assert client.record_report('work').status == 'pending'


@pytest.mark.parametrize(('case', 'verdict', 'coverage'), [
    ('buffered', 'pass', 32), ('skew', 'insufficient_evidence', 0),
    ('late', 'insufficient_evidence', 31), ('collector', 'pass', 32),
])
def test_installed_client_evidence_maps_to_edge_replay(client, receiver, tmp_path, case, verdict, coverage):
    collector_path = os.environ.get('QUEUE_PILOT_COLLECTOR')
    if case == 'collector' and not collector_path:
        pytest.skip('Set QUEUE_PILOT_COLLECTOR to the local Collector executable')
    base, ledger, _ = receiver
    evaluator_db = tmp_path / 'runs.sqlite'
    policy = write(tmp_path / 'shadow.json', {'retention_days': 30, 'delivery': 'disabled'})
    command(evaluator_db, 'config', 'activate', 'shadow', '--file', policy, '--operator', 'offline-test')
    expected = [f'enrolled-{index}' for index in range(32)]
    start = time.time_ns()
    for operation_id in expected:
        assert client.record_report(operation_id).status == 'pending'
    path = 'buffered' if case == 'collector' else case
    assert client.sync(transport=HttpSyncTransport(f'{base}/{path}', allow_loopback_http=True)).synced == 32

    with sqlite3.connect(ledger) as conn:
        receipts = {operation_id: json.loads(receipt) for operation_id, receipt in
                    conn.execute('SELECT operation, receipt FROM receipts')}
    assert set(expected) == receipts.keys()
    end = start + 3_600_000 * MS
    deadline, lateness = 300_000, 1_800_000
    records = [(end, event('inventory', end, ids=expected, start_ns=start, end_ns=end)),
               (end, event('sync_inventory', end, ids=sorted(receipts)))]
    for operation_id in expected:
        record = client.record_report(operation_id)
        evidence = record.evidence
        receipt = receipts[operation_id]
        assert asdict(record.receipt) == receipt
        records.append((end, event('admission', evidence.started_ns, operation_id=operation_id)))
        capture_time = end
        if case == 'late' and operation_id == expected[-1]:
            capture_time = end + (deadline + lateness + 1) * MS
        upload = event('upload', evidence.finished_ns, operation_id=operation_id,
                       outcome=evidence.outcome, clock_skew_ns=record.verified_clock_skew_ns)
        upload['observed_ns'] = receipt['receipt_ns']
        records.append((capture_time, upload))

    if case == 'collector':
        collector = Collector(Path(collector_path).resolve(), Path('pilot/otel-collector.yaml').resolve(),
                              tmp_path / 'collector.log')
        try:
            try:
                collector.start()
            except RuntimeError as error:
                log = collector.log.read_text(encoding='utf-8', errors='replace') if collector.log.exists() else ''
                pytest.fail(f'{error}\n{log}')
            with ManagedCapture(tmp_path / 'otlp.jsonl', 14319, 'edge', 'local', Operations(RunStore(evaluator_db))):
                request = Request(ENDPOINT, encode('edge', 'local', [row for _, row in records]),
                                  {'Content-Type': OTLP_CONTENT_TYPE})
                with urlopen(request, timeout=10) as response:
                    assert response.status == 200
            records = None
        finally:
            collector.stop()
    result = evaluate(tmp_path, 'edge', records, count=32, start=start, width_ms=3_600_000,
                      deadline_ms=deadline, lateness_ms=lateness)
    assert (result['verdict'], result['covered']) == (verdict, coverage)
    [run] = command(evaluator_db, 'inspect')
    assert command(evaluator_db, 'replay', run['run_id'], 'final') == result
    assert command(evaluator_db, 'config', 'show')['policy']['delivery'] == 'disabled'
