import json
import math
import queue
import statistics
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from experiments.queueing_demo.events import (
    DEFAULT_EVENT_BUFFER_CAPACITY,
    EventStreamWriter,
    utc_timestamp,
)
from experiments.queueing_demo.telemetry import RunArtifacts


_REQUIRED_JOB_FIELDS = {"run_id", "job_id", "submitted_at", "job_type"}
_MAX_REQUEST_BYTES = 65536
_MAX_CPU_WORK_UNITS = 1000000


def _utc_timestamp():
    return utc_timestamp()


class _QueueingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = False
    block_on_close = True


class _DispatchQueue(queue.Queue):
    """Bracket removal while the queue mutex is held, after any idle wait."""

    def __init__(self, counter):
        super().__init__()
        self.counter = counter

    def _get(self):
        lower = self.counter.read()
        item = super()._get()
        upper = self.counter.read()
        return item, (lower, upper)


class _RequestHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def do_POST(self):
        if self.path != "/jobs":
            self._send_json(404, {"error": "not found"})
            return

        calibration_requested = self.headers.get("X-Clock-Calibration") == "1"
        calibration_bounds = None
        if calibration_requested:
            calibration_bounds = {
                "receive_before_ns": time.monotonic_ns(),
                "receive_after_ns": time.monotonic_ns(),
                "clock_domain_id": self.server.app._event_writer.clock_domain_id,
            }

        try:
            content_length = int(self.headers.get("Content-Length", ""))
        except ValueError as error:
            self.server.app.record_rejection(None, error)
            self._send_json(400, {"error": "invalid content length"})
            return

        if content_length < 0 or content_length > _MAX_REQUEST_BYTES:
            self.server.app.record_rejection(None, "invalid request size")
            self._send_json(400, {"error": "invalid request size"})
            return

        payload = None
        try:
            payload = json.loads(self.rfile.read(content_length))
            job = self.server.app.validate_job(payload)
        except (UnicodeDecodeError, ValueError, TypeError) as error:
            self.server.app.record_rejection(payload, error)
            self._send_json(400, {"error": "invalid job request"})
            return

        try:
            self.server.app.enqueue(job)
        except ValueError as error:
            self.server.app.record_rejection(job, error)
            self._send_json(400, {"error": "invalid job request"})
            return
        except RuntimeError as error:
            self.server.app.record_rejection(job, error)
            self._send_json(503, {"error": "application is shutting down"})
            return

        self._send_json(202, {"job_id": job["job_id"]}, calibration_bounds)

    def do_GET(self):
        if self.path == "/clock-calibration":
            bounds = {
                "receive_before_ns": time.monotonic_ns(),
                "receive_after_ns": time.monotonic_ns(),
                "clock_domain_id": self.server.app._event_writer.clock_domain_id,
            }
            self._send_json(200, {"calibration": "ok"}, bounds)
            return
        self._send_json(404, {"error": "not found"})

    def _send_json(self, status, payload, calibration_bounds=None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if calibration_bounds is not None:
            response_before_ns = time.monotonic_ns()
            self.send_header("X-App-Clock-Domain", calibration_bounds["clock_domain_id"])
            self.send_header(
                "X-App-Receive-Before-Monotonic-Ns",
                str(calibration_bounds["receive_before_ns"]),
            )
            self.send_header(
                "X-App-Receive-After-Monotonic-Ns",
                str(calibration_bounds["receive_after_ns"]),
            )
            self.send_header(
                "X-App-Response-Before-Monotonic-Ns",
                str(response_before_ns),
            )
            self.send_header(
                "X-App-Response-After-Monotonic-Ns",
                str(time.monotonic_ns()),
            )
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_string, *args):
        return


class QueueingApp:
    def __init__(
        self,
        host="127.0.0.1",
        port=8000,
        worker_count=1,
        processor=None,
        cpu_work_units=100000,
        drain_timeout_seconds=5.0,
        output_dir=None,
        run_id=None,
        sampling_interval_seconds=1.0,
        event_buffer_capacity=DEFAULT_EVENT_BUFFER_CAPACITY,
        clock_anchor_interval_seconds=1.0,
        shared_counter=None,
    ):
        if not isinstance(host, str) or not host:
            raise ValueError("host must be a non-empty string")
        if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
            raise ValueError("port must be an integer between 0 and 65535")
        if isinstance(worker_count, bool) or not isinstance(worker_count, int) or worker_count < 1:
            raise ValueError("worker_count must be a positive integer")
        if isinstance(cpu_work_units, bool) or not isinstance(cpu_work_units, int):
            raise ValueError("cpu_work_units must be a nonnegative integer")
        if not 0 <= cpu_work_units <= _MAX_CPU_WORK_UNITS:
            raise ValueError("cpu_work_units is outside the supported range")
        if not isinstance(drain_timeout_seconds, (int, float)) or isinstance(drain_timeout_seconds, bool):
            raise ValueError("drain_timeout_seconds must be a nonnegative number")
        if not math.isfinite(drain_timeout_seconds) or drain_timeout_seconds < 0:
            raise ValueError("drain_timeout_seconds must be a nonnegative finite number")
        if processor is not None and not callable(processor):
            raise ValueError("processor must be callable")
        if output_dir is None:
            raise ValueError("output_dir is required")
        if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
            raise ValueError("run_id must be a non-empty string")
        if not isinstance(sampling_interval_seconds, (int, float)) or isinstance(
            sampling_interval_seconds, bool
        ):
            raise ValueError("sampling_interval_seconds must be a positive number")
        if not math.isfinite(sampling_interval_seconds) or sampling_interval_seconds <= 0:
            raise ValueError("sampling_interval_seconds must be a positive finite number")
        if not isinstance(clock_anchor_interval_seconds, (int, float)) or isinstance(
            clock_anchor_interval_seconds, bool
        ):
            raise ValueError("clock_anchor_interval_seconds must be a positive number")
        if not math.isfinite(clock_anchor_interval_seconds) or clock_anchor_interval_seconds <= 0:
            raise ValueError("clock_anchor_interval_seconds must be a positive finite number")
        if (
            isinstance(event_buffer_capacity, bool)
            or not isinstance(event_buffer_capacity, int)
            or event_buffer_capacity < 1
        ):
            raise ValueError("event_buffer_capacity must be a positive integer")

        self.host = host
        self.port = port
        self.worker_count = worker_count
        self.cpu_work_units = cpu_work_units
        self.drain_timeout_seconds = float(drain_timeout_seconds)
        self.output_dir = output_dir
        self.run_id = run_id or uuid.uuid4().hex
        self.sampling_interval_seconds = float(sampling_interval_seconds)
        self.event_buffer_capacity = event_buffer_capacity
        self.clock_anchor_interval_seconds = float(clock_anchor_interval_seconds)
        self._processor = processor if processor is not None else self._process_cpu_job
        self._shared_counter = shared_counter
        self._shared_start_ticks = None
        self._jobs = _DispatchQueue(shared_counter) if shared_counter is not None else queue.Queue()
        self._state_lock = threading.RLock()
        self._stop_lock = threading.Lock()
        self._accepting = False
        self._server = None
        self._server_thread = None
        self._workers = []
        self._sampler_thread = None
        self._sampler_stop = threading.Event()
        self._artifacts = None
        self._event_writer = None
        self._event_finalizer_thread = None
        self._enqueue_sequence = 0
        self._started_once = False
        self._clean_shutdown = True
        self._waiting_depth = 0
        self._active_jobs = 0
        self._accepted_total = 0
        self._completed_total = 0
        self._worker_errors = 0
        self._job_records = {}
        self._pending_latencies = []
        self._start_time_utc = None
        self.base_url = None

    def start(self):
        with self._state_lock:
            if self._started_once:
                raise RuntimeError("application can only be started once")
            if self._shared_counter is not None:
                self._shared_start_ticks = self._shared_counter.read()
            server = _QueueingHTTPServer((self.host, self.port), _RequestHandler)
            try:
                artifacts = RunArtifacts(self.output_dir)
            except BaseException:
                server.server_close()
                raise

            event_writer = EventStreamWriter(
                self.output_dir,
                self.run_id,
                buffer_capacity=self.event_buffer_capacity,
            )
            event_writer.start()
            event_writer.record_clock_anchor(anchor_kind="startup")
            server.app = self
            self._server = server
            self._artifacts = artifacts
            self._event_writer = event_writer
            self._started_once = True
            self._start_time_utc = _utc_timestamp()
            self.port = server.server_address[1]
            display_host = f"[{self.host}]" if ":" in self.host else self.host
            self.base_url = f"http://{display_host}:{self.port}"
            self._accepting = True
            self._workers = [
                threading.Thread(
                    target=self._worker_loop,
                    name=f"queueing-worker-{index + 1}",
                    daemon=True,
                )
                for index in range(self.worker_count)
            ]
            for worker in self._workers:
                worker.start()
            self._server_thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.05},
                name="queueing-http-server",
                daemon=True,
            )
            self._server_thread.start()
            self._record_sample()
            self._sampler_thread = threading.Thread(
                target=self._sampling_loop,
                name="queueing-telemetry-sampler",
                daemon=True,
            )
            self._sampler_thread.start()
        return self

    def stop(self):
        with self._stop_lock:
            with self._state_lock:
                server = self._server
                if server is None:
                    return self._clean_shutdown
                self._accepting = False
                server_thread = self._server_thread
                workers = tuple(self._workers)
                sampler_thread = self._sampler_thread

            server.shutdown()
            server.server_close()
            if server_thread is not None:
                server_thread.join(timeout=self.drain_timeout_seconds)
            clean_server = server_thread is None or not server_thread.is_alive()

            for _ in workers:
                self._jobs.put(None)

            deadline = time.monotonic() + self.drain_timeout_seconds
            for worker in workers:
                worker.join(timeout=max(0.0, deadline - time.monotonic()))
            clean_workers = all(not worker.is_alive() for worker in workers)

            self._sampler_stop.set()
            if sampler_thread is not None:
                sampler_thread.join(timeout=max(1.0, self.sampling_interval_seconds * 2))
            clean_sampler = sampler_thread is None or not sampler_thread.is_alive()

            self._record_sample()
            with self._state_lock:
                end_time_utc = _utc_timestamp()
                clean_shutdown = clean_server and clean_workers and clean_sampler
                self._clean_shutdown = clean_shutdown
                snapshot = self._snapshot_locked()
                for job_record in self._job_records.values():
                    if job_record["result"] != "accepted":
                        continue
                    job_record["shutdown_event_id"] = self._event_writer.record(
                        "unfinished_at_shutdown",
                        job_record["job_id"],
                        enqueue_sequence=job_record["enqueue_sequence"],
                        causal_parent_event_id=job_record["last_event_id"],
                        occupancy={
                            "waiting_depth": snapshot["waiting_depth"],
                            "active_jobs": snapshot["active_jobs"],
                            "unfinished_backlog": snapshot["unfinished_backlog"],
                        },
                    )
                self._event_writer.record_clock_anchor(anchor_kind="shutdown")
                end_time_utc = _utc_timestamp()
                jobs = []
                for job_record in self._job_records.values():
                    job = {
                        field: job_record[field]
                        for field in (
                            "run_id",
                            "job_id",
                            "submitted_at",
                            "accepted_at_utc",
                            "completed_at_utc",
                            "latency_seconds",
                            "result",
                        )
                    }
                    if job["result"] == "accepted":
                        job["result"] = "unfinished"
                    jobs.append(job)
                event_metadata = self._event_writer.metadata()
                metadata = {
                    "run_id": self.run_id,
                    "start_time_utc": self._start_time_utc,
                    "end_time_utc": end_time_utc,
                    "sampling_interval_seconds": self.sampling_interval_seconds,
                    "clock_anchor_interval_seconds": self.clock_anchor_interval_seconds,
                    "worker_count": self.worker_count,
                    "cpu_work_units": self.cpu_work_units,
                    "app_version": None,
                    "accepted_total": snapshot["accepted_total"],
                    "completed_total": snapshot["completed_total"],
                    "unfinished_backlog": snapshot["unfinished_backlog"],
                    "worker_errors": snapshot["worker_errors"],
                    "clean_shutdown": clean_shutdown,
                    "clock_domain_id": event_metadata["clock_domain_id"],
                    "clock_source": event_metadata["clock_source"],
                    "utc_clock_source": event_metadata["utc_clock_source"],
                    "utc_clock_resolution_seconds": event_metadata["utc_clock_resolution_seconds"],
                    "cross_process_alignment": "unsupported",
                    "event_buffer_capacity": event_metadata["queue_capacity"],
                }
                if self._shared_counter is not None:
                    metadata["shared_counter"] = {
                        "domain_id": self._shared_counter.domain_id,
                        "frequency_hz": self._shared_counter.frequency_hz,
                        "start_ticks": self._shared_start_ticks,
                        "end_ticks": self._shared_counter.read(),
                        "source": "Windows QueryPerformanceCounter",
                    }
                artifacts = self._artifacts
                event_writer = self._event_writer
                self._server = None
                self._server_thread = None
                self._workers = []
                self._sampler_thread = None
                self._artifacts = None

            if clean_workers:
                event_metadata = event_writer.close()
                metadata["event_recording"] = event_metadata
                metadata["event_data_eligible"] = event_metadata["event_data_eligible"]
                metadata["analysis_eligibility"] = event_metadata["analysis_eligibility"]
            else:
                metadata["event_data_eligible"] = False
                metadata["analysis_eligibility"] = {
                    "primary_queue_reconstruction": False,
                    "nrmse": False,
                }
                metadata["event_ineligibility_reasons"] = ["worker_did_not_drain"]
                self._event_finalizer_thread = threading.Thread(
                    target=self._close_events_after_workers,
                    args=(workers, event_writer),
                    name="queueing-event-finalizer",
                    daemon=True,
                )
                self._event_finalizer_thread.start()
            artifacts.finalize(jobs, metadata)
            return clean_shutdown

    @staticmethod
    def _close_events_after_workers(workers, event_writer):
        for worker in workers:
            worker.join()
        event_writer.close()

    def validate_job(self, payload):
        if not isinstance(payload, dict) or set(payload) != _REQUIRED_JOB_FIELDS:
            raise ValueError("job must contain the supported fields")

        for field in ("run_id", "job_id", "submitted_at", "job_type"):
            if not isinstance(payload[field], str) or not payload[field].strip():
                raise ValueError("job fields must be non-empty strings")

        if payload["run_id"] != self.run_id:
            raise ValueError("job run ID does not match the active run")
        if payload["job_type"] != "cpu":
            raise ValueError("unsupported job type")

        timestamp = payload["submitted_at"]
        if timestamp.endswith("Z"):
            timestamp = f"{timestamp[:-1]}+00:00"
        try:
            submitted_at = datetime.fromisoformat(timestamp)
        except ValueError as error:
            raise ValueError("submitted_at must be a UTC timestamp") from error
        if submitted_at.tzinfo is None or submitted_at.utcoffset() != timedelta(0):
            raise ValueError("submitted_at must be a UTC timestamp")

        return dict(payload)

    def enqueue(self, job):
        with self._state_lock:
            if not self._accepting:
                raise RuntimeError("application is not accepting jobs")
            if job["job_id"] in self._job_records:
                raise ValueError("job_id must be unique within a run")

            lower_bound_ns = time.monotonic_ns()
            self._enqueue_sequence += 1
            enqueue_sequence = self._enqueue_sequence
            shared_lower = self._shared_counter.read() if self._shared_counter is not None else None
            self._jobs.put((job, enqueue_sequence))
            shared_upper = self._shared_counter.read() if self._shared_counter is not None else None
            upper_bound_ns = time.monotonic_ns()
            accepted_at_utc = _utc_timestamp()
            self._waiting_depth += 1
            self._accepted_total += 1
            event_id = self._event_writer.record(
                "enqueued",
                job["job_id"],
                enqueue_sequence=enqueue_sequence,
                monotonic_ns=None,
                monotonic_bounds=(lower_bound_ns, upper_bound_ns),
                event_fields=self._shared_fields(shared_lower, shared_upper),
                occupancy={
                    "waiting_depth": self._waiting_depth,
                    "active_jobs": self._active_jobs,
                    "unfinished_backlog": self._waiting_depth + self._active_jobs,
                },
            )
            self._job_records[job["job_id"]] = {
                "run_id": job["run_id"],
                "job_id": job["job_id"],
                "submitted_at": job["submitted_at"],
                "accepted_at_utc": accepted_at_utc,
                "completed_at_utc": "",
                "latency_seconds": "",
                "result": "accepted",
                "accepted_at_monotonic_ns": upper_bound_ns,
                "enqueue_lower_bound_ns": lower_bound_ns,
                "enqueue_sequence": enqueue_sequence,
                "enqueue_event_id": event_id,
                "last_event_id": event_id,
            }

    def record_rejection(self, payload, reason):
        job_id = payload.get("job_id") if isinstance(payload, dict) else None
        event_writer = self._event_writer
        if event_writer is not None:
            event_writer.record("rejected", job_id, reason=str(reason))

    def snapshot(self):
        with self._state_lock:
            return self._snapshot_locked()

    def _snapshot_locked(self):
        return {
            "accepted_total": self._accepted_total,
            "completed_total": self._completed_total,
            "waiting_depth": self._waiting_depth,
            "active_jobs": self._active_jobs,
            "unfinished_backlog": self._waiting_depth + self._active_jobs,
            "worker_errors": self._worker_errors,
        }

    def _sampling_loop(self):
        current_time = time.monotonic()
        next_sample = current_time + self.sampling_interval_seconds
        anchor_interval_ns = round(self.clock_anchor_interval_seconds * 1_000_000_000)
        next_anchor_deadline_ns = time.monotonic_ns() + anchor_interval_ns
        while not self._sampler_stop.is_set():
            next_anchor_deadline = next_anchor_deadline_ns / 1_000_000_000
            next_deadline = min(next_sample, next_anchor_deadline)
            remaining = max(0.0, next_deadline - time.monotonic())
            if self._sampler_stop.wait(remaining):
                return
            current_time = time.monotonic()
            current_monotonic_ns = time.monotonic_ns()
            if current_monotonic_ns >= next_anchor_deadline_ns:
                self._event_writer.record_clock_anchor(
                    anchor_kind="periodic",
                    scheduled_monotonic_ns=next_anchor_deadline_ns,
                )
                next_anchor_deadline_ns += anchor_interval_ns
                capture_monotonic_ns = time.monotonic_ns()
                while next_anchor_deadline_ns <= capture_monotonic_ns:
                    next_anchor_deadline_ns += anchor_interval_ns
            if current_time >= next_sample:
                self._record_sample()
                next_sample += self.sampling_interval_seconds
                if next_sample <= current_time:
                    next_sample = current_time + self.sampling_interval_seconds

    def _record_sample(self):
        with self._state_lock:
            latencies = self._pending_latencies
            self._pending_latencies = []
            snapshot = self._snapshot_locked()
            sample = {
                "timestamp_utc": _utc_timestamp(),
                **snapshot,
                "completed_since_previous_sample": len(latencies),
                "completed_job_latency_count": len(latencies),
                "completed_latency_mean_seconds": statistics.fmean(latencies) if latencies else "",
                "completed_latency_median_seconds": statistics.median(latencies) if latencies else "",
                "completed_latency_p95_seconds": self._percentile_95(latencies),
                "completed_latency_max_seconds": max(latencies) if latencies else "",
            }
            artifacts = self._artifacts
        if artifacts is not None:
            artifacts.record_sample(sample)

    def _shared_fields(self, lower, upper):
        if self._shared_counter is None:
            return None
        return {"shared_counter_domain_id": self._shared_counter.domain_id,
                "shared_counter_frequency_hz": self._shared_counter.frequency_hz,
                "shared_counter_lower_ticks": lower, "shared_counter_upper_ticks": upper}

    def _worker_loop(self):
        while True:
            dequeue_lower_bound_ns = time.monotonic_ns()
            item = self._jobs.get()
            dequeue_upper_bound_ns = time.monotonic_ns()
            shared_dispatch = None
            if self._shared_counter is not None:
                item, shared_dispatch = item
            if item is None:
                self._jobs.task_done()
                return

            job, enqueue_sequence = item
            with self._state_lock:
                self._waiting_depth -= 1
                self._active_jobs += 1
                record = self._job_records[job["job_id"]]
                accepted_at_monotonic_ns = record["accepted_at_monotonic_ns"]
                service_started_event_id = self._event_writer.record(
                    "service_started",
                    job["job_id"],
                    enqueue_sequence=enqueue_sequence,
                    causal_parent_event_id=record["enqueue_event_id"],
                    worker_id=threading.current_thread().name,
                    monotonic_ns=None,
                    monotonic_bounds=(
                        max(dequeue_lower_bound_ns, record["enqueue_lower_bound_ns"]),
                        dequeue_upper_bound_ns,
                    ),
                    event_fields=self._shared_fields(*shared_dispatch) if shared_dispatch else None,
                    occupancy={
                        "waiting_depth": self._waiting_depth,
                        "active_jobs": self._active_jobs,
                        "unfinished_backlog": self._waiting_depth + self._active_jobs,
                    },
                )
                record["last_event_id"] = service_started_event_id

            failed = False
            try:
                self._processor(job)
            except Exception:
                failed = True
            finally:
                completed_at_monotonic_ns = time.monotonic_ns()
                shared_completion = self._shared_counter.read() if self._shared_counter is not None else None
                latency_seconds = (
                    completed_at_monotonic_ns - accepted_at_monotonic_ns
                ) / 1_000_000_000
                with self._state_lock:
                    self._active_jobs -= 1
                    self._completed_total += 1
                    if failed:
                        self._worker_errors += 1
                    self._pending_latencies.append(latency_seconds)
                    record = self._job_records[job["job_id"]]
                    record["completed_at_utc"] = _utc_timestamp()
                    record["latency_seconds"] = latency_seconds
                    record["result"] = "processing_error" if failed else "success"
                    terminal_event_id = self._event_writer.record(
                        "processing_failed" if failed else "service_completed",
                        job["job_id"],
                        enqueue_sequence=enqueue_sequence,
                        causal_parent_event_id=record["last_event_id"],
                        worker_id=threading.current_thread().name,
                        monotonic_ns=completed_at_monotonic_ns,
                        event_fields=self._shared_fields(shared_completion, shared_completion),
                        occupancy={
                            "waiting_depth": self._waiting_depth,
                            "active_jobs": self._active_jobs,
                            "unfinished_backlog": self._waiting_depth + self._active_jobs,
                        },
                    )
                    record["last_event_id"] = terminal_event_id
                self._jobs.task_done()

    @staticmethod
    def _percentile_95(values):
        if not values:
            return ""
        ordered = sorted(values)
        index = max(0, math.ceil(0.95 * len(ordered)) - 1)
        return ordered[index]

    def _process_cpu_job(self, job):
        state = 0
        for unit in range(self.cpu_work_units):
            state = (state * 31 + unit) % 1000003
        return state
