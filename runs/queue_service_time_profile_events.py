import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


EVENT_SCHEMA_VERSION = 1
ORIGIN_SCHEMA_VERSION = 1
CALIBRATION_SCHEMA_VERSION = 1
OFFERED_METRIC = "offered_request_event"
ORIGIN_METRIC = "schedule_activation_event"
CALIBRATION_METRIC = "runtime_clock_exchange"


def _schedule_sha256(schedule):
    canonical_schedule = json.dumps(schedule, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical_schedule.encode("utf-8")).hexdigest()


def _origin_record(activation_points, summary, run_id):
    phases = summary.get("phases") or []
    expected_schedule_hash = _schedule_sha256(phases)
    findings = []
    if summary.get("run_id") != run_id:
        findings.append({"code": "origin_run_id_mismatch"})
    if summary.get("schedule_hash") != expected_schedule_hash:
        findings.append({"code": "schedule_hash_mismatch"})

    points_by_phase = {}
    for point in activation_points:
        phase = point["phase"]
        points_by_phase.setdefault(phase, []).append(point)

    if not phases or phases[0].get("start_seconds") != 0:
        findings.append({"code": "phase_zero_not_configured"})
    for phase in phases:
        name = phase.get("name")
        points = points_by_phase.get(name, [])
        if len(points) != 1:
            findings.append(
                {
                    "code": "phase_activation_count_mismatch",
                    "phase": name,
                    "expected": 1,
                    "observed": len(points),
                }
            )
            continue
        point = points[0]
        if point.get("run_id") != run_id:
            findings.append({"code": "origin_run_id_mismatch", "phase": name})
        if point.get("profile") != summary.get("profile"):
            findings.append({"code": "origin_profile_mismatch", "phase": name})
        if point.get("schedule_hash") != expected_schedule_hash:
            findings.append({"code": "phase_schedule_hash_mismatch", "phase": name})

    baseline_phase = phases[0].get("name") if phases else None
    baseline_points = points_by_phase.get(baseline_phase, [])
    origin_point = baseline_points[0] if len(baseline_points) == 1 else None
    origin_unix_ms = origin_point["origin_unix_ms"] if origin_point else None
    origin_uncertainty_ns = origin_point["origin_precision_ns"] if origin_point else None
    phase_boundaries = []
    for phase in phases:
        points = points_by_phase.get(phase.get("name"), [])
        point = points[0] if len(points) == 1 else None
        observed_unix_ms = point["origin_unix_ms"] if point else None
        phase_boundaries.append(
            {
                "phase": phase.get("name"),
                "configured_offset_from_origin_ns": round(
                    phase.get("start_seconds", 0) * 1_000_000_000
                ),
                "observed_start_unix_ms": observed_unix_ms,
                "offset_from_origin_ns": (
                    0
                    if phase.get("start_seconds", 0) == 0
                    else round(phase.get("start_seconds", 0) * 1_000_000_000)
                ),
                "observed_offset_from_origin_ns": (
                    (observed_unix_ms - origin_unix_ms) * 1_000_000
                    if observed_unix_ms is not None and origin_unix_ms is not None
                    else None
                ),
                "uncertainty_ns": (
                    point["origin_precision_ns"] + origin_uncertainty_ns
                    if point and origin_uncertainty_ns is not None
                    else None
                ),
            }
        )

    if origin_point is None:
        findings.append({"code": "phase_zero_origin_missing"})
    if origin_point and (
        origin_point.get("generator_clock_domain_id") != f"k6:{run_id}:unix"
        or origin_point.get("generator_monotonic_domain_id") != f"k6:{run_id}:test-run"
        or not origin_point.get("observation_method")
    ):
        findings.append({"code": "origin_provenance_invalid"})

    origin_timestamp_utc = None
    origin_interval = None
    if origin_unix_ms is not None and origin_uncertainty_ns is not None:
        origin_timestamp_utc = datetime.fromtimestamp(
            origin_unix_ms / 1000, timezone.utc
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        origin_ns = origin_unix_ms * 1_000_000
        origin_interval = [
            origin_ns - origin_uncertainty_ns,
            origin_ns + origin_uncertainty_ns,
        ]

    shared = None
    if any(point.get("shared_counter") is not None for point in activation_points):
        shared = origin_point.get("shared_counter") if origin_point else None
        for point in activation_points:
            counter = point.get("shared_counter")
            if (not counter or not shared or counter["domain_id"] != shared["domain_id"]
                    or counter["frequency_hz"] != shared["frequency_hz"]
                    or counter["start_ticks"][0] <= 0
                    or counter["start_ticks"][1] < counter["start_ticks"][0]):
                findings.append({"code": "invalid_shared_counter_origin", "phase": point["phase"]})
        if shared:
            shared = {**shared, "run_id": run_id, "status": "valid" if not findings else "BLOCKED",
                      "method": "k6_scenario_start_qpc_bracket"}

    return {
        "origin_schema_version": ORIGIN_SCHEMA_VERSION,
        "record_type": "workload_schedule_origin",
        "run_id": run_id,
        "profile": summary.get("profile"),
        "schedule_hash": expected_schedule_hash,
        "generator_clock_domain_id": f"k6:{run_id}:unix",
        "generator_monotonic_clock_domain_id": f"k6:{run_id}:test-run",
        "origin_phase": baseline_phase,
        "origin_unix_ms": origin_unix_ms,
        "origin_timestamp_utc": origin_timestamp_utc,
        "origin_uncertainty_ns": origin_uncertainty_ns,
        "origin_interval_unix_ns": origin_interval,
        "origin_observation_wall_bounds_ms": (
            [
                origin_point["observation_wall_before_ms"],
                origin_point["observation_wall_after_ms"],
            ]
            if origin_point
            else None
        ),
        "origin_observation_monotonic_bounds_ns": (
            [
                origin_point["observation_monotonic_before_ns"],
                origin_point["observation_monotonic_after_ns"],
            ]
            if origin_point
            else None
        ),
        "observation_method": "k6 exec.scenario.startTime",
        **({"shared_counter": shared} if shared is not None else {}),
        "phase_boundaries": phase_boundaries,
        "validation_findings": findings,
        "status": "valid" if not findings else "BLOCKED",
    }


def write_generator_events(metrics_path, events_path, run_id):
    metrics_path = Path(metrics_path)
    events_path = Path(events_path)
    events = []
    findings = []
    activation_points = []
    exchanges = []

    with metrics_path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("type") == "Point" and record.get("metric") == CALIBRATION_METRIC:
                tags = (record.get("data") or {}).get("tags") or {}
                integer_fields = (
                    "exchange_sequence", "generator_send_monotonic_ns",
                    "generator_receive_monotonic_ns", "app_receive_before_monotonic_ns",
                    "app_receive_after_monotonic_ns", "app_response_before_monotonic_ns",
                    "app_response_after_monotonic_ns",
                )
                try:
                    exchange = {key: tags[key] for key in (
                        "run_id", "phase", "generator_clock_domain_id",
                        "app_clock_domain_id", "calibration_method",
                    )}
                    exchange.update({key: int(tags[key]) for key in integer_fields})
                    exchange["calibration_schema_version"] = CALIBRATION_SCHEMA_VERSION
                    exchanges.append(exchange)
                except (KeyError, TypeError, ValueError, OverflowError) as error:
                    findings.append({"code": "invalid_clock_exchange_point", "line_number": line_number, "detail": str(error)})
                continue
            if record.get("type") == "Point" and record.get("metric") == ORIGIN_METRIC:
                data = record.get("data") or {}
                tags = data.get("tags") or {}
                try:
                    point = {
                        "phase": tags["phase"],
                        "run_id": tags["run_id"],
                        "profile": tags["profile"],
                        "schedule_hash": tags["schedule_hash"],
                        "generator_clock_domain_id": tags["generator_clock_domain_id"],
                        "generator_monotonic_domain_id": tags["generator_monotonic_domain_id"],
                        "origin_unix_ms": int(data["value"]),
                        "origin_precision_ns": int(tags["origin_precision_ns"]),
                        "observation_wall_before_ms": int(tags["origin_observation_wall_before_ms"]),
                        "observation_wall_after_ms": int(tags["origin_observation_wall_after_ms"]),
                        "observation_monotonic_before_ns": int(tags["origin_observation_monotonic_before_ns"]),
                        "observation_monotonic_after_ns": int(tags["origin_observation_monotonic_after_ns"]),
                        "observation_method": "k6 exec.scenario.startTime",
                    }
                    if "shared_counter_domain_id" in tags:
                        point["shared_counter"] = {
                            "domain_id": tags["shared_counter_domain_id"],
                            "frequency_hz": int(tags["shared_counter_frequency_hz"]),
                            "start_ticks": [int(tags["shared_counter_before_ticks"]),
                                            int(tags["shared_counter_after_ticks"])],
                        }
                    activation_points.append(point)
                except (KeyError, TypeError, ValueError, OverflowError) as error:
                    findings.append({"code": "invalid_origin_metric_point", "line_number": line_number, "detail": str(error)})
                continue
            if record.get("type") != "Point" or record.get("metric") != OFFERED_METRIC:
                continue
            data = record.get("data", {})
            tags = data.get("tags") or {}
            try:
                job_id = tags["job_id"]
                phase = tags["phase"]
                producer_id = tags["producer_id"]
                producer_sequence = int(tags["producer_sequence"])
                timestamp_utc = tags["offered_at_utc"]
                monotonic_ns = round(float(data["value"]) * 1_000_000)
            except (KeyError, TypeError, ValueError) as error:
                findings.append(
                    {
                        "code": "invalid_offered_metric_point",
                        "line_number": line_number,
                        "detail": str(error),
                    }
                )
                continue

            events.append(
                {
                    "run_id": run_id,
                    "job_id": job_id,
                    "event_id": f"{job_id}:offered",
                    "event_type": "offered",
                    "event_schema_version": EVENT_SCHEMA_VERSION,
                    "timestamp_utc": timestamp_utc,
                    "monotonic_ns": monotonic_ns,
                    "clock_domain_id": f"k6:{run_id}:test-run",
                    "producer_id": producer_id,
                    "producer_sequence": producer_sequence,
                    "enqueue_sequence": None,
                    "causal_parent_event_id": None,
                    "worker_id": None,
                    "phase": phase,
                }
            )

    events.sort(key=lambda event: (event["monotonic_ns"], event["producer_id"], event["producer_sequence"]))
    with events_path.with_name("runtime-clock-exchanges.jsonl").open("x", encoding="utf-8") as stream:
        for exchange in exchanges:
            stream.write(json.dumps(exchange, sort_keys=True, separators=(",", ":")) + "\n")
    with events_path.open("x", encoding="utf-8") as stream:
        for event in events:
            stream.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")

    summary_path = metrics_path.parent / "k6-summary.json"
    expected_events = None
    if summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        origin = _origin_record(activation_points, summary, run_id)
        with events_path.with_name("workload-origin.json").open("x", encoding="utf-8") as stream:
            json.dump(origin, stream, indent=2, sort_keys=True)
            stream.write("\n")
        expected_events = summary.get("request_attempts_started")
        if expected_events is not None and expected_events != len(events):
            findings.append(
                {
                    "code": "offered_event_count_mismatch",
                    "expected_events": expected_events,
                    "recorded_events": len(events),
                }
            )

    metadata = {
        "run_id": run_id,
        "event_schema_version": EVENT_SCHEMA_VERSION,
        "producer_id": f"k6:{run_id}",
        "clock_domain_id": f"k6:{run_id}:test-run",
        "clock_source": "k6 execution.instance.currentTestRunDuration",
        "timestamp_source": "k6 VU Date.toISOString() at request-attempt start",
        "cross_process_alignment": "unsupported",
        "calibration_performed": bool(exchanges),
        "recorded_clock_exchanges": len(exchanges),
        "expected_events": expected_events,
        "written_events": len(events),
        "dropped_events": max(0, (expected_events or 0) - len(events)),
        "data_quality_findings": findings,
    }
    metadata_path = events_path.with_name("generator-events-metadata.json")
    with metadata_path.open("x", encoding="utf-8") as stream:
        json.dump(metadata, stream, indent=2, sort_keys=True)
        stream.write("\n")

    return metadata
