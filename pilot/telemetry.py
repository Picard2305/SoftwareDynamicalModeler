"""OTLP/HTTP log publishing and an append-only local capture backend."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen

from google.protobuf.json_format import MessageToDict, ParseDict
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
    ExportLogsServiceResponse,
)

from pilot.queue_evaluate import KINDS as QUEUE_EVENTS


ROUTE = "/report"
EVENTS = {"window", "client_start", "client_result", "server_result"}
SCOPE_NAME = "report-pilot"
SCOPE_VERSION = "1"
QUEUE_SCOPE = "queue-report-pilot"
OTLP_CONTENT_TYPE = "application/x-protobuf"
MAX_BATCH_BYTES = 2_000_000


def _encode_batch(events, workload):
    batch = ExportLogsServiceRequest()
    resource = batch.resource_logs.add()
    for key, value in (
        ("service.name", QUEUE_SCOPE if workload == "queue_report" else "synchronous-report-pilot"),
        ("deployment.environment.name", "local"),
    ):
        resource.resource.attributes.add(key=key).value.string_value = value
    scope = resource.scope_logs.add()
    scope.scope.name = QUEUE_SCOPE if workload == "queue_report" else SCOPE_NAME
    scope.scope.version = SCOPE_VERSION
    for event in events:
        record = scope.log_records.add(
            event_name=event["kind"],
            time_unix_nano=event["event_ns"],
            observed_time_unix_nano=event["observed_ns"],
        )
        if workload == "queue_report":
            record.attributes.add(key="report.operation").value.string_value = "generate_report"
        else:
            record.attributes.add(key="http.route").value.string_value = ROUTE
        record.body.string_value = json.dumps(event, sort_keys=True, separators=(",", ":"))
    return batch.SerializeToString()


class Publisher:
    def __init__(self, scenario, event_filter, *, workload="http"):
        self.scenario = scenario
        self.event_filter = event_filter
        self.workload = workload
        self.events = []
        self.lock = threading.Lock()

    def emit(self, kind, *, event_ns=None, **fields):
        if self.event_filter(kind, fields):
            observed = time.time_ns()
            with self.lock:
                self.events.append({
                    "kind": kind, "scenario": self.scenario,
                    **({"workload": self.workload} if self.workload == "queue_report" else {"route": ROUTE}),
                    "event_ns": observed if event_ns is None else event_ns,
                    "observed_ns": observed, **fields,
                })

    def drain(self):
        with self.lock:
            events, self.events = self.events, []
        return events

    def export(self, endpoint, *, events=None, timeout=5):
        if events is None:
            with self.lock:
                events = tuple(self.events)
        request = Request(endpoint, _encode_batch(events, self.workload), {"Content-Type": OTLP_CONTENT_TYPE})
        with urlopen(request, timeout=timeout) as response:
            acknowledgement = ExportLogsServiceResponse.FromString(response.read())
            if acknowledgement.partial_success.rejected_log_records:
                raise RuntimeError("OTLP receiver rejected pilot records")


class CaptureBackend(ThreadingHTTPServer):
    def __init__(self, output, port):
        self.output = output
        self.lock = threading.Lock()
        super().__init__(("127.0.0.1", port), CaptureHandler)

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

    def append_batch(self, batch):
        envelope = {"received_unix_ns": time.time_ns(), "otlp": MessageToDict(batch)}
        with self.lock, self.output.open("a", encoding="utf-8") as output:
            output.write(json.dumps(envelope, separators=(",", ":")) + "\n")


class CaptureHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != "/v1/logs":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if self.headers.get("Content-Type") != OTLP_CONTENT_TYPE or not 0 < length <= MAX_BATCH_BYTES:
            self.send_error(400)
            return
        payload = self.rfile.read(length)
        if len(payload) != length:
            self.send_error(400)
            return
        try:
            batch = ExportLogsServiceRequest.FromString(payload)
        except DecodeError:
            self.send_error(400)
            return

        rejected = self.server.append_batch(batch)
        body = b''
        if rejected:
            acknowledgement = ExportLogsServiceResponse()
            acknowledgement.partial_success.rejected_log_records = rejected
            acknowledgement.partial_success.error_message = "Records failed managed source validation"
            body = acknowledgement.SerializeToString()
        self.send_response(200)
        self.send_header("Content-Type", OTLP_CONTENT_TYPE)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)


def _decode_event(resource, scope, record):
    event = json.loads(record.body.string_value)
    attributes = {item.key: item.value.string_value for item in record.attributes}
    if scope.name == QUEUE_SCOPE:
        resources = {item.key: item.value.string_value for item in resource.attributes}
        valid_identity = (
            resources.get("service.name") == QUEUE_SCOPE
            and resources.get("deployment.environment.name") == "local"
            and attributes.get("report.operation") == "generate_report"
            and event.get("workload") == "queue_report"
            and event["kind"] in QUEUE_EVENTS
        )
    else:
        valid_identity = (
            scope.name == SCOPE_NAME and attributes.get("http.route") == ROUTE
            and event.get("route") == ROUTE and event["kind"] in EVENTS
        )
    if (
        not valid_identity or scope.version != SCOPE_VERSION or record.event_name != event["kind"]
        or record.time_unix_nano != event["event_ns"]
        or record.observed_time_unix_nano != event["observed_ns"]
    ):
        raise ValueError("Unexpected pilot telemetry schema")
    return event


def read_capture(path, *, decode=_decode_event):
    with path.open(encoding="utf-8") as source:
        for line in source:
            envelope = json.loads(line)
            batch = ParseDict(envelope["otlp"], ExportLogsServiceRequest())
            received_ns = envelope["received_unix_ns"]
            for resource in batch.resource_logs:
                for scope in resource.scope_logs:
                    for record in scope.log_records:
                        yield {**decode(resource.resource, scope.scope, record), "received_ns": received_ns}
