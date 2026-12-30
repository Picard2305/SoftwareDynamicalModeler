"""Validate sampled clock exchanges without assuming symmetric transport latency."""

METHOD = "sampled_existing_post_round_trip"
BOUNDARY_METHOD = "dedicated_boundary_probe_round_trip"
MAX_UNCERTAINTY_NS = 1_000_000_000
MAX_CALIBRATION_GAP_NS = 2_000_000_000


def assess_calibration_coverage(assessment, origin_interval_ns, horizon_ns):
    """Require boundary probes and at most two seconds between exchanges."""
    findings = []
    intervals = sorted(assessment["intervals"], key=lambda item: item["generator_interval_ns"][0])
    pre = [item for item in intervals if item["phase"] == "calibration_pre"]
    post = [item for item in intervals if item["phase"] == "calibration_post"]
    if assessment["status"] != "VALID_EXCHANGES":
        findings.append({"code": "invalid_calibration"})
    if len(pre) != 3 or len(post) != 3:
        findings.append({"code": "boundary_probe_count_mismatch", "pre": len(pre), "post": len(post)})
    if not pre or not all(item["generator_interval_ns"][1] <= origin_interval_ns[0] for item in pre):
        findings.append({"code": "missing_pre_origin_coverage"})
    if not post or not all(item["generator_interval_ns"][0] >= origin_interval_ns[1] + horizon_ns for item in post):
        findings.append({"code": "missing_post_horizon_coverage"})
    before = [i for i, item in enumerate(intervals) if item["generator_interval_ns"][1] <= origin_interval_ns[0]]
    after = [i for i, item in enumerate(intervals) if item["generator_interval_ns"][0] >= origin_interval_ns[1] + horizon_ns]
    relevant = intervals[max(before):min(after) + 1] if before and after else intervals
    gaps = []
    for left, right in zip(relevant, relevant[1:]):
        gap = max(0, right["generator_interval_ns"][0] - left["generator_interval_ns"][1])
        gaps.append(gap)
        if gap > MAX_CALIBRATION_GAP_NS:
            findings.append({"code": "calibration_coverage_gap", "gap_ns": gap})
    return {"status": "BLOCKED" if findings else "covered", "findings": findings,
            "maximum_accepted_gap_ns": MAX_CALIBRATION_GAP_NS,
            "maximum_observed_gap_ns": max(gaps) if gaps else None}


def assess_runtime_exchanges(exchanges, *, run_id, app_clock_domain_id):
    """Return causal offset bounds for each exchange. Coverage is assessed separately."""
    intervals = []
    findings = []
    seen = set()
    fields = (
        "generator_send_monotonic_ns", "generator_receive_monotonic_ns",
        "app_receive_before_monotonic_ns", "app_receive_after_monotonic_ns",
        "app_response_before_monotonic_ns", "app_response_after_monotonic_ns",
    )
    for index, record in enumerate(exchanges):
        def reject(code):
            findings.append({"code": code, "record_index": index})

        if not isinstance(record, dict):
            reject("invalid_exchange_record")
            continue
        if (record.get("calibration_schema_version") != 1
                or record.get("run_id") != run_id
                or record.get("generator_clock_domain_id") != f"k6:{run_id}:test-run"
                or not app_clock_domain_id
                or record.get("app_clock_domain_id") != app_clock_domain_id
                or record.get("calibration_method") not in {METHOD, BOUNDARY_METHOD}
                or not record.get("phase")):
            reject("exchange_provenance_mismatch")
            continue
        sequence = record.get("exchange_sequence")
        if ((record["calibration_method"] == BOUNDARY_METHOD
             and record["phase"] not in {"calibration_pre", "calibration_post"})
                or (record["calibration_method"] == METHOD
                    and record["phase"] in {"calibration_pre", "calibration_post"})):
            reject("exchange_method_phase_mismatch")
            continue
        if type(sequence) is not int or sequence < 0 or (record["phase"], sequence) in seen:
            reject("invalid_exchange_sequence")
            continue
        seen.add((record["phase"], sequence))
        if any(type(record.get(field)) is not int or record[field] < 0 for field in fields):
            reject("invalid_exchange_timestamp")
            continue
        send, receive, app_start, app_start_end, app_response, app_response_end = (
            record[field] for field in fields
        )
        if receive < send or not app_start <= app_start_end <= app_response <= app_response_end:
            reject("invalid_exchange_causality")
            continue
        # The application receives after send and responds before generator receive.
        lower = app_response - receive
        upper = app_start_end - send
        if lower > upper:
            reject("empty_exchange_offset_interval")
            continue
        intervals.append({
            "exchange_sequence": sequence,
            "phase": record["phase"],
            "method": record["calibration_method"],
            "generator_interval_ns": [send, receive],
            "app_minus_generator_ns": [lower, upper],
            "uncertainty_ns": upper - lower,
        })
    if not intervals:
        findings.append({"code": "no_valid_clock_exchanges"})
    return {"status": "BLOCKED" if findings else "VALID_EXCHANGES",
            "intervals": intervals, "findings": findings}


def map_generator_interval(lower_ns, upper_ns, assessment):
    """Map between bracketing exchanges using their observed offset envelope.

    This envelope cannot rule out unobserved clock excursions between exchanges.
    No extrapolation is performed.
    """
    def blocked(reason):
        return {"status": "BLOCKED", "app_interval_ns": None, "reason": reason}

    if (type(lower_ns) is not int or type(upper_ns) is not int
            or lower_ns < 0 or lower_ns > upper_ns):
        return blocked("invalid_generator_interval")
    if assessment.get("status") != "VALID_EXCHANGES":
        return blocked("invalid_calibration")
    intervals = assessment["intervals"]
    left = [item for item in intervals if item["generator_interval_ns"][1] <= lower_ns]
    right = [item for item in intervals if item["generator_interval_ns"][0] >= upper_ns]
    if not left or not right:
        return blocked("calibration_does_not_bracket_interval")
    start = max(item["generator_interval_ns"][1] for item in left)
    end = min(item["generator_interval_ns"][0] for item in right)
    relevant = [item for item in intervals
                if item["generator_interval_ns"][1] >= start
                and item["generator_interval_ns"][0] <= end]
    offset_lower = min(item["app_minus_generator_ns"][0] for item in relevant)
    offset_upper = max(item["app_minus_generator_ns"][1] for item in relevant)
    mapped = [lower_ns + offset_lower, upper_ns + offset_upper]
    if mapped[1] - mapped[0] >= MAX_UNCERTAINTY_NS:
        return blocked("uncertainty_at_least_one_second")
    return {"status": "mapped", "app_interval_ns": mapped, "reason": None}
