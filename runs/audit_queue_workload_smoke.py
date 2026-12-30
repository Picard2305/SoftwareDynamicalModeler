"""Audit a saved workload smoke without modifying its raw artifacts."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import median

from experiments.queueing_demo.shared_counter import compare_counter_bounds
from runs.queue_workload_grid import assess_workload_run


def artifact_hashes(root):
    return {str(path.relative_to(root)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def audit_workload_run(run_dir):
    run_dir = Path(run_dir)
    before = artifact_hashes(run_dir)
    report = assess_workload_run(run_dir)
    samples = report["scored_samples"]
    initial = report["initial_state"]
    states = ([initial] if initial is not None else []) + samples
    known = [sample for sample in states if not sample["ambiguous"]]
    ambiguous = [sample["grid_index"] for sample in states if sample["ambiguous"]]
    conserved = bool(known) and all(
        all(type(sample[key]) is int and sample[key] >= 0
            for key in ("waiting_depth", "active_jobs", "unfinished_backlog"))
        and sample["waiting_depth"] + sample["active_jobs"] == sample["unfinished_backlog"]
        for sample in known)
    native = report.get("clock_mode") == "shared_qpc"
    widths = ([((s["shared_counter_interval_ticks"][1] - s["shared_counter_interval_ticks"][0])
                * 1_000_000_000 + report["counter_frequency_hz"] - 1) // report["counter_frequency_hz"]
               for s in states] if native else
              [s["app_interval_ns"][1] - s["app_interval_ns"][0] for s in states if "app_interval_ns" in s])
    events_path = run_dir / "app" / "lifecycle-events.jsonl"
    events = []
    if events_path.exists():
        with events_path.open(encoding="utf-8") as stream:
            events = [json.loads(line) for line in stream if line.strip()]
    transitions = [event for event in events if event.get("event_type") in
                   {"enqueued", "service_started", "service_completed", "processing_failed"}]
    overlap_types = Counter()
    for sample in states:
        if not sample["ambiguous"]:
            continue
        if native:
            for event in transitions:
                if compare_counter_bounds(sample["shared_counter_interval_ticks"],
                                          [event["shared_counter_lower_ticks"], event["shared_counter_upper_ticks"]]) == "overlap":
                    overlap_types[event["event_type"]] += 1
            continue
        lower, upper = sample["app_interval_ns"]
        for event in transitions:
            point = event.get("monotonic_ns")
            lo = point if point is not None else event.get("monotonic_ns_lower")
            hi = point if point is not None else event.get("monotonic_ns_upper")
            if lo is not None and hi is not None and lower <= hi and lo <= upper:
                overlap_types[event["event_type"]] += 1
    after = artifact_hashes(run_dir)
    checks = {
        "grid_indices_complete": initial is not None and initial["grid_index"] == 0
                                 and [s["grid_index"] for s in samples] == list(range(1, 91)),
        "state_conservation": conserved,
        "ambiguous_states_withheld": all(all(s[key] is None for key in
            ("waiting_depth", "active_jobs", "unfinished_backlog")) for s in states if s["ambiguous"]),
        "eligibility_respects_ambiguity": not ambiguous or not report["queue_reconstruction_eligible"],
        "no_prediction_analysis": report["prediction_analysis_performed"] is False,
        "no_offer_accept_comparison": report["offer_acceptance_shared_grid_comparison_performed"] is False,
    }
    return {
        "run_id": report.get("run_id"), "checks": checks,
        "raw_artifacts_unchanged": before == after, "raw_sha256": after,
        "scored_sample_count": len(samples), "ambiguous_grid_indices": ambiguous,
        "unambiguous_scored_samples": sum(not s["ambiguous"] for s in samples),
        "sample_interval_width_ns": {"min": min(widths), "median": median(widths), "max": max(widths)}
                                    if widths else None,
        "overlapping_transition_counts": dict(overlap_types),
        "lifecycle_event_counts": dict(Counter(e["event_type"] for e in transitions)),
        "workload_grid_report": report,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Audit a saved workload smoke into a new directory.")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    source, output = args.run_dir.resolve(), args.output_dir.resolve()
    if output == source or source in output.parents:
        parser.error("output directory must be outside the raw run")
    audit = audit_workload_run(source)
    report = audit.pop("workload_grid_report")
    output.mkdir(parents=True, exist_ok=False)
    for name, content in (("workload-grid-report.json", report), ("audit.json", audit)):
        with (output / name).open("x", encoding="utf-8") as stream:
            json.dump(content, stream, indent=2, sort_keys=True)
            stream.write("\n")
    print(json.dumps({"checks": audit["checks"], "raw_artifacts_unchanged": audit["raw_artifacts_unchanged"],
                      "scored_sample_count": audit["scored_sample_count"],
                      "ambiguous_scored_samples": sum(k > 0 for k in audit["ambiguous_grid_indices"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
