import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from experiments.queueing_demo.events import (
    CLOCK_ANCHOR_LATENESS_GRACE_SECONDS,
    assess_utc_grid_reconstruction,
    summarize_clock_anchors,
    validate_event_stream,
)


NANOSECONDS_PER_SECOND = 1_000_000_000


def _utc_ns(timestamp):
    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError("grid origin must be a timezone-aware UTC timestamp")
    elapsed = parsed.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (
        elapsed.days * 86_400_000_000_000
        + elapsed.seconds * NANOSECONDS_PER_SECOND
        + elapsed.microseconds * 1_000
    )


def _utc_iso(timestamp_ns):
    timestamp_seconds, fractional_ns = divmod(timestamp_ns, NANOSECONDS_PER_SECOND)
    timestamp = datetime.fromtimestamp(timestamp_seconds, timezone.utc)
    return f"{timestamp:%Y-%m-%dT%H:%M:%S}.{fractional_ns:09d}Z"


def _read_events(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def assess_run(
    app_dir,
    *,
    grid_origin_utc,
    grid_duration_seconds=None,
    primary_analysis_checks_pass=False,
):
    app_dir = Path(app_dir)
    metadata = json.loads((app_dir / "run_metadata.json").read_text(encoding="utf-8"))
    event_metadata = json.loads((app_dir / "events_metadata.json").read_text(encoding="utf-8"))
    events = _read_events(app_dir / "lifecycle-events.jsonl")
    event_findings = validate_event_stream(events)
    event_stream_complete = (
        event_metadata.get("event_data_eligible") is True
        and event_metadata.get("dropped_events") == 0
        and not event_findings
    )
    anchors = [event for event in events if event.get("event_type") == "clock_anchor"]
    anchor_target_interval_ns = round(
        metadata["clock_anchor_interval_seconds"] * NANOSECONDS_PER_SECOND
    )
    maximum_anchor_interval_ns = anchor_target_interval_ns + round(
        CLOCK_ANCHOR_LATENESS_GRACE_SECONDS * NANOSECONDS_PER_SECOND
    )
    anchor_summary = summarize_clock_anchors(anchors, maximum_anchor_interval_ns)
    if grid_duration_seconds is not None and (
        not isinstance(grid_duration_seconds, (int, float))
        or not math.isfinite(grid_duration_seconds)
        or grid_duration_seconds < 0
    ):
        raise ValueError("grid duration must be a finite nonnegative number")
    grid_origin_ns = _utc_ns(grid_origin_utc)
    run_end_ns = _utc_ns(metadata["end_time_utc"])
    if grid_duration_seconds is None:
        grid_duration_seconds = (run_end_ns - grid_origin_ns) / NANOSECONDS_PER_SECOND
    if grid_duration_seconds < 0:
        raise ValueError("grid origin must not be later than the run end")
    sample_count = math.floor(grid_duration_seconds) + 1
    sample_times_utc_ns = [
        grid_origin_ns + index * NANOSECONDS_PER_SECOND
        for index in range(sample_count)
    ]
    assessment = assess_utc_grid_reconstruction(
        events,
        anchors,
        sample_times_utc_ns,
        maximum_anchor_interval_ns,
        event_stream_complete=event_stream_complete,
        primary_analysis_checks_pass=primary_analysis_checks_pass,
    )
    cadence_ns = [
        right.get("anchor_actual_monotonic_ns", right["monotonic_before_ns"])
        - left.get("anchor_actual_monotonic_ns", left["monotonic_before_ns"])
        for left, right in zip(anchors, anchors[1:])
    ]
    anchor_schedule = [
        {
            "anchor_sequence": anchor["anchor_sequence"],
            "anchor_kind": anchor.get("anchor_kind"),
            "scheduled_monotonic_ns": anchor.get("anchor_scheduled_monotonic_ns"),
            "actual_monotonic_ns": anchor.get("anchor_actual_monotonic_ns"),
            "lateness_ns": anchor.get("anchor_lateness_ns"),
            "interval_ns": anchor.get("anchor_interval_ns"),
        }
        for anchor in anchors
    ]
    offset_uncertainties = [item["uncertainty_ns"] for item in anchor_summary["offset_intervals"]]
    ambiguous_samples = assessment["ambiguous_grid_samples"]
    return {
        "run_id": metadata["run_id"],
        "anchor_count": anchor_summary["anchor_count"],
        "anchor_target_interval_seconds": metadata["clock_anchor_interval_seconds"],
        "anchor_maximum_accepted_interval_seconds": (
            maximum_anchor_interval_ns / NANOSECONDS_PER_SECOND
        ),
        "anchor_schedule": anchor_schedule,
        "anchor_cadence_ns": cadence_ns,
        "mapping_gap_findings": [
            finding for finding in anchor_summary["findings"] if finding["code"] == "mapping_gap"
        ],
        "offset_intervals": anchor_summary["offset_intervals"],
        "offset_uncertainty_summary_ns": {
            "minimum": min(offset_uncertainties) if offset_uncertainties else None,
            "maximum": max(offset_uncertainties) if offset_uncertainties else None,
        },
        "suspected_discontinuity_findings": [
            finding
            for finding in anchor_summary["findings"]
            if finding["code"] == "suspected_mapping_discontinuity"
        ],
        "utc_regression_findings": [
            finding for finding in anchor_summary["findings"] if finding["code"] == "utc_regression"
        ],
        "grid_origin_utc": grid_origin_utc,
        "grid_sample_times_utc": [_utc_iso(sample_time) for sample_time in sample_times_utc_ns],
        "ambiguous_utc_grid_samples": [
            {"index": index, "timestamp_utc": _utc_iso(sample_times_utc_ns[index])}
            for index in ambiguous_samples
        ],
        "unmapped_utc_grid_sample_indices": assessment["unmapped_grid_samples"],
        "event_stream_completeness": assessment["event_stream_completeness"],
        "clock_mapping_status": assessment["clock_mapping_status"],
        "queue_reconstruction_eligible": assessment["queue_reconstruction_eligible"],
        "primary_prediction_eligible": assessment["primary_prediction_eligible"],
        "unmapped_event_ids": assessment["unmapped_event_ids"],
        "mapping_findings": assessment["findings"],
        "waiting_depth": assessment["waiting_depth"],
        "active_jobs": assessment["active_jobs"],
        "unfinished_backlog": assessment["unfinished_backlog"],
        "event_stream_findings": event_findings,
        "event_overflow": event_metadata.get("event_overflow"),
        "dropped_events": event_metadata.get("dropped_events"),
        "processing_failures": metadata.get("worker_errors"),
        "final_backlog": metadata.get("unfinished_backlog"),
        "unobserved_step_reversal_ruled_out": anchor_summary[
            "unobserved_step_reversal_ruled_out"
        ],
        "generator_to_app_alignment": "unsupported",
        "offer_acceptance_shared_grid_comparison_performed": False,
        "prediction_analysis_performed": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Assess app monotonic-to-UTC mapping and UTC-grid queue-state eligibility."
    )
    parser.add_argument("app_dir", type=Path)
    parser.add_argument("--grid-origin-utc", required=True)
    parser.add_argument("--grid-duration-seconds", type=float)
    args = parser.parse_args(argv)
    report = assess_run(
        args.app_dir,
        grid_origin_utc=args.grid_origin_utc,
        grid_duration_seconds=args.grid_duration_seconds,
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
