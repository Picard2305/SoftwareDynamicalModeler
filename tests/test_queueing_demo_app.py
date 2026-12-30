import csv
import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from experiments.queueing_demo.app import QueueingApp


VALID_JOB = {
    "run_id": "run-a",
    "job_id": "job-a",
    "submitted_at": "2026-10-01T12:00:00Z",
    "job_type": "cpu",
}


def _start_app(tmp_path, processor, worker_count=1):
    app = QueueingApp(
        host="127.0.0.1",
        port=0,
        worker_count=worker_count,
        processor=processor,
        output_dir=tmp_path / "run",
        run_id=VALID_JOB["run_id"],
    )
    app.start()
    return app


def _request(app, path, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        f"{app.base_url}{path}",
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        response = urllib.request.urlopen(request, timeout=2)
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    with response:
        return response.status, response.read()


def test_post_jobs_acknowledges_enqueue_and_worker_receives_job(tmp_path):
    received = []
    processed = threading.Event()

    def processor(job):
        received.append(job)
        processed.set()

    app = _start_app(tmp_path, processor)
    try:
        status, body = _request(app, "/jobs", VALID_JOB)

        assert status == 202
        assert json.loads(body)["job_id"] == VALID_JOB["job_id"]
        assert processed.wait(2)
        assert received == [VALID_JOB]
    finally:
        app.stop()


def test_default_cpu_processor_finishes_accepted_job_on_shutdown(tmp_path):
    app = QueueingApp(
        host="127.0.0.1",
        port=0,
        cpu_work_units=100,
        output_dir=tmp_path / "run",
        run_id=VALID_JOB["run_id"],
    )
    app.start()
    assert _request(app, "/jobs", VALID_JOB)[0] == 202

    assert app.stop()
    assert app.snapshot()["completed_total"] == app.snapshot()["accepted_total"]


@pytest.mark.parametrize("worker_count", [0, -1])
def test_worker_count_must_be_positive(worker_count):
    with pytest.raises(ValueError):
        QueueingApp(worker_count=worker_count)


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        {"run_id": "run-a", "job_id": "job-a", "submitted_at": "2026-10-01T12:00:00Z"},
        {**VALID_JOB, "submitted_at": "not-a-timestamp"},
        {**VALID_JOB, "job_type": "unsupported"},
    ],
)
def test_invalid_jobs_are_rejected_without_processing(body, tmp_path):
    app = _start_app(tmp_path, lambda job: None)
    try:
        if isinstance(body, bytes):
            request = urllib.request.Request(
                f"{app.base_url}/jobs",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            try:
                response = urllib.request.urlopen(request, timeout=2)
            except urllib.error.HTTPError as error:
                status = error.code
            else:
                with response:
                    status = response.status
        else:
            status, _ = _request(app, "/jobs", body)

        assert 400 <= status < 500
        assert app.snapshot()["accepted_total"] == 0
    finally:
        app.stop()


def test_duplicate_job_ids_are_rejected_within_a_run(tmp_path):
    processed = threading.Event()
    app = _start_app(tmp_path, lambda job: processed.set())
    try:
        assert _request(app, "/jobs", VALID_JOB)[0] == 202
        assert processed.wait(2)

        duplicate_status, _ = _request(app, "/jobs", VALID_JOB)

        assert 400 <= duplicate_status < 500
        assert app.snapshot()["accepted_total"] == 1
    finally:
        app.stop()


def test_unknown_path_returns_not_found(tmp_path):
    app = _start_app(tmp_path, lambda job: None)
    try:
        status, _ = _request(app, "/missing")

        assert status == 404
    finally:
        app.stop()


def test_single_worker_processes_accepted_jobs_in_fifo_order(tmp_path):
    order = []
    first_started = threading.Event()
    release_first = threading.Event()
    second_processed = threading.Event()

    def processor(job):
        order.append(job["job_id"])
        if job["job_id"] == "job-a":
            first_started.set()
            release_first.wait(2)
        else:
            second_processed.set()

    app = _start_app(tmp_path, processor)
    try:
        first = {**VALID_JOB, "job_id": "job-a"}
        second = {**VALID_JOB, "job_id": "job-b"}
        assert _request(app, "/jobs", first)[0] == 202
        assert first_started.wait(2)
        assert _request(app, "/jobs", second)[0] == 202
        release_first.set()

        assert second_processed.wait(2)
        assert order == ["job-a", "job-b"]
    finally:
        release_first.set()
        app.stop()


def test_configured_workers_can_process_jobs_concurrently(tmp_path):
    started = []
    lock = threading.Lock()
    both_started = threading.Event()
    release = threading.Event()

    def processor(job):
        with lock:
            started.append(job["job_id"])
            if len(started) == 2:
                both_started.set()
        release.wait(2)

    app = _start_app(tmp_path, processor, worker_count=2)
    try:
        assert _request(app, "/jobs", {**VALID_JOB, "job_id": "job-a"})[0] == 202
        assert _request(app, "/jobs", {**VALID_JOB, "job_id": "job-b"})[0] == 202

        assert both_started.wait(2)
        assert set(started) == {"job-a", "job-b"}
    finally:
        release.set()
        app.stop()


def test_shutdown_allows_an_active_job_to_finish(tmp_path):
    started = threading.Event()
    release = threading.Event()
    processed = threading.Event()
    stopped = threading.Event()

    def processor(job):
        started.set()
        release.wait(2)
        processed.set()

    app = _start_app(tmp_path, processor)
    assert _request(app, "/jobs", VALID_JOB)[0] == 202
    assert started.wait(2)

    shutdown = threading.Thread(target=lambda: (app.stop(), stopped.set()))
    shutdown.start()
    try:
        release.set()
        assert processed.wait(2)
        assert stopped.wait(2)
    finally:
        release.set()
        shutdown.join(timeout=2)


def _read_events(output_dir):
    with (output_dir / "lifecycle-events.jsonl").open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def test_monotonic_latency_does_not_depend_on_wall_clock_changes(tmp_path, monkeypatch):
    from experiments.queueing_demo import app as app_module

    calls = 0

    def adjusted_utc():
        nonlocal calls
        calls += 1
        return "2035-01-01T00:00:00Z" if calls % 2 else "1995-01-01T00:00:00Z"

    monkeypatch.setattr(app_module, "_utc_timestamp", adjusted_utc)
    processed = threading.Event()
    app = _start_app(tmp_path, lambda job: processed.set())
    try:
        assert _request(app, "/jobs", VALID_JOB)[0] == 202
        assert processed.wait(2)
        assert app.stop()

        with (app.output_dir / "jobs.csv").open(newline="", encoding="utf-8") as stream:
            job = next(csv.DictReader(stream))
        latency_seconds = float(job["latency_seconds"])

        assert 0 <= latency_seconds < 2
    finally:
        app.stop()


def test_accepted_job_lifecycle_events_include_schema_and_causality(tmp_path):
    processed = threading.Event()
    app = _start_app(tmp_path, lambda job: processed.set())
    try:
        assert _request(app, "/jobs", VALID_JOB)[0] == 202
        assert processed.wait(2)
        assert app.stop()

        events = _read_events(app.output_dir)
        events_by_type = {event["event_type"]: event for event in events}
        enqueue = events_by_type["enqueued"]
        started = events_by_type["service_started"]
        completed = events_by_type["service_completed"]

        assert set(events_by_type) >= {"enqueued", "service_started", "service_completed"}
        assert enqueue["job_id"] == VALID_JOB["job_id"]
        assert enqueue["enqueue_sequence"] == 1
        assert enqueue["monotonic_ns"] is None
        assert enqueue["monotonic_ns_lower"] <= enqueue["monotonic_ns_upper"]
        assert started["job_id"] == enqueue["job_id"]
        assert started["enqueue_sequence"] == enqueue["enqueue_sequence"]
        assert started["monotonic_ns"] is None
        assert started["monotonic_ns_lower"] <= started["monotonic_ns_upper"]
        assert started["causal_parent_event_id"] == enqueue["event_id"]
        assert completed["causal_parent_event_id"] == started["event_id"]

        for event in events:
            assert event["run_id"] == VALID_JOB["run_id"]
            assert event["event_id"]
            assert event["event_schema_version"] == 1
            assert event["clock_domain_id"]
            assert event["producer_id"]
            assert event["producer_sequence"] >= 1
            assert event["timestamp_utc"].endswith("Z")
    finally:
        app.stop()


def test_rejected_request_records_reason_without_enqueue_event(tmp_path):
    app = _start_app(tmp_path, lambda job: None)
    try:
        rejected_job = {**VALID_JOB, "job_type": "unsupported"}
        assert 400 <= _request(app, "/jobs", rejected_job)[0] < 500
        assert app.stop()

        events = _read_events(app.output_dir)
        rejected = [event for event in events if event["event_type"] == "rejected"]

        assert len(rejected) == 1
        assert rejected[0]["job_id"] == VALID_JOB["job_id"]
        assert rejected[0]["reason"]
        assert not any(event["event_type"] == "enqueued" for event in events)
    finally:
        app.stop()


def test_shutdown_refusal_is_recorded_without_enqueueing(tmp_path):
    app = _start_app(tmp_path, lambda job: None)
    with app._state_lock:
        app._accepting = False

    try:
        status, _ = _request(app, "/jobs", VALID_JOB)
        assert status == 503
        assert app.stop()

        events = _read_events(app.output_dir)
        rejected = [event for event in events if event["event_type"] == "rejected"]

        assert len(rejected) == 1
        assert rejected[0]["job_id"] == VALID_JOB["job_id"]
        assert rejected[0]["reason"]
        assert not any(event["event_type"] == "enqueued" for event in events)
    finally:
        app.stop()


def test_success_and_failure_have_distinct_terminal_events(tmp_path):
    started = threading.Event()
    completed_jobs = []

    def processor(job):
        if job["job_id"] == "job-failure":
            raise RuntimeError("expected processing failure")
        completed_jobs.append(job["job_id"])
        if len(completed_jobs) == 1:
            started.set()

    app = _start_app(tmp_path, processor)
    try:
        assert _request(app, "/jobs", {**VALID_JOB, "job_id": "job-success"})[0] == 202
        assert _request(app, "/jobs", {**VALID_JOB, "job_id": "job-failure"})[0] == 202
        assert started.wait(2)
        assert app.stop()

        events = _read_events(app.output_dir)
        terminal_events = {
            event["job_id"]: event["event_type"]
            for event in events
            if event["event_type"] in {"service_completed", "processing_failed"}
        }

        assert terminal_events == {
            "job-success": "service_completed",
            "job-failure": "processing_failed",
        }
        assert app.snapshot()["completed_total"] == 2
        assert app.snapshot()["worker_errors"] == 1
    finally:
        app.stop()


def test_app_emits_ordered_clock_anchors_at_start_periodically_and_shutdown(tmp_path):
    app = QueueingApp(
        host="127.0.0.1",
        port=0,
        worker_count=1,
        processor=lambda job: None,
        output_dir=tmp_path / "anchored-run",
        run_id=VALID_JOB["run_id"],
        clock_anchor_interval_seconds=0.03,
    )
    app.start()
    time.sleep(0.12)

    assert app.stop()
    events = _read_events(app.output_dir)
    anchors = [event for event in events if event["event_type"] == "clock_anchor"]
    metadata = json.loads(
        (app.output_dir / "run_metadata.json").read_text(encoding="utf-8")
    )

    assert len(anchors) >= 3
    assert [anchor["anchor_sequence"] for anchor in anchors] == list(
        range(1, len(anchors) + 1)
    )
    assert anchors[0]["anchor_kind"] == "startup"
    assert anchors[-1]["anchor_kind"] == "shutdown"
    assert all(anchor["run_id"] == VALID_JOB["run_id"] for anchor in anchors)
    assert all(anchor["clock_domain_id"] == metadata["clock_domain_id"] for anchor in anchors)
    assert metadata["clock_anchor_interval_seconds"] == 0.03
    assert all(anchor["monotonic_before_ns"] <= anchor["monotonic_after_ns"] for anchor in anchors)
    assert all(anchor["anchor_scheduled_monotonic_ns"] <= anchor["anchor_actual_monotonic_ns"] for anchor in anchors)
    assert all(anchor["anchor_lateness_ns"] >= 0 for anchor in anchors)
    assert anchors[0]["anchor_interval_ns"] is None
    assert all(anchor["anchor_interval_ns"] > 0 for anchor in anchors[1:])
    periodic_anchors = [anchor for anchor in anchors if anchor["anchor_kind"] == "periodic"]
    assert len(periodic_anchors) >= 1
    anchor_interval_ns = round(app.clock_anchor_interval_seconds * 1_000_000_000)
    assert all(
        (right["anchor_scheduled_monotonic_ns"] - left["anchor_scheduled_monotonic_ns"])
        % anchor_interval_ns
        == 0
        for left, right in zip(periodic_anchors, periodic_anchors[1:])
    )
    assert all(anchor["anchor_method_version"] == 2 for anchor in anchors)
    assert all(anchor["anchor_schema_version"] == 2 for anchor in anchors)
    assert all(anchor["timestamp_utc"].endswith("Z") for anchor in anchors)
    assert all(anchor["utc_reading_precision_ns"] >= 1 for anchor in anchors)
    assert all(anchor["utc_clock_source"] for anchor in anchors)
    assert all(anchor["utc_clock_resolution_seconds"] > 0 for anchor in anchors)


def test_clock_anchor_interval_defaults_to_one_second(tmp_path):
    app = QueueingApp(output_dir=tmp_path / "run")

    assert app.clock_anchor_interval_seconds == 1.0


def test_clock_anchor_interval_must_be_positive_and_finite():
    for interval in (0, -1, float("inf")):
        with pytest.raises(ValueError):
            QueueingApp(clock_anchor_interval_seconds=interval)


def test_concurrent_enqueue_sequence_matches_single_worker_service_order(tmp_path):
    request_count = 6
    service_order = []
    all_processed = threading.Event()
    order_lock = threading.Lock()

    def processor(job):
        with order_lock:
            service_order.append(job["job_id"])
            if len(service_order) == request_count:
                all_processed.set()

    app = _start_app(tmp_path, processor)
    jobs = [{**VALID_JOB, "job_id": f"job-{index}"} for index in range(request_count)]
    responses = []
    response_lock = threading.Lock()

    def submit(job):
        response = _request(app, "/jobs", job)[0]
        with response_lock:
            responses.append(response)

    callers = [threading.Thread(target=submit, args=(job,)) for job in jobs]
    try:
        for caller in callers:
            caller.start()
        for caller in callers:
            caller.join(timeout=3)

        assert responses == [202] * request_count
        assert all_processed.wait(3)
        assert app.stop()

        events = _read_events(app.output_dir)
        enqueue_order = [
            event["job_id"]
            for event in sorted(
                (event for event in events if event["event_type"] == "enqueued"),
                key=lambda event: event["enqueue_sequence"],
            )
        ]
        service_start_order = [
            event["job_id"]
            for event in events
            if event["event_type"] == "service_started"
        ]

        assert enqueue_order == service_order
        assert service_start_order == service_order
        assert sorted(event["enqueue_sequence"] for event in events if event["event_type"] == "enqueued") == list(
            range(1, request_count + 1)
        )
    finally:
        app.stop()


def test_calibration_response_headers_are_opt_in_and_preserve_job_contract(tmp_path):
    app = _start_app(tmp_path, lambda job: None)

    def post(job, calibration):
        headers = {"Content-Type": "application/json"}
        if calibration:
            headers["X-Clock-Calibration"] = "1"
        request = urllib.request.Request(
            f"{app.base_url}/jobs",
            data=json.dumps(job).encode("utf-8"),
            headers=headers,
        )
        with urllib.request.urlopen(request, timeout=2) as response:
            return response.status, response.read(), dict(response.headers.items())

    try:
        normal_response = post({**VALID_JOB, "job_id": "normal"}, False)
        calibration_response = post({**VALID_JOB, "job_id": "calibration"}, True)

        assert normal_response[:2] == (202, b'{"job_id": "normal"}')
        assert not any(name.lower().startswith("x-app-") for name in normal_response[2])
        assert calibration_response[:2] == (202, b'{"job_id": "calibration"}')
        calibration_headers = {
            name.lower(): value for name, value in calibration_response[2].items()
        }
        domain = calibration_headers["x-app-clock-domain"]
        assert domain.startswith("app:")
        receive_before = int(calibration_headers["x-app-receive-before-monotonic-ns"])
        receive_after = int(calibration_headers["x-app-receive-after-monotonic-ns"])
        response_before = int(calibration_headers["x-app-response-before-monotonic-ns"])
        response_after = int(calibration_headers["x-app-response-after-monotonic-ns"])
        assert receive_before <= receive_after <= response_before <= response_after
    finally:
        app.stop()
