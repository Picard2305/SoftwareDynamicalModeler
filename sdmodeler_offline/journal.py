"""SQLite persistence for one device's durable operation sequence."""

from contextlib import closing, contextmanager
from dataclasses import asdict
import json
import sqlite3

from .models import JournalError, OperationConflictError, OperationEvidence, ProtocolError, RecordedOperation
from .protocol import parse_receipt


SCHEMA_VERSION = 1


class Journal:
    def __init__(self, path, device_id):
        self.path = path
        self.device_id = device_id
        with self.connect(write=True) as database:
            version = database.execute('PRAGMA user_version').fetchone()[0]
            if version == 0:
                if database.execute("SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1").fetchone():
                    raise JournalError('The file is an unrecognized database')
                database.execute('CREATE TABLE journal_device (device_id TEXT NOT NULL)')
                database.execute('INSERT INTO journal_device VALUES (?)', (device_id,))
                database.execute('''
                    CREATE TABLE operations (
                        sequence INTEGER PRIMARY KEY,
                        operation_id TEXT NOT NULL UNIQUE,
                        source_key TEXT NOT NULL,
                        started_ns INTEGER NOT NULL,
                        finished_ns INTEGER NOT NULL,
                        elapsed_ns INTEGER NOT NULL,
                        outcome TEXT NOT NULL,
                        digest TEXT,
                        error_code TEXT,
                        receipt_id TEXT UNIQUE,
                        receipt_json TEXT
                    )
                ''')
                database.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
            elif version != SCHEMA_VERSION:
                raise JournalError('Unsupported offline journal schema version')
            owners = database.execute('SELECT device_id FROM journal_device').fetchall()
            if [row['device_id'] for row in owners] != [device_id]:
                raise JournalError('The journal belongs to a different device')

    @contextmanager
    def connect(self, *, write=False):
        try:
            with closing(sqlite3.connect(self.path, timeout=5)) as database, database:
                database.row_factory = sqlite3.Row
                if write:
                    database.execute('BEGIN IMMEDIATE')
                yield database
        except sqlite3.Error as error:
            raise JournalError('Could not access the offline journal') from error

    def _record(self, row):
        evidence = OperationEvidence(
            device_id=self.device_id, operation_id=row['operation_id'], sequence=row['sequence'],
            started_ns=row['started_ns'], finished_ns=row['finished_ns'], elapsed_ns=row['elapsed_ns'],
            outcome=row['outcome'], digest=row['digest'], error_code=row['error_code'],
        )
        data = row['receipt_json']
        return RecordedOperation(evidence, parse_receipt(json.loads(data)) if data is not None else None)

    def _find(self, database, operation_id, source_key):
        row = database.execute('SELECT * FROM operations WHERE operation_id = ?', (operation_id,)).fetchone()
        if row is None:
            return None
        if row['source_key'] != source_key:
            raise OperationConflictError('The operation ID is already bound to a different report source')
        return self._record(row)

    def find(self, operation_id, source_key):
        with self.connect() as database:
            return self._find(database, operation_id, source_key)

    def pending(self, limit):
        with self.connect() as database:
            rows = database.execute(
                'SELECT * FROM operations WHERE receipt_json IS NULL ORDER BY sequence LIMIT ?', (limit,)
            )
            return tuple(self._record(row).evidence for row in rows)

    def pending_count(self):
        with self.connect() as database:
            return self._pending_count(database)

    @staticmethod
    def _pending_count(database):
        return database.execute('SELECT count(*) FROM operations WHERE receipt_json IS NULL').fetchone()[0]

    def acknowledge(self, receipts):
        if not receipts:
            return self.pending_count()
        with self.connect(write=True) as database:
            for receipt in receipts:
                owner = database.execute(
                    'SELECT operation_id FROM operations WHERE receipt_id = ?', (receipt.receipt_id,)
                ).fetchone()
                if owner is not None and owner['operation_id'] != receipt.operation_id:
                    raise ProtocolError('Receipt ID belongs to a different operation')
                row = database.execute(
                    'SELECT receipt_json FROM operations WHERE operation_id = ?', (receipt.operation_id,)
                ).fetchone()
                if row is None:
                    raise JournalError('The submitted operation is missing from the journal')
                data = json.dumps(asdict(receipt), sort_keys=True, separators=(',', ':'))
                original = row['receipt_json']
                if original is None:
                    database.execute(
                        'UPDATE operations SET receipt_id = ?, receipt_json = ? WHERE operation_id = ?',
                        (receipt.receipt_id, data, receipt.operation_id),
                    )
                elif original != data:
                    raise ProtocolError('Receiver changed the original receipt')
            return self._pending_count(database)

    def record(self, operation_id, source_key, *, started_ns, finished_ns, elapsed_ns, digest, error_code):
        with self.connect(write=True) as database:
            existing = self._find(database, operation_id, source_key)
            if existing is not None:
                return existing
            database.execute('''
                INSERT INTO operations (operation_id, source_key, started_ns, finished_ns, elapsed_ns,
                                        outcome, digest, error_code)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (operation_id, source_key, started_ns, finished_ns, elapsed_ns,
                  'failure' if error_code else 'success', digest, error_code))
            return self._find(database, operation_id, source_key)
