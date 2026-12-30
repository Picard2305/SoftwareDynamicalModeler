import os

import pytest

from experiments.queueing_demo.shared_counter import WindowsCounter, compare_counter_bounds
from runs.queue_shared_counter_grid import assess_shared_counter_grid, map_counter_grid, valid_shared_run_provenance


def test_counter_bounds_keep_cross_thread_tick_uncertainty():
    assert compare_counter_bounds([10, 10], [14, 14]) == "before"
    assert compare_counter_bounds([10, 10], [11, 11]) == "overlap"
    assert compare_counter_bounds([14, 14], [10, 10]) == "after"
    with pytest.raises(ValueError):
        compare_counter_bounds([12, 10], [20, 20])


def test_grid_uses_native_origin_and_integer_frequency():
    origin = {"status": "valid", "run_id": "r", "domain_id": "host-session",
              "frequency_hz": 10_000_003, "start_ticks": [100, 101],
              "method": "k6_scenario_start_qpc_bracket"}
    grid = map_counter_grid(origin, run_id="r", domain_id="host-session", frequency_hz=10_000_003)
    assert grid["status"] == "mapped"
    assert len(grid["samples"]) == 91
    assert grid["samples"][90] == [900_000_370, 900_000_371]
    assert map_counter_grid(origin, run_id="r", domain_id="other", frequency_hz=10_000_003)["status"] == "BLOCKED"
    assert map_counter_grid({**origin, "method": "first_request"}, run_id="r", domain_id="host-session",
                            frequency_hz=10_000_003)["status"] == "BLOCKED"


def test_shared_grid_withholds_overlaps_and_rejects_wrong_domains():
    origin = {"status": "valid", "run_id": "r", "domain_id": "d", "frequency_hz": 1000,
              "start_ticks": [100, 100], "method": "k6_scenario_start_qpc_bracket"}
    metadata = {"domain_id": "d", "frequency_hz": 1000, "start_ticks": 0, "end_ticks": 91001}
    event = {"run_id": "r", "event_id": "e", "event_type": "enqueued", "job_id": "j",
             "event_schema_version": 1, "timestamp_utc": "2026-01-01T00:00:00Z",
             "monotonic_ns": 1, "clock_domain_id": "app", "producer_id": "p",
             "producer_sequence": 1, "enqueue_sequence": 1, "causal_parent_event_id": None,
             "worker_id": None, "shared_counter_domain_id": "d", "shared_counter_frequency_hz": 1000,
             "shared_counter_lower_ticks": 1100, "shared_counter_upper_ticks": 1100}
    report = assess_shared_counter_grid(origin, [event], metadata, run_id="r", event_stream_complete=True)
    assert report["scored_samples"][0]["ambiguous"] is True
    assert report["scored_samples"][0]["waiting_depth"] is None
    assert report["queue_reconstruction_eligible"] is False
    event["shared_counter_domain_id"] = "other"
    assert assess_shared_counter_grid(origin, [event], metadata, run_id="r",
                                      event_stream_complete=True)["clock_mapping_status"] == "BLOCKED"


def test_pinned_k6_binary_requires_matching_manifest(tmp_path):
    import hashlib
    import json
    from tools.build_shared_counter_k6 import K6_COMMIT, validate_binary

    binary = tmp_path / "k6.exe"
    binary.write_bytes(b"fixture")
    manifest = binary.with_suffix(".exe.manifest.json")
    manifest.write_text(json.dumps({"schema_version": 1, "k6_commit": K6_COMMIT,
                                    "binary_sha256": hashlib.sha256(b"fixture").hexdigest()}))
    assert validate_binary(binary)["k6_commit"] == K6_COMMIT
    binary.write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        validate_binary(binary)


def test_shared_run_requires_matching_build_and_host_domain():
    from tools.build_shared_counter_k6 import K6_COMMIT

    counter = {"domain_id": "d", "frequency_hz": 1000}
    config = {"shared_counter": {**counter, "build": {"schema_version": 1, "k6_commit": K6_COMMIT,
                                                     "binary_sha256": "a" * 64}}}
    assert valid_shared_run_provenance(config, counter)
    assert not valid_shared_run_provenance(config, {**counter, "domain_id": "other"})
    assert not valid_shared_run_provenance({}, counter)


@pytest.mark.skipif(os.name != "nt", reason="Windows QPC only")
def test_native_counter_is_monotonic_and_has_frequency():
    counter = WindowsCounter("test-session")
    assert counter.frequency_hz > 0
    assert counter.read() <= counter.read()


def test_opt_in_app_records_dispatch_bounds_without_idle_wait(tmp_path):
    import json
    import time
    import urllib.request

    from experiments.queueing_demo.app import QueueingApp

    class Counter:
        domain_id = "session"
        frequency_hz = 1_000_000_000

        def read(self):
            return time.monotonic_ns()

    app = QueueingApp(port=0, worker_count=1, processor=lambda job: None,
                      output_dir=tmp_path / "app", run_id="r", shared_counter=Counter())
    app.start()
    try:
        time.sleep(0.05)
        payload = json.dumps({"run_id": "r", "job_id": "j", "job_type": "cpu",
                              "submitted_at": "2026-01-01T00:00:00Z"}).encode()
        request = urllib.request.Request(app.base_url + "/jobs", data=payload,
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request) as response:
            assert response.status == 202
    finally:
        app.stop()
    events = [json.loads(line) for line in (tmp_path / "app" / "lifecycle-events.jsonl").read_text(
        encoding="utf-8").splitlines()]
    for event in events:
        if event["event_type"] in {"enqueued", "service_started", "service_completed"}:
            assert event["shared_counter_domain_id"] == "session"
            assert event["shared_counter_frequency_hz"] == 1_000_000_000
            assert event["shared_counter_upper_ticks"] >= event["shared_counter_lower_ticks"]
    dispatch = next(e for e in events if e["event_type"] == "service_started")
    assert dispatch["shared_counter_upper_ticks"] - dispatch["shared_counter_lower_ticks"] < 40_000_000


@pytest.mark.skipif(os.name != "nt" or not os.environ.get("SDMODELER_TEST_SHARED_K6"),
                    reason="requires the pinned shared-counter k6 build")
def test_pinned_k6_native_origin_and_app_ticks(tmp_path):
    import hashlib
    import json
    import subprocess
    from pathlib import Path

    from experiments.queueing_demo.app import QueueingApp
    from runs.queue_service_time_profile_events import write_generator_events
    from tools.build_shared_counter_k6 import validate_binary

    binary = Path(os.environ["SDMODELER_TEST_SHARED_K6"]).resolve()
    build = validate_binary(binary)
    counter = WindowsCounter("test-native-session")
    app = QueueingApp(port=0, worker_count=1, processor=lambda job: None, output_dir=tmp_path / "app",
                      run_id="r", shared_counter=counter)
    generator = tmp_path / "k6"
    generator.mkdir()
    phases = [{"name": "baseline", "start_seconds": 0, "duration_seconds": 2,
               "rate_per_second": 2, "expected_requests": 4}]
    schedule_hash = hashlib.sha256(json.dumps(phases, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    env = {**os.environ, "TARGET_URL": app.base_url or "", "RUN_ID": "r", "OUTPUT_DIR": str(generator),
           "PHASES_JSON": json.dumps(phases), "PROFILE": "test", "SCHEDULE_HASH": schedule_hash,
           "SDMODELER_SHARED_COUNTER": "1", "SDMODELER_COUNTER_DOMAIN": counter.domain_id}
    app.start()
    env["TARGET_URL"] = app.base_url + "/jobs"
    try:
        result = subprocess.run([str(binary), "run", "--quiet", "--out", f"json={generator / 'metrics.json'}",
                                 str(Path(__file__).parents[1] / "runs" / "queue_service_time_profile.js")],
                                env=env, capture_output=True, text=True, timeout=45)
        assert result.returncode == 0, result.stderr
    finally:
        app.stop()
    write_generator_events(generator / "metrics.json", generator / "generator-events.jsonl", "r")
    origin = json.loads((generator / "workload-origin.json").read_text(encoding="utf-8"))
    assert origin["status"] == "valid", origin["validation_findings"]
    native = origin["shared_counter"]
    assert native["frequency_hz"] == counter.frequency_hz
    assert native["domain_id"] == counter.domain_id
    assert native["start_ticks"][0] <= native["start_ticks"][1]
    events = [json.loads(line) for line in (tmp_path / "app" / "lifecycle-events.jsonl").read_text(
        encoding="utf-8").splitlines()]
    assert any(e.get("shared_counter_domain_id") == counter.domain_id for e in events if e["event_type"] == "enqueued")
    assert not (generator / "runtime-clock-exchanges.jsonl").read_text(encoding="utf-8").strip()
    (tmp_path / "experiment_config.json").write_text(json.dumps({"shared_counter": {
        "domain_id": counter.domain_id, "frequency_hz": counter.frequency_hz, "build": build,
    }}), encoding="utf-8")
    from runs.queue_workload_grid import assess_workload_run
    report = assess_workload_run(tmp_path)
    assert report["clock_mode"] == "shared_qpc"
    assert any(f["code"] == "incomplete_shared_counter_horizon" for f in report["findings"])
