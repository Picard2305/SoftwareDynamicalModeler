"""Map the fixed workload grid using validated native counter bounds."""

from experiments.queueing_demo.events import reconstruct_queue_occupancy
from experiments.queueing_demo.shared_counter import compare_counter_bounds
from tools.build_shared_counter_k6 import K6_COMMIT


def valid_shared_run_provenance(config, metadata):
    if not isinstance(config, dict) or not isinstance(metadata, dict):
        return False
    recorded = config.get("shared_counter") or {}
    build = recorded.get("build") or {}
    digest = build.get("binary_sha256")
    return bool(recorded.get("domain_id") and recorded.get("domain_id") == metadata.get("domain_id")
                and type(recorded.get("frequency_hz")) is int and recorded["frequency_hz"] > 0
                and recorded["frequency_hz"] == metadata.get("frequency_hz")
                and build.get("schema_version") == 1 and build.get("k6_commit") == K6_COMMIT
                and isinstance(digest, str) and len(digest) == 64
                and all(c in "0123456789abcdef" for c in digest))


def map_counter_grid(origin, *, run_id, domain_id, frequency_hz):
    def blocked(reason):
        return {"status": "BLOCKED", "reason": reason, "samples": []}

    if (not isinstance(origin, dict) or origin.get("status") != "valid"
            or origin.get("method") != "k6_scenario_start_qpc_bracket"
            or origin.get("run_id") != run_id or origin.get("domain_id") != domain_id
            or not domain_id or type(frequency_hz) is not int or frequency_hz <= 0
            or origin.get("frequency_hz") != frequency_hz):
        return blocked("invalid_counter_provenance")
    bounds = origin.get("start_ticks")
    if (not isinstance(bounds, list) or len(bounds) != 2
            or any(type(v) is not int or v < 0 for v in bounds) or bounds[0] > bounds[1]):
        return blocked("invalid_origin_bounds")
    if bounds[1] - bounds[0] + 2 >= frequency_hz:
        return blocked("origin_uncertainty_at_least_one_second")
    return {"status": "mapped", "reason": None,
            "samples": [[bounds[0] + k * frequency_hz, bounds[1] + k * frequency_hz]
                        for k in range(91)]}


def assess_shared_counter_grid(origin, events, metadata, *, run_id, event_stream_complete):
    findings = []
    report = {"clock_mode": "shared_qpc", "event_stream_completeness": "complete" if event_stream_complete else "incomplete",
              "clock_mapping_status": "BLOCKED", "queue_reconstruction_eligible": False,
              "primary_prediction_eligible": False, "initial_state": None, "scored_samples": [],
              "findings": findings, "prediction_analysis_performed": False,
              "offer_acceptance_shared_grid_comparison_performed": False}
    if not isinstance(metadata, dict):
        findings.append({"code": "missing_shared_counter_metadata"})
        return report
    domain, frequency = metadata.get("domain_id"), metadata.get("frequency_hz")
    grid = map_counter_grid(origin, run_id=run_id, domain_id=domain, frequency_hz=frequency)
    if grid["status"] != "mapped":
        findings.append({"code": grid["reason"]})
        return report
    samples = grid["samples"]
    start, end = metadata.get("start_ticks"), metadata.get("end_ticks")
    if (type(start) is not int or type(end) is not int or start < 0 or end < start
            or start + 1 > samples[0][0] or end - 1 < samples[-1][1]):
        findings.append({"code": "incomplete_shared_counter_horizon"})
        return report
    lifecycle_types = {"enqueued", "service_started", "service_completed", "processing_failed"}
    transformed, intervals = [], []
    for event in events:
        item = dict(event)
        if event.get("event_type") in lifecycle_types:
            bounds = [event.get("shared_counter_lower_ticks"), event.get("shared_counter_upper_ticks")]
            if (event.get("run_id") != run_id or event.get("shared_counter_domain_id") != domain
                    or event.get("shared_counter_frequency_hz") != frequency
                    or any(type(v) is not int or v < 0 for v in bounds)
                    or bounds[0] > bounds[1] or bounds[1] - bounds[0] >= frequency):
                findings.append({"code": "invalid_shared_event_bounds", "event_id": event.get("event_id")})
                return report
            intervals.append(bounds)
            item.update(monotonic_ns=None, monotonic_ns_lower=bounds[0], monotonic_ns_upper=bounds[1])
        transformed.append(item)
    midpoints = [(lo + hi) // 2 for lo, hi in samples]
    states = reconstruct_queue_occupancy(transformed, midpoints)
    result = []
    ambiguous = []
    for index, bounds in enumerate(samples):
        overlaps = any(compare_counter_bounds(bounds, event) == "overlap" for event in intervals)
        if overlaps:
            ambiguous.append(index)
        result.append({"grid_index": index, "shared_counter_interval_ticks": bounds, "ambiguous": overlaps,
                       **{key: None if overlaps else states[key][index]
                          for key in ("waiting_depth", "active_jobs", "unfinished_backlog")}})
    report.update(clock_mapping_status="mapped", initial_state=result[0], scored_samples=result[1:],
                  counter_frequency_hz=frequency, counter_domain_id=domain)
    if ambiguous:
        findings.append({"code": "ambiguous_grid_samples", "indices": ambiguous})
    findings.extend(states["findings"])
    report["queue_reconstruction_eligible"] = bool(event_stream_complete and not findings)
    return report
