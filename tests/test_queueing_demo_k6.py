import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_k6_launcher_claims_new_output_before_invoking_k6(tmp_path, monkeypatch):
    from experiments.queueing_demo import k6_runner

    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(k6_runner.subprocess, "run", fake_run)
    output_dir = tmp_path / "new-run"

    result = k6_runner.run_k6(
        target_url="http://127.0.0.1:8000/jobs",
        run_id="new-run",
        output_dir=output_dir,
        k6_executable="fake-k6",
    )

    assert result == 0
    assert output_dir.is_dir()
    assert len(calls) == 1
    assert str(output_dir / "metrics.json") in calls[0][0][3]
    assert calls[0][1]["env"]["OUTPUT_DIR"] == str(output_dir)
    with pytest.raises(FileExistsError, match="already exists"):
        k6_runner.run_k6(
            target_url="http://127.0.0.1:8000/jobs",
            run_id="new-run",
            output_dir=output_dir,
            k6_executable="fake-k6",
        )
    assert len(calls) == 1


def test_k6_version_is_read_from_the_installed_executable(monkeypatch):
    from experiments.queueing_demo import k6_runner

    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(stdout="k6 v2.2.0\n")

    monkeypatch.setattr(k6_runner.subprocess, "run", fake_run)

    version = k6_runner.get_k6_version(k6_executable="fake-k6")

    assert version == "k6 v2.2.0"
    assert calls == [(["fake-k6", "version"], {"capture_output": True, "text": True, "check": True})]


def test_k6_launcher_refuses_existing_output_without_changing_it(tmp_path):
    output_dir = tmp_path / "existing-run"
    output_dir.mkdir()
    sentinel = output_dir / "metrics.json"
    sentinel.write_text("previous run data", encoding="utf-8")

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "experiments.queueing_demo.k6_runner",
            "--output-dir",
            str(output_dir),
            "--target-url",
            "http://127.0.0.1:8000/jobs",
            "--run-id",
            "existing-run",
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "already exists" in result.stderr
    assert sentinel.read_text(encoding="utf-8") == "previous run data"


def test_k6_job_ids_remain_unique_across_sequential_scenarios(tmp_path):
    k6 = shutil.which("k6")
    if k6 is None:
        pytest.skip("k6 is required for this integration test")

    requests = []

    class JobHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload_size = int(self.headers["Content-Length"])
            payload = json.loads(self.rfile.read(payload_size))
            requests.append((time.monotonic(), payload))
            self.send_response(202)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), JobHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        source_path = (
            Path(__file__).parents[1]
            / "experiments"
            / "queueing_demo"
            / "load.js"
        )
        source = source_path.read_text(encoding="utf-8")
        schedule_selector = "const schedule = smokeMode ? smokeSchedule : stepSchedule;"
        short_schedule = '''const schedule = smokeMode ? smokeSchedule : [
  { name: "first", startTime: "0s", duration: "2s", rate: 2, preAllocatedVUs: 2, maxVUs: 4 },
  { name: "second", startTime: "2s", duration: "2s", rate: 2, preAllocatedVUs: 2, maxVUs: 4 },
];'''
        assert schedule_selector in source
        test_script = tmp_path / "load.js"
        test_script.write_text(source.replace(schedule_selector, short_schedule), encoding="utf-8")
        output_dir = tmp_path / "output"
        output_dir.mkdir()
        metrics_path = output_dir / "metrics.json"
        environment = os.environ.copy()
        environment.update(
            {
                "TARGET_URL": f"http://127.0.0.1:{server.server_port}/jobs",
                "RUN_ID": "cross-step-test",
                "JOB_TYPE": "cpu",
                "OUTPUT_DIR": str(output_dir),
                "SMOKE": "0",
            }
        )
        started_at = time.monotonic()
        result = subprocess.run(
            [k6, "run", "--out", f"json={metrics_path}", str(test_script)],
            check=False,
            capture_output=True,
            text=True,
            env=environment,
            timeout=30,
        )

        assert result.returncode == 0, result.stderr
        observed = [record for record in requests if record[0] - started_at >= 2]
        assert observed
        job_ids = [payload["job_id"] for _, payload in requests]
        assert len(job_ids) > 1
        assert len(set(job_ids)) == len(job_ids)
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)


def test_k6_workload_uses_open_model_and_one_request_per_iteration():
    script_path = (
        Path(__file__).parents[1]
        / "experiments"
        / "queueing_demo"
        / "load.js"
    )
    script = script_path.read_text(encoding="utf-8")

    assert 'import http from "k6/http";' in script
    assert "constant-arrival-rate" in script
    assert "preAllocatedVUs" in script
    assert "maxVUs" in script
    assert script.count("http.post(") == 1
    assert "exec.scenario.iterationInTest" in script
    assert all(name in script for name in ("step_1", "step_2", "step_3", "step_4"))
    assert "startTime" in script
    assert "duration" in script
    assert "sleep(" not in script
    assert "Math.random" not in script
    assert "ramping-vus" not in script


def test_k6_summary_contains_numeric_counts_and_consistent_latency_fields(tmp_path):
    k6 = shutil.which("k6")
    if k6 is None:
        pytest.skip("k6 is required for this integration test")

    received = []

    class JobHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(202)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), JobHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        source_path = (
            Path(__file__).parents[1]
            / "experiments"
            / "queueing_demo"
            / "load.js"
        )
        output_dir = tmp_path / "output"
        output_dir.mkdir()
        environment = os.environ.copy()
        environment.update(
            {
                "TARGET_URL": f"http://127.0.0.1:{server.server_port}/jobs",
                "RUN_ID": "summary-test",
                "JOB_TYPE": "cpu",
                "OUTPUT_DIR": str(output_dir),
                "SMOKE": "1",
            }
        )
        result = subprocess.run(
            [k6, "run", str(source_path)],
            check=False,
            capture_output=True,
            text=True,
            env=environment,
            timeout=30,
        )

        assert result.returncode == 0, result.stderr
        summary_path = output_dir / "k6-summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        count_values = [
            summary["iterations_completed"],
            summary["requests_completed"],
            summary["request_attempts_started"],
            summary["request_attempts_completed"],
            summary["dropped_iterations"],
            summary["outcomes"]["accepted"],
            summary["outcomes"]["non_accepted_responses"],
            summary["outcomes"]["transport_errors"],
            summary["latency_ms"]["count"],
        ]
        assert received
        assert all(isinstance(value, (int, float)) and value >= 0 for value in count_values)
        assert summary["requests_completed"] == len(received)
        assert summary["outcomes"]["accepted"] == len(received)
        assert summary["request_attempts_started"] == summary["request_attempts_completed"]
        assert summary["latency_ms"]["count"] == summary["requests_completed"]
        assert isinstance(summary["outcomes"]["http_failure_rate"], (int, float))
        assert all(
            isinstance(summary["latency_ms"][field], (int, float))
            and summary["latency_ms"][field] >= 0
            for field in ("mean", "median", "p95", "max")
        )
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)


def test_k6_workload_keeps_target_and_run_settings_external():
    script_path = (
        Path(__file__).parents[1]
        / "experiments"
        / "queueing_demo"
        / "load.js"
    )
    script = script_path.read_text(encoding="utf-8")

    assert "__ENV.TARGET_URL" in script
    assert "__ENV.RUN_ID" in script
    assert "__ENV.JOB_TYPE" in script
    assert "__ENV.OUTPUT_DIR" in script
    assert "__ENV.SMOKE" in script
    assert "dropped_iterations" in script
    assert 'new Counter("request_attempts_started")' in script
    assert 'new Counter("request_attempts_completed")' in script
    assert "request_attempts_started:" in script
    assert "request_attempts_completed:" in script
    assert "handleSummary" in script
    assert "discardResponseBodies: true" in script
    assert "response.body" not in script
    assert "console.log" not in script
    assert "http://127.0.0.1" not in script


def test_fixed_service_runner_exposes_event_buffer_capacity_option():
    runner_path = (
        Path(__file__).parents[1]
        / "runs"
        / "run_queue_service_time_profile.py"
    )
    result = subprocess.run(
        [sys.executable, str(runner_path), "--help"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 0
    assert "--event-buffer-capacity" in result.stdout
    assert "65536" in result.stdout
    assert "--clock-anchor-interval-seconds" in result.stdout
    assert "1.0" in result.stdout


def test_fixed_service_k6_run_records_actual_offered_events(tmp_path):
    k6 = shutil.which("k6")
    if k6 is None:
        pytest.skip("k6 is required for this integration test")

    from runs.queue_service_time_profile_events import write_generator_events

    received_job_ids = []

    class JobHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received_job_ids.append(payload["job_id"])
            self.send_response(202)
            self.end_headers()

        def log_message(self, format_string, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), JobHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    output_dir = tmp_path / "fixed-service-smoke"
    output_dir.mkdir()
    metrics_path = output_dir / "metrics.json"
    events_path = output_dir / "generator-events.jsonl"
    phases = [
        {
            "name": "smoke",
            "start_seconds": 0,
            "duration_seconds": 2,
            "rate_per_second": 1,
            "expected_requests": 2,
        }
    ]
    environment = os.environ.copy()
    environment.update(
        {
            "TARGET_URL": f"http://127.0.0.1:{server.server_port}/jobs",
            "RUN_ID": "fixed-service-smoke",
            "OUTPUT_DIR": str(output_dir),
            "PHASES_JSON": json.dumps(phases),
        }
    )
    try:
        result = subprocess.run(
            [k6, "run", "--quiet", "--out", f"json={metrics_path}", str(
                Path(__file__).parents[1] / "runs" / "queue_service_time_profile.js"
            )],
            check=False,
            capture_output=True,
            text=True,
            env=environment,
            timeout=30,
        )

        assert result.returncode == 0, result.stderr
        write_generator_events(metrics_path, events_path, "fixed-service-smoke")
        with events_path.open(encoding="utf-8") as stream:
            events = [json.loads(line) for line in stream if line.strip()]

        assert received_job_ids
        assert [event["job_id"] for event in events] == received_job_ids
        assert all(event["event_type"] == "offered" for event in events)
        assert all(event["run_id"] == "fixed-service-smoke" for event in events)
        assert all(event["event_schema_version"] == 1 for event in events)
        assert all(event["monotonic_ns"] >= 0 for event in events)
        assert all(event["producer_sequence"] >= 1 for event in events)
        assert len({event["event_id"] for event in events}) == len(events)
        assert len({event["job_id"] for event in events}) == len(events)
        assert len({event["clock_domain_id"] for event in events}) == 1
        assert events[0]["clock_domain_id"].startswith("k6:")
        assert all(event["timestamp_utc"].endswith("Z") for event in events)
        generator_metadata = json.loads(
            (output_dir / "generator-events-metadata.json").read_text(encoding="utf-8")
        )
        assert generator_metadata["clock_source"] == "k6 execution.instance.currentTestRunDuration"
        assert generator_metadata["cross_process_alignment"] == "unsupported"
        assert generator_metadata["written_events"] == len(received_job_ids)
        assert generator_metadata["dropped_events"] == 0
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)


def test_k6_schedule_origin_survives_delayed_first_request(tmp_path):
    k6 = shutil.which("k6")
    if k6 is None:
        pytest.skip("k6 is required for this integration test")

    received_at_ns = []

    class JobHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            received_at_ns.append(time.time_ns())
            self.send_response(202)
            self.end_headers()

        def log_message(self, format_string, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), JobHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    output_dir = tmp_path / "delayed-origin"
    output_dir.mkdir()
    metrics_path = output_dir / "metrics.json"
    events_path = output_dir / "generator-events.jsonl"
    phases = [
        {
            "name": "baseline",
            "start_seconds": 0,
            "duration_seconds": 4,
            "rate_per_second": 1,
            "expected_requests": 4,
        }
    ]
    source_path = Path(__file__).parents[1] / "runs" / "queue_service_time_profile.js"
    source = source_path.read_text(encoding="utf-8")
    source = source.replace(
        'import exec from "k6/execution";',
        'import exec from "k6/execution";\nimport { sleep } from "k6";',
    )
    source = source.replace(
        "export default function () {",
        "export default function () {\n  sleep(1.25);",
    )
    expected_schedule_hash = hashlib.sha256(
        json.dumps(phases, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    delayed_script = tmp_path / "delayed-load.js"
    delayed_script.write_text(source, encoding="utf-8")
    environment = os.environ.copy()
    environment.update(
        {
            "TARGET_URL": f"http://127.0.0.1:{server.server_port}/jobs",
            "RUN_ID": "delayed-origin",
            "PROFILE": "original",
            "SCHEDULE_HASH": expected_schedule_hash,
            "OUTPUT_DIR": str(output_dir),
            "PHASES_JSON": json.dumps(phases),
        }
    )
    try:
        result = subprocess.run(
            [k6, "run", "--quiet", "--out", f"json={metrics_path}", str(delayed_script)],
            check=False,
            capture_output=True,
            text=True,
            env=environment,
            timeout=20,
        )

        assert result.returncode == 0, result.stderr
        from runs.queue_service_time_profile_events import write_generator_events

        write_generator_events(metrics_path, events_path, "delayed-origin")
        origin = json.loads((output_dir / "workload-origin.json").read_text(encoding="utf-8"))
        origin_ns = int(origin["origin_unix_ms"]) * 1_000_000

        assert received_at_ns
        assert origin["run_id"] == "delayed-origin"
        assert origin["profile"] == "original"
        assert origin["schedule_hash"] == expected_schedule_hash
        assert origin["generator_clock_domain_id"].endswith(":unix")
        assert origin["origin_uncertainty_ns"] > 0
        assert origin["origin_uncertainty_ns"] < 1_000_000_000
        assert min(received_at_ns) - origin_ns > 1_000_000_000
        assert origin["phase_boundaries"][0]["phase"] == "baseline"
        assert origin["phase_boundaries"][0]["offset_from_origin_ns"] == 0
        assert origin["observation_method"] == "k6 exec.scenario.startTime"
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)
