import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from experiments.queueing_demo.app import QueueingApp
from runs.queue_runtime_calibration import (
    assess_calibration_coverage, assess_runtime_exchanges, map_generator_interval,
)
from runs.queue_service_time_profile_events import write_generator_events
from runs.queue_workload_grid import assess_workload_run


def test_k6_and_app_record_valid_clock_exchanges(tmp_path):
    k6 = shutil.which("k6")
    if k6 is None:
        pytest.skip("k6 is required for this integration test")
    app = QueueingApp(host="127.0.0.1", port=0, worker_count=1,
                      processor=lambda job: None, output_dir=tmp_path / "app", run_id="clock-test")
    app.start()
    generator = tmp_path / "k6"
    generator.mkdir()
    phases = [{"name": "baseline", "start_seconds": 0, "duration_seconds": 2,
               "rate_per_second": 1, "expected_requests": 2}]
    schedule_hash = hashlib.sha256(json.dumps(phases, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    environment = os.environ.copy()
    environment.update({"TARGET_URL": f"{app.base_url}/jobs", "RUN_ID": "clock-test",
                        "OUTPUT_DIR": str(generator), "PHASES_JSON": json.dumps(phases),
                        "PROFILE": "test", "SCHEDULE_HASH": schedule_hash})
    script = Path(__file__).parents[1] / "runs" / "queue_service_time_profile.js"
    try:
        result = subprocess.run([k6, "run", "--quiet", "--out", f"json={generator / 'metrics.json'}",
                                 str(script)], env=environment, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr
    finally:
        app.stop()
    write_generator_events(generator / "metrics.json", generator / "generator-events.jsonl", "clock-test")
    records = [json.loads(line) for line in (generator / "runtime-clock-exchanges.jsonl").read_text(
        encoding="utf-8").splitlines()]
    metadata = json.loads((tmp_path / "app" / "run_metadata.json").read_text(encoding="utf-8"))
    origin = json.loads((generator / "workload-origin.json").read_text(encoding="utf-8"))
    assert origin["status"] == "valid", origin["validation_findings"]
    assessment = assess_runtime_exchanges(records, run_id="clock-test",
                                          app_clock_domain_id=metadata["clock_domain_id"])
    assert len(records) >= 2
    assert assessment["status"] == "VALID_EXCHANGES", assessment["findings"]
    methods = {record["calibration_method"] for record in records}
    assert "dedicated_boundary_probe_round_trip" in methods
    probes = [record for record in records if record["calibration_method"] == "dedicated_boundary_probe_round_trip"]
    assert {record["phase"] for record in probes} == {"calibration_pre", "calibration_post"}
    assert min(record["generator_send_monotonic_ns"] for record in probes) < origin["origin_observation_monotonic_bounds_ns"][0]
    report = assess_workload_run(tmp_path)
    coverage = assess_calibration_coverage(assessment, report["origin_generator_interval_ns"], 2_000_000_000)
    assert coverage["status"] == "covered", coverage["findings"]
    origin_bounds = report["origin_generator_interval_ns"]
    assert map_generator_interval(*origin_bounds, assessment)["status"] == "mapped"
    assert map_generator_interval(origin_bounds[0] + 2_000_000_000,
                                  origin_bounds[1] + 2_000_000_000, assessment)["status"] == "mapped"
    summary = json.loads((generator / "k6-summary.json").read_text(encoding="utf-8"))
    assert summary["requests_completed"] == summary["request_attempts_completed"]
    assert summary["outcomes"]["accepted"] == metadata["accepted_total"]
    assert report["clock_mapping_status"] == "BLOCKED"
    assert report["queue_reconstruction_eligible"] is False
    assert any(finding["code"] == "missing_post_horizon_coverage"
               for finding in report["findings"])
