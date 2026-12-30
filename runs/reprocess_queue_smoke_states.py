import argparse
import hashlib
import json
import math
from pathlib import Path

from experiments.queueing_demo.events import validate_event_stream


def _read_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def _read_events(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def _artifact_hashes(run_dir):
    return {
        str(path.relative_to(run_dir)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(run_dir.rglob("*"))
        if path.is_file()
    }


def _evaluation_horizon_seconds(experiment):
    ends = [phase.get("end_seconds") for phase in experiment.get("schedule", [])]
    if not ends or any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        for value in ends
    ):
        raise ValueError("experiment schedule must define finite phase end times")
    horizon = max(ends)
    if horizon <= 0:
        raise ValueError("experiment schedule horizon must be positive")
    return horizon


def _build_blocked_report(run_dir):
    run_dir = Path(run_dir).resolve()
    before_hashes = _artifact_hashes(run_dir)
    app_dir = run_dir / "app"
    metadata = _read_json(app_dir / "run_metadata.json")
    event_metadata = _read_json(app_dir / "events_metadata.json")
    experiment = _read_json(run_dir / "experiment_config.json")
    events = _read_events(app_dir / "lifecycle-events.jsonl")
    anchors = [event for event in events if event.get("event_type") == "clock_anchor"]
    if anchors:
        raise ValueError(
            f"{metadata['run_id']} has clock anchors; a grid origin must be approved before reprocessing"
        )

    event_findings = validate_event_stream(events)
    event_stream_complete = (
        event_metadata.get("event_data_eligible") is True
        and event_metadata.get("event_overflow") is False
        and event_metadata.get("dropped_events") == 0
        and not event_findings
    )
    comparison_path = run_dir / "queue-summary.json"
    comparison = _read_json(comparison_path) if comparison_path.exists() else None
    after_hashes = _artifact_hashes(run_dir)
    if after_hashes != before_hashes:
        raise RuntimeError(f"source artifacts changed during reprocessing: {metadata['run_id']}")

    return {
        "run_id": metadata["run_id"],
        "event_stream_completeness": "complete" if event_stream_complete else "incomplete",
        "event_stream_findings": event_findings,
        "clock_mapping_status": "BLOCKED",
        "clock_mapping_blockers": ["missing_clock_anchors", "grid_origin_not_approved"],
        "queue_reconstruction_eligible": False,
        "primary_prediction_eligible": False,
        "queue_state_status": "unavailable",
        "grid_origin_utc": None,
        "grid_eligibility_status": "not_assessed",
        "evaluation_horizon_seconds": _evaluation_horizon_seconds(experiment),
        "timestamp_inferred_comparison": {
            "role": "comparison_only",
            "source_artifact": str(comparison_path.relative_to(run_dir)) if comparison is not None else None,
            "values": comparison,
            "grid_alignment": "unverified",
        },
        "generator_to_app_alignment": "unsupported",
        "offer_acceptance_shared_grid_comparison_performed": False,
        "prediction_analysis_performed": False,
        "source_artifact_sha256": before_hashes,
        "source_artifacts_unchanged": True,
    }


def reprocess_smoke_runs(run_dirs, output_dir):
    run_dirs = [Path(run_dir).resolve() for run_dir in run_dirs]
    output_dir = Path(output_dir).resolve()
    if not run_dirs:
        raise ValueError("at least one smoke run directory is required")
    if len({run_dir.name for run_dir in run_dirs}) != len(run_dirs):
        raise ValueError("smoke run directory names must be unique")
    if any(output_dir == run_dir or output_dir.is_relative_to(run_dir) for run_dir in run_dirs):
        raise ValueError("derived output directory must be outside every source run")

    reports = [(run_dir.name, _build_blocked_report(run_dir)) for run_dir in run_dirs]
    output_dir.mkdir(parents=True, exist_ok=False)
    for run_id, report in reports:
        report_path = output_dir / f"{run_id}.json"
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return [output_dir / f"{run_id}.json" for run_id, _ in reports]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Reprocess anchorless queue smoke runs into blocked, comparison-only reports."
    )
    parser.add_argument("--run-dir", type=Path, action="append", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    report_paths = reprocess_smoke_runs(args.run_dir, args.output_dir)
    print(json.dumps({"reports": [str(path) for path in report_paths]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
