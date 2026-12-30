import json
import threading
import time
import urllib.request

from experiments.queueing_demo.app import QueueingApp
from runs.validate_queue_clock_mapping import assess_run


def test_fresh_app_run_reports_clock_mapping_and_separate_utc_grid_eligibility(tmp_path):
    run_dir = tmp_path / "clock-map-smoke"
    app = QueueingApp(
        host="127.0.0.1",
        port=0,
        worker_count=1,
        processor=lambda job: time.sleep(0.005),
        output_dir=run_dir,
        run_id="clock-map-smoke",
        clock_anchor_interval_seconds=0.03,
    )
    app.start()
    try:
        request = urllib.request.Request(
            f"{app.base_url}/jobs",
            data=json.dumps(
                {
                    "run_id": "clock-map-smoke",
                    "job_id": "job-1",
                    "submitted_at": "2026-12-20T00:00:00Z",
                    "job_type": "cpu",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=2) as response:
            assert response.status == 202
        time.sleep(0.12)
    finally:
        assert app.stop()

    metadata = json.loads((run_dir / "run_metadata.json").read_text(encoding="utf-8"))
    report = assess_run(run_dir, grid_origin_utc=metadata["start_time_utc"])

    assert report["event_stream_completeness"] == "complete"
    assert report["clock_mapping_status"] in {"valid", "mapping_gap", "suspected_mapping_discontinuity"}
    assert isinstance(report["ambiguous_utc_grid_samples"], list)
    assert report["queue_reconstruction_eligible"] == (
        report["clock_mapping_status"] == "valid"
        and not report["ambiguous_utc_grid_samples"]
        and not report["mapping_findings"]
    )
    assert report["primary_prediction_eligible"] is False
    assert report["generator_to_app_alignment"] == "unsupported"
    assert report["prediction_analysis_performed"] is False
    assert report["anchor_count"] >= 3


def test_default_anchor_cadence_maps_multiple_utc_grid_samples(tmp_path):
    run_dir = tmp_path / "default-clock-map-smoke"
    app = QueueingApp(
        host="127.0.0.1",
        port=0,
        worker_count=1,
        processor=lambda job: time.sleep(0.005),
        output_dir=run_dir,
        run_id="default-clock-map-smoke",
    )
    app.start()
    try:
        request = urllib.request.Request(
            f"{app.base_url}/jobs",
            data=json.dumps(
                {
                    "run_id": "default-clock-map-smoke",
                    "job_id": "job-1",
                    "submitted_at": "2026-12-20T00:00:00Z",
                    "job_type": "cpu",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=2) as response:
            assert response.status == 202
        time.sleep(2.2)
    finally:
        assert app.stop()

    metadata = json.loads((run_dir / "run_metadata.json").read_text(encoding="utf-8"))
    report = assess_run(
        run_dir,
        grid_origin_utc=metadata["start_time_utc"],
        grid_duration_seconds=2,
    )

    assert report["anchor_target_interval_seconds"] == 1.0
    assert report["anchor_maximum_accepted_interval_seconds"] == 1.1
    assert report["anchor_count"] >= 4
    assert len(report["anchor_schedule"]) == report["anchor_count"]
    assert report["anchor_schedule"][0]["interval_ns"] is None
    assert all(
        anchor["scheduled_monotonic_ns"] is not None
        and anchor["actual_monotonic_ns"] is not None
        and anchor["lateness_ns"] is not None
        for anchor in report["anchor_schedule"]
    )
    assert len(report["grid_sample_times_utc"]) == 3
    assert report["event_stream_completeness"] == "complete"
    assert report["clock_mapping_status"] == "valid"
    assert report["ambiguous_utc_grid_samples"] == []
    assert report["queue_reconstruction_eligible"] is True
    assert report["primary_prediction_eligible"] is False
    assert report["prediction_analysis_performed"] is False
