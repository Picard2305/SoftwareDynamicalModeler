"""Assess lifecycle states on the workload grid using bounded clock mappings."""

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

from experiments.queueing_demo.events import (
    CLOCK_ANCHOR_LATENESS_GRACE_SECONDS, reconstruct_queue_occupancy,
    summarize_clock_anchors, validate_event_stream,
)
from runs.queue_runtime_calibration import (
    assess_calibration_coverage, assess_runtime_exchanges, map_generator_interval,
)
from runs.queue_shared_counter_grid import assess_shared_counter_grid, valid_shared_run_provenance

SECOND_NS = 1_000_000_000
MILLISECOND_NS = 1_000_000
LIFECYCLE_TYPES = {"enqueued", "service_started", "service_completed", "processing_failed"}


def _ordered_pair(value):
    return (isinstance(value, list) and len(value) == 2
            and all(type(item) is int and item >= 0 for item in value)
            and value[0] <= value[1])


def _origin_generator_interval(origin, run_id):
    if (origin.get("status") != "valid" or origin.get("run_id") != run_id
            or origin.get("generator_monotonic_clock_domain_id") != f"k6:{run_id}:test-run"
            or origin.get("generator_clock_domain_id") != f"k6:{run_id}:unix"
            or origin.get("observation_method") != "k6 exec.scenario.startTime"):
        return None
    unix = origin.get("origin_interval_unix_ns")
    wall = origin.get("origin_observation_wall_bounds_ms")
    mono = origin.get("origin_observation_monotonic_bounds_ns")
    if not all(_ordered_pair(pair) for pair in (unix, wall, mono)):
        return None
    # Date.now() is quantized to milliseconds. Retain its full reading interval.
    lower = max(0, mono[0] + unix[0] - (wall[1] + 1) * MILLISECOND_NS)
    upper = mono[1] + unix[1] - wall[0] * MILLISECOND_NS
    return [lower, upper] if 0 <= lower <= upper else None


def assess_workload_grid(origin, exchanges, events, anchors, *, run_id,
                         app_clock_domain_id, event_stream_complete,
                         max_anchor_interval_ns=1_100_000_000):
    calibration = assess_runtime_exchanges(exchanges, run_id=run_id,
                                           app_clock_domain_id=app_clock_domain_id)
    findings = []
    report = {
        "event_stream_completeness": "complete" if event_stream_complete else "incomplete",
        "clock_mapping_status": "BLOCKED", "queue_reconstruction_eligible": False,
        "primary_prediction_eligible": False, "initial_state": None, "scored_samples": [],
        "calibration": calibration, "findings": findings,
        "offer_acceptance_shared_grid_comparison_performed": False,
        "prediction_analysis_performed": False,
        "unobserved_clock_excursions_ruled_out": False,
    }
    generator_origin = _origin_generator_interval(origin, run_id)
    if generator_origin is None:
        findings.append({"code": "missing_or_invalid_workload_origin"})
        return report
    report["origin_generator_interval_ns"] = generator_origin
    coverage = assess_calibration_coverage(calibration, generator_origin, 90 * SECOND_NS)
    report["calibration_coverage"] = coverage
    if coverage["status"] != "covered":
        findings.extend(coverage["findings"])
        return report
    mapped_samples = []
    for index in range(91):
        offset = index * SECOND_NS
        mapped = map_generator_interval(generator_origin[0] + offset,
                                        generator_origin[1] + offset, calibration)
        if mapped["status"] != "mapped":
            findings.append({"code": mapped["reason"], "grid_index": index})
            mapped_samples.append(None)
        else:
            mapped_samples.append(mapped["app_interval_ns"])
    if any(interval is None for interval in mapped_samples):
        return report
    if not anchors or any(a.get("clock_domain_id") != app_clock_domain_id
                          or a.get("run_id") != run_id for a in anchors):
        findings.append({"code": "invalid_app_anchor_domain"})
        return report
    try:
        anchor_assessment = summarize_clock_anchors(anchors, max_anchor_interval_ns)
    except (KeyError, TypeError, ValueError):
        findings.append({"code": "invalid_app_anchor_coverage"})
        return report
    report["app_anchor_assessment"] = {
        "anchor_count": anchor_assessment["anchor_count"],
        "findings": anchor_assessment["findings"],
        "offset_intervals": anchor_assessment["offset_intervals"],
        "unobserved_step_reversal_ruled_out": False,
    }
    if anchor_assessment["findings"]:
        findings.append({"code": "invalid_app_anchor_coverage"})
        return report
    first = min(a["monotonic_before_ns"] for a in anchors)
    last = max(a["monotonic_after_ns"] for a in anchors)
    if mapped_samples[0][0] < first or mapped_samples[-1][1] > last:
        findings.append({"code": "incomplete_app_observation_horizon"})
        return report
    lifecycle = [event for event in events if event.get("event_type") in LIFECYCLE_TYPES]
    if any(event.get("clock_domain_id") != app_clock_domain_id or event.get("run_id") != run_id
           for event in lifecycle):
        findings.append({"code": "invalid_app_event_domain"})
        return report
    intervals = []
    for event in lifecycle:
        point = event.get("monotonic_ns")
        bounds = [point, point] if point is not None else [event.get("monotonic_ns_lower"),
                                                           event.get("monotonic_ns_upper")]
        if not _ordered_pair(bounds):
            findings.append({"code": "invalid_lifecycle_interval", "event_id": event.get("event_id")})
            return report
        intervals.append(bounds)
    midpoints = [(lower + upper) // 2 for lower, upper in mapped_samples]
    states = reconstruct_queue_occupancy(events, midpoints)
    ambiguous = []
    samples = []
    for index, (lower, upper) in enumerate(mapped_samples):
        overlaps = any(lower <= event_upper and event_lower <= upper
                       for event_lower, event_upper in intervals)
        if overlaps:
            ambiguous.append(index)
        samples.append({"grid_index": index, "app_interval_ns": [lower, upper],
                        "ambiguous": overlaps,
                        **{key: None if overlaps else states[key][index]
                           for key in ("waiting_depth", "active_jobs", "unfinished_backlog")}})
    report["initial_state"] = samples[0]
    report["scored_samples"] = samples[1:]
    report["clock_mapping_status"] = "mapped"
    report["queue_reconstruction_eligible"] = bool(
        event_stream_complete and not ambiguous and not states["findings"])
    if ambiguous:
        findings.append({"code": "ambiguous_grid_samples", "indices": ambiguous})
    findings.extend(states["findings"])
    return report


def legacy_queue_comparison(jobs_path):
    """Reproduce the timestamp-inferred convention for comparison only."""
    with jobs_path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    jobs = [(datetime.fromisoformat(row["submitted_at"].replace("Z", "+00:00")).timestamp(),
             datetime.fromisoformat(row["accepted_at_utc"].replace("Z", "+00:00")).timestamp(),
             datetime.fromisoformat(row["completed_at_utc"].replace("Z", "+00:00")).timestamp())
            for row in rows if row["accepted_at_utc"] and row["completed_at_utc"]]
    if not jobs:
        return {"status": "unavailable", "eligibility_effect": "none"}
    origin = min(job[0] for job in jobs)
    previous_completion = float("-inf")
    waiting = []
    for _, accepted, completed in sorted(jobs, key=lambda job: job[1]):
        start = max(accepted, previous_completion)
        if start > accepted:
            waiting.append((accepted - origin, start - origin))
        previous_completion = completed
    return {
        "status": "comparison_only", "origin_unix_seconds": origin,
        "origin_convention": "earliest submitted_at",
        "queue_convention": "accepted time to inferred service start using previous completion",
        "waiting_depth_by_second": [sum(start <= t < end for start, end in waiting)
                                    for t in range(91)],
        "eligibility_effect": "none",
    }


def assess_workload_run(run_dir):
    """Read persisted artifacts without modifying the source run."""
    run_dir = Path(run_dir)
    app_dir, generator_dir = run_dir / "app", run_dir / "k6"

    def read_json(path):
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def read_lines(path):
        if not path.exists():
            return []
        with path.open(encoding="utf-8") as stream:
            return [json.loads(line) for line in stream if line.strip()]

    metadata = read_json(app_dir / "run_metadata.json")
    recording = read_json(app_dir / "events_metadata.json")
    events = read_lines(app_dir / "lifecycle-events.jsonl")
    anchors = [event for event in events if event.get("event_type") == "clock_anchor"]
    complete = (bool(recording) and recording.get("event_data_eligible") is True
                and recording.get("dropped_events") == 0 and not validate_event_stream(events))
    origin = read_json(generator_dir / "workload-origin.json")
    exchanges = read_lines(generator_dir / "runtime-clock-exchanges.jsonl")
    generator_metadata = read_json(generator_dir / "generator-events-metadata.json")
    summary = read_json(generator_dir / "k6-summary.json")
    generator_valid = (
        generator_metadata.get("run_id") == metadata.get("run_id")
        and bool(generator_metadata)
        and not generator_metadata.get("data_quality_findings")
        and summary.get("runtime_clock_exchanges") == len(exchanges)
    )
    if "shared_counter" in metadata or "shared_counter" in origin:
        config = read_json(run_dir / "experiment_config.json")
        provenance_valid = valid_shared_run_provenance(config, metadata.get("shared_counter"))
        native_origin = (origin.get("shared_counter", {})
                         if generator_valid and provenance_valid and origin.get("status") == "valid" else {})
        report = assess_shared_counter_grid(native_origin, events, metadata.get("shared_counter"),
                                            run_id=metadata.get("run_id"), event_stream_complete=complete)
        if not provenance_valid:
            report["findings"].append({"code": "invalid_shared_build_provenance"})
    else:
        report = assess_workload_grid(
            origin if generator_valid else {}, exchanges, events, anchors,
            run_id=metadata.get("run_id"), app_clock_domain_id=metadata.get("clock_domain_id"),
            event_stream_complete=complete,
            max_anchor_interval_ns=round((metadata.get("clock_anchor_interval_seconds", 1.0)
                                          + CLOCK_ANCHOR_LATENESS_GRACE_SECONDS) * SECOND_NS),
        )
    if not generator_valid:
        report["findings"].append({"code": "generator_artifact_provenance_invalid"})
    jobs_path = app_dir / "jobs.csv"
    report["legacy_comparison"] = (legacy_queue_comparison(jobs_path) if jobs_path.exists()
                                   else {"status": "unavailable", "eligibility_effect": "none"})
    report["run_id"] = metadata.get("run_id")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Assess workload-grid eligibility from a saved run.")
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(assess_workload_run(args.run_dir), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
