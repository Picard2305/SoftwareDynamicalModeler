"""The offline report client API."""

from hashlib import sha256
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from .journal import Journal
from .models import RecordedOperation, SyncError, SyncResult, SyncTransport
from .protocol import MAX_BATCH, is_identifier, validate_response
from .reporting import report_body


def _validate_id(value, label):
    if not is_identifier(value):
        raise ValueError(f'{label} must be a bounded opaque identifier')


class OfflineReportClient:
    """Record report outcomes in a local journal for explicit later sync."""

    def __init__(self, journal_path, device_id: str, report_db_path):
        _validate_id(device_id, 'Device ID')
        self._report_db = Path(report_db_path).resolve()
        journal_path = Path(journal_path).resolve()
        if journal_path == self._report_db:
            raise ValueError('The report source and offline journal must be separate files')
        self._source_key = sha256(str(self._report_db).encode('utf-8')).hexdigest()
        self._journal = Journal(journal_path, device_id)

    def record_report(self, operation_id: str | None = None) -> RecordedOperation:
        """Calculate a report locally and commit its evidence to the journal."""
        if operation_id is None:
            operation_id = uuid4().hex
        _validate_id(operation_id, 'Operation ID')
        existing = self._journal.find(operation_id, self._source_key)
        if existing is not None:
            return existing
        started = time.time_ns()
        elapsed_start = time.monotonic_ns()
        try:
            digest = sha256(report_body(self._report_db)).hexdigest()
            error_code = None
        except (sqlite3.Error, OSError, TypeError):
            digest = None
            error_code = 'report_unavailable'
        return self._journal.record(
            operation_id, self._source_key, started_ns=started, finished_ns=time.time_ns(),
            elapsed_ns=time.monotonic_ns() - elapsed_start, digest=digest, error_code=error_code,
        )

    def sync(self, *, transport: SyncTransport, limit: int = MAX_BATCH) -> SyncResult:
        """Send the oldest pending evidence and commit all verified receipts together."""
        if type(limit) is not int or not 1 <= limit <= MAX_BATCH:
            raise ValueError(f'Sync limit must be between 1 and {MAX_BATCH}')
        operations = self._journal.pending(limit)
        if not operations:
            return SyncResult(0, 0, self._journal.pending_count())
        try:
            response = transport.send(operations)
        except SyncError:
            return SyncResult(len(operations), 0, self._journal.pending_count(), error='transport_unavailable')
        validate_response(response, operations)
        remaining = self._journal.acknowledge(response.receipts)
        return SyncResult(len(operations), len(response.receipts), remaining, response.rejected)
