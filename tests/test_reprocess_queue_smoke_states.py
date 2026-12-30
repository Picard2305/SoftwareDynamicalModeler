import hashlib
import json
from pathlib import Path

from runs.reprocess_queue_smoke_states import main


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _source_hashes(root):
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _make_anchorless_smoke(run_dir):
    run_id = run_dir.name
    app_dir = run_dir / "app"
    events = [
        {
            "run_id": run_id,
            "job_id": "job-1",
            "event_id": "enqueue-1",
            "event_type": "enqueued",
            "event_schema_version": 1,
            "timestamp_utc": "2026-12-20T05:00:00.000000Z",
            "monotonic_ns": 100,
            "clock_domain_id": "app-clock",
            "producer_id": "producer-1",
            "producer_sequence": 1,
            "enqueue_sequence": 1,
            "causal_parent_event_id": None,
            "worker_id": None,
        },
        {
            "run_id": run_id,
            "job_id": "job-1",
            "event_id": "start-1",
            "event_type": "service_started",
            "event_schema_version": 1,
            "timestamp_utc": "2026-12-20T05:00:00.010000Z",
            "monotonic_ns": 110,
            "clock_domain_id": "app-clock",
            "producer_id": "producer-1",
            "producer_sequence": 2,
            "enqueue_sequence": 1,
            "causal_parent_event_id": "enqueue-1",
            "worker_id": "worker-1",
        },
        {
            "run_id": run_id,
            "job_id": "job-1",
            "event_id": "complete-1",
            "event_type": "service_completed",
            "event_schema_version": 1,
            "timestamp_utc": "2026-12-20T05:00:00.020000Z",
            "monotonic_ns": 120,
            "clock_domain_id": "app-clock",
            "producer_id": "producer-1",
            "producer_sequence": 3,
            "enqueue_sequence": 1,
            "causal_parent_event_id": "start-1",
            "worker_id": "worker-1",
        },
    ]
    app_dir.mkdir(parents=True)
    (app_dir / "lifecycle-events.jsonl").write_text(
        "".join(json.dumps(event) + "\n" for event in events),
        encoding="utf-8",
    )
    _write_json(
        app_dir / "events_metadata.json",
        {"event_data_eligible": True, "dropped_events": 0, "event_overflow": False},
    )
    _write_json(app_dir / "run_metadata.json", {"run_id": run_id, "worker_errors": 0})
    _write_json(
        run_dir / "experiment_config.json",
        {"schedule": [{"start_seconds": 0, "end_seconds": 90}]},
    )
    comparison = {"max_sampled_backlog": 1, "jobs_with_inferred_wait": 1}
    _write_json(run_dir / "queue-summary.json", comparison)
    return comparison


def test_reprocessing_anchorless_smoke_fails_closed_and_preserves_raw_artifacts(tmp_path):
    source_run = tmp_path / "source" / "smoke-example"
    comparison = _make_anchorless_smoke(source_run)
    before_hashes = _source_hashes(source_run)
    output_dir = tmp_path / "derived"

    result = main(["--run-dir", str(source_run), "--output-dir", str(output_dir)])

    report_path = output_dir / "smoke-example.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert result == 0
    assert report["event_stream_completeness"] == "complete"
    assert report["clock_mapping_status"] == "BLOCKED"
    assert report["clock_mapping_blockers"] == ["missing_clock_anchors", "grid_origin_not_approved"]
    assert report["queue_reconstruction_eligible"] is False
    assert report["primary_prediction_eligible"] is False
    assert report["queue_state_status"] == "unavailable"
    assert "waiting_depth" not in report
    assert "active_jobs" not in report
    assert "unfinished_backlog" not in report
    assert report["grid_origin_utc"] is None
    assert report["timestamp_inferred_comparison"]["role"] == "comparison_only"
    assert report["timestamp_inferred_comparison"]["values"] == comparison
    assert report["timestamp_inferred_comparison"]["grid_alignment"] == "unverified"
    assert report["prediction_analysis_performed"] is False
    assert report["source_artifacts_unchanged"] is True
    assert report["source_artifact_sha256"] == before_hashes
    assert _source_hashes(source_run) == before_hashes
