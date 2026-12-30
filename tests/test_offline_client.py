import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import socket
import sqlite3
import subprocess
import sys

import pytest

from pilot.api import report_body, seed_database
from sdmodeler_offline import JournalError, OfflineReportClient, OperationConflictError


@pytest.fixture
def sales(tmp_path):
    path = tmp_path / 'sales.sqlite'
    seed_database(path)
    return path


def test_records_offline_and_reopens_in_another_process(tmp_path, sales, monkeypatch):
    def network_forbidden(*args, **kwargs):
        pytest.fail('Offline recording contacted the network')

    monkeypatch.setattr(socket, 'socket', network_forbidden)
    journal = tmp_path / 'journal.sqlite'
    client = OfflineReportClient(journal, 'site-1', sales)
    operation = client.record_report(operation_id='report-001')
    assert operation.status == 'pending'
    assert operation.evidence.outcome == 'success'
    assert operation.evidence.sequence == 1
    assert operation.evidence.device_id == 'site-1'
    assert operation.evidence.started_ns <= operation.evidence.finished_ns
    assert operation.evidence.elapsed_ns >= 0
    assert operation.evidence.digest == hashlib.sha256(report_body(sales)).hexdigest()
    output = subprocess.check_output([sys.executable, '-B', '-c', """
import sys
from sdmodeler_offline import OfflineReportClient
client = OfflineReportClient(sys.argv[1], 'site-1', sys.argv[2])
item = client.record_report(operation_id='report-001')
assert item.status == 'pending' and item.evidence.sequence == 1
print(item.evidence.digest)
""", str(journal), str(sales)], text=True, timeout=30)
    assert output.strip() == operation.evidence.digest
    assert b'total_cents' not in journal.read_bytes()


def test_reused_id_with_a_different_report_source_is_a_conflict(tmp_path, sales):
    journal = tmp_path / 'journal.sqlite'
    other = tmp_path / 'other.sqlite'
    seed_database(other)
    first = OfflineReportClient(journal, 'site-1', sales).record_report('report-001')
    with pytest.raises(OperationConflictError):
        OfflineReportClient(journal, 'site-1', other).record_report('report-001')
    assert OfflineReportClient(journal, 'site-1', sales).record_report('report-001') == first


def test_concurrent_records_get_unique_sequences_and_deduplicate(tmp_path, sales):
    journal = tmp_path / 'journal.sqlite'

    def record(op):
        return OfflineReportClient(journal, 'site-1', sales).record_report(op)

    with ThreadPoolExecutor(max_workers=8) as workers:
        items = list(workers.map(record, ['same'] * 8 + [f'other-{i}' for i in range(8)]))
    assert all(entry == items[0] for entry in items[:8])
    assert sorted({item.evidence.sequence for item in items}) == list(range(1, 10))


def test_failed_write_never_looks_queued(tmp_path, sales):
    journal = tmp_path / 'journal.sqlite'
    client = OfflineReportClient(journal, 'site-1', sales)
    with closing(sqlite3.connect(journal)) as database, database:
        database.execute("CREATE TRIGGER reject_operation BEFORE INSERT ON operations "
                         "BEGIN SELECT RAISE(ABORT, 'fixture write failure'); END")
    with pytest.raises(JournalError):
        client.record_report('never_committed')
    with closing(sqlite3.connect(journal)) as database, database:
        assert database.execute('SELECT count(*) FROM operations').fetchone() == (0,)
        database.execute('DROP TRIGGER reject_operation')
    assert client.record_report('now_committed').evidence.sequence == 1


def test_report_failure_is_bounded_and_does_not_create_source(tmp_path):
    source = tmp_path / 'missing.sqlite'
    operation = OfflineReportClient(tmp_path / 'journal.sqlite', 'site-1', source).record_report('broken')
    assert operation.status == 'pending'
    assert operation.evidence.outcome == 'failure'
    assert operation.evidence.error_code == 'report_unavailable'
    assert operation.evidence.digest is None
    assert not source.exists()


def test_journal_rejects_foreign_device_and_existing_database(tmp_path, sales):
    journal = tmp_path / 'journal.sqlite'
    OfflineReportClient(journal, 'site-1', sales)
    with pytest.raises(JournalError):
        OfflineReportClient(journal, 'different-site', sales)
    with pytest.raises(JournalError):
        OfflineReportClient(sales, 'site-1', tmp_path / 'other.sqlite')
