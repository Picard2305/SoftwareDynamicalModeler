"""The synchronous report endpoint and its server-side evidence."""

import argparse
import json
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from sdmodeler_offline.reporting import render_report

REPORT_PATH = "/report"
UNAVAILABLE_BODY = b'{"error":"report unavailable"}'


def seed_database(path):
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("CREATE TABLE sales (region TEXT, cents INTEGER)")
        database.executemany(
            "INSERT INTO sales VALUES (?, ?)",
            [("north", 1200), ("south", 700), ("north", 450), ("south", 300), ("west", 50)],
        )


def report_body(path):
    with closing(sqlite3.connect(path)) as database:
        return render_report(database)


class ReportServer(ThreadingHTTPServer):
    # server_close waits for pending requests, including client disconnects.
    daemon_threads = False
    request_queue_size = 128

    def __init__(self, database, scenario, publish, port=0):
        self.database = database
        self.scenario = scenario
        self.publish = publish
        super().__init__(("127.0.0.1", port), ReportHandler)

    def __enter__(self):
        self.worker = threading.Thread(
            target=self.serve_forever, kwargs={"poll_interval": 0.02}
        )
        self.worker.start()
        return self

    def __exit__(self, *_):
        self.shutdown()
        self.server_close()
        self.worker.join()

    def request_index(self, request_id):
        name, separator, index_text = request_id.rpartition("-")
        if (
            not separator or name != self.scenario["name"] or len(index_text) != 4
            or not index_text.isascii() or not index_text.isdecimal()
        ):
            return None
        index = int(index_text)
        return index if index < self.scenario["count"] else None

    def generate_report(self, index):
        first, stop = self.scenario.get("error_range", (0, 0))
        if first <= index < stop:
            return HTTPStatus.SERVICE_UNAVAILABLE, UNAVAILABLE_BODY, None

        dependency_started = time.perf_counter_ns()
        try:
            time.sleep(self.scenario.get("delay_ms", 0) / 1000)
            body = report_body(self.database)
        except sqlite3.Error:
            body = None
        dependency_ns = time.perf_counter_ns() - dependency_started
        if body is None:
            return HTTPStatus.SERVICE_UNAVAILABLE, UNAVAILABLE_BODY, dependency_ns

        return HTTPStatus.OK, body, dependency_ns


class ReportHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path != REPORT_PATH:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        request_id = self.headers.get("X-Pilot-Request-ID", "")
        index = self.server.request_index(request_id)
        if index is None:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return

        started = time.perf_counter_ns()
        status, body, dependency_ns = self.server.generate_report(index)
        generation_finished_ns = time.time_ns()
        write = "complete"
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            write = "disconnected"
        finally:
            self.server.publish(
                "server_result", request_id=request_id, status=status,
                generation="success" if status == HTTPStatus.OK else "error", write=write,
                generation_finished_ns=generation_finished_ns,
                duration_ns=time.perf_counter_ns() - started, dependency_ns=dependency_ns,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    def publish(kind, **fields):
        print(json.dumps({"kind": kind, "route": REPORT_PATH, **fields}), flush=True)

    with tempfile.TemporaryDirectory(prefix="report-demo-") as temp:
        database = Path(temp) / "seed.sqlite"
        seed_database(database)
        with ReportServer(database, {"name": "demo", "count": 1}, publish, args.port) as server:
            print(f"Listening at http://127.0.0.1:{server.server_port}{REPORT_PATH}", flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
