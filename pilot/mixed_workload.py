"""Loopback report submission API backed by the pilot's durable worker."""

from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
from threading import Thread
import time

from evaluator.profiles import identifier
from pilot.api import seed_database
from pilot.queue_worker import QueueStore


class MixedWorkload:
    def __init__(self, path):
        self.path = path
        self.queue = QueueStore(path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS parent_plans (
                operation_id TEXT PRIMARY KEY, accepted_ns INTEGER NOT NULL,
                required TEXT NOT NULL)''')
            has_sales = db.execute("SELECT 1 FROM sqlite_master WHERE name='sales'").fetchone()
        if not has_sales:
            seed_database(path)

    def submit(self, operation_id):
        if not identifier(operation_id):
            raise ValueError('Invalid logical operation ID')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT OR IGNORE INTO parent_plans VALUES (?,?,?)',
                       (operation_id, time.time_ns(), json.dumps(['summary', 'detail'])))
            accepted, _ = db.execute(
                'SELECT accepted_ns, required FROM parent_plans WHERE operation_id=?',
                (operation_id,)).fetchone()
        return {'operation_id': operation_id, 'accepted_ns': accepted}

    def drain(self, *, reject=None, delay_ms=0, crash_after_commit=False):
        with closing(sqlite3.connect(self.path)) as db:
            plans = db.execute('SELECT operation_id, accepted_ns, required FROM parent_plans').fetchall()
        with self.queue.live():
            for parent, accepted, required in plans:
                for part in json.loads(required):
                    self.queue.accept(f'{parent}/{part}', accepted)
            diagnostics = []
            while (row := self.queue.process_one(30_000_000_000, reject=reject, delay_ms=delay_ms,
                                                 crash_after_commit=crash_after_commit)) is not None:
                diagnostics.append(row)
        return diagnostics

    @contextmanager
    def serve(self):
        with ThreadingHTTPServer(('127.0.0.1', 0), SubmissionHandler) as server:
            server.workload = self
            thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .05})
            thread.start()
            try:
                yield f'http://127.0.0.1:{server.server_port}'
            finally:
                server.shutdown()
                thread.join()


class SubmissionHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != '/reports':
            self.send_error(404)
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 1024:
                raise ValueError('Invalid submission body length')
            body = json.loads(self.rfile.read(size))
            result = self.server.workload.submit(body['operation_id'])
        except (KeyError, TypeError, ValueError):
            self.send_error(400)
            return
        encoded = json.dumps(result).encode()
        self.send_response(202)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)
