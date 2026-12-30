"""Loopback synchronous report boundary with two separately served dependencies."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from urllib.request import urlopen


@contextmanager
def endpoint(response):
    with ThreadingHTTPServer(('127.0.0.1', 0), ServiceHandler) as server:
        server.response = response
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': .02})
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            worker.join()


class ServiceHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        expected, actual = self.server.response()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(expected))
        self.end_headers()
        try:
            self.wfile.write(actual)
        except (BrokenPipeError, ConnectionResetError):
            return


def read_dependency(url):
    with urlopen(url, timeout=3) as response:
        return json.load(response)


@contextmanager
def report_services(*, omit_second):
    with endpoint(lambda: (1, b'1')) as summary, endpoint(lambda: (1, b'2')) as detail:
        def report():
            with ThreadPoolExecutor(max_workers=2) as pool:
                first, second = pool.map(read_dependency, (summary, detail))
            body = json.dumps({'detail': second, 'summary': first}, separators=(',', ':')).encode()
            return len(body), body[:-2] if omit_second else body

        with endpoint(report) as entry:
            yield entry
