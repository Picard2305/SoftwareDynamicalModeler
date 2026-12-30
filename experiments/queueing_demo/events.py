import json
import queue
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


EVENT_SCHEMA_VERSION = 1
DEFAULT_EVENT_BUFFER_CAPACITY = 65_536
CLOCK_ANCHOR_LATENESS_GRACE_SECONDS = 0.1
_REQUIRED_FIELDS = (
    "run_id",
    "event_id",
    "event_type",
    "event_schema_version",
    "timestamp_utc",
    "monotonic_ns",
    "clock_domain_id",
    "producer_id",
    "producer_sequence",
    "enqueue_sequence",
    "causal_parent_event_id",
    "worker_id",
)
_UNSET = object()


def utc_timestamp():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def clock_offset_interval(
    app_transition_lower_ns,
    app_transition_upper_ns,
    generator_before_ns,
    generator_after_ns,
):
    if app_transition_lower_ns > app_transition_upper_ns:
        raise ValueError("application transition bounds are reversed")
    if generator_before_ns > generator_after_ns:
        raise ValueError("generator clock bounds are reversed")
    return {
        "lower_ns": app_transition_lower_ns - generator_after_ns,
        "upper_ns": app_transition_upper_ns - generator_before_ns,
    }


def compare_clock_intervals(first, second):
    first_lower, first_upper = first
    second_lower, second_upper = second
    if first_lower > first_upper or second_lower > second_upper:
        raise ValueError("clock interval bounds are reversed")
    if first_upper < second_lower:
        return "before"
    if first_lower > second_upper:
        return "after"
    return "overlap"


def _utc_timestamp_ns(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as error:
        raise ValueError("UTC timestamp must be ISO-8601") from error
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError("UTC timestamp must be timezone-aware UTC")
    elapsed = parsed.astimezone(timezone.utc).replace(microsecond=0) - datetime(
        1970,
        1,
        1,
        tzinfo=timezone.utc,
    )
    fractional_seconds = re.search(r"\.(\d+)", value)
    fraction_ns = (
        int((fractional_seconds.group(1) + "000000000")[:9])
        if fractional_seconds
        else 0
    )
    return elapsed.days * 86_400_000_000_000 + elapsed.seconds * 1_000_000_000 + fraction_ns


def clock_anchor_offset_interval(anchor):
    before_ns = anchor.get("monotonic_before_ns")
    after_ns = anchor.get("monotonic_after_ns")
    precision_ns = anchor.get("utc_reading_precision_ns")
    values = (before_ns, after_ns, precision_ns)
    if any(not isinstance(value, int) or isinstance(value, bool) for value in values):
        raise ValueError("anchor monotonic bounds and UTC precision must be integers")
    if before_ns > after_ns or precision_ns < 0:
        raise ValueError("anchor bounds or UTC precision are invalid")
    utc_ns = _utc_timestamp_ns(anchor.get("timestamp_utc"))
    return {
        "lower_ns": utc_ns - precision_ns - after_ns,
        "upper_ns": utc_ns + precision_ns - before_ns,
    }


def _clock_anchor_segments(anchors, max_anchor_interval_ns):
    if (
        isinstance(max_anchor_interval_ns, bool)
        or not isinstance(max_anchor_interval_ns, int)
        or max_anchor_interval_ns <= 0
    ):
        raise ValueError("max_anchor_interval_ns must be a positive integer")
    ordered = sorted(anchors, key=lambda anchor: anchor["anchor_sequence"])
    offsets = [clock_anchor_offset_interval(anchor) for anchor in ordered]
    segments = []
    for index, (left, right) in enumerate(zip(ordered, ordered[1:])):
        left_offset = offsets[index]
        right_offset = offsets[index + 1]
        start_ns = left["monotonic_before_ns"]
        end_ns = right["monotonic_after_ns"]
        findings = []
        interval_ns = right["monotonic_before_ns"] - left["monotonic_before_ns"]
        if (
            not left.get("run_id")
            or not right.get("run_id")
            or left.get("run_id") != right.get("run_id")
            or not left.get("clock_domain_id")
            or not right.get("clock_domain_id")
            or left.get("clock_domain_id") != right.get("clock_domain_id")
        ):
            findings.append(
                {
                    "code": "invalid_anchor_domain",
                    "affected_monotonic_interval_ns": [start_ns, end_ns],
                    "detail": "adjacent anchors do not share a run and clock domain",
                }
            )
        if right["anchor_sequence"] != left["anchor_sequence"] + 1 or interval_ns > max_anchor_interval_ns:
            findings.append(
                {
                    "code": "mapping_gap",
                    "affected_monotonic_interval_ns": [start_ns, end_ns],
                    "detail": "anchor sequence or cadence leaves an unmappable interval",
                }
            )
        if _utc_timestamp_ns(right["timestamp_utc"]) < _utc_timestamp_ns(left["timestamp_utc"]):
            findings.append(
                {
                    "code": "utc_regression",
                    "affected_monotonic_interval_ns": [start_ns, end_ns],
                    "detail": "UTC reading regressed between adjacent anchors",
                }
            )
        left_width = left_offset["upper_ns"] - left_offset["lower_ns"]
        right_width = right_offset["upper_ns"] - right_offset["lower_ns"]
        midpoint_change_twice_ns = abs(
            (right_offset["lower_ns"] + right_offset["upper_ns"])
            - (left_offset["lower_ns"] + left_offset["upper_ns"])
        )
        threshold_twice_ns = max(2_000_000, 3 * (left_width + right_width))
        if midpoint_change_twice_ns > threshold_twice_ns:
            findings.append(
                {
                    "code": "suspected_mapping_discontinuity",
                    "affected_monotonic_interval_ns": [start_ns, end_ns],
                    "detail": "adjacent offset midpoint change exceeds the operational threshold",
                }
            )
        status = findings[0]["code"] if findings else "valid"
        segments.append(
            {
                "start_monotonic_ns": start_ns,
                "end_monotonic_ns": end_ns,
                "offset_lower_ns": min(left_offset["lower_ns"], right_offset["lower_ns"]),
                "offset_upper_ns": max(left_offset["upper_ns"], right_offset["upper_ns"]),
                "status": status,
                "findings": findings,
            }
        )
    return ordered, offsets, segments


def summarize_clock_anchors(anchors, max_anchor_interval_ns):
    ordered, offsets, segments = _clock_anchor_segments(anchors, max_anchor_interval_ns)
    findings = [finding for segment in segments for finding in segment["findings"]]
    if not ordered:
        findings.append({"code": "mapping_gap", "detail": "no clock anchors are available"})
    else:
        if ordered[0].get("anchor_kind") != "startup" or ordered[0]["anchor_sequence"] != 1:
            findings.append(
                {
                    "code": "mapping_gap",
                    "affected_monotonic_interval_ns": [
                        ordered[0]["monotonic_before_ns"],
                        ordered[0]["monotonic_after_ns"],
                    ],
                    "detail": "startup anchor is missing or sequence does not begin at one",
                }
            )
        if ordered[-1].get("anchor_kind") != "shutdown":
            findings.append(
                {
                    "code": "mapping_gap",
                    "affected_monotonic_interval_ns": [
                        ordered[-1]["monotonic_before_ns"],
                        ordered[-1]["monotonic_after_ns"],
                    ],
                    "detail": "shutdown anchor is missing",
                }
            )
    intervals = [
        {
            "anchor_sequence": anchor["anchor_sequence"],
            "lower_ns": offset["lower_ns"],
            "upper_ns": offset["upper_ns"],
            "uncertainty_ns": (offset["upper_ns"] - offset["lower_ns"]) / 2,
        }
        for anchor, offset in zip(ordered, offsets)
    ]
    return {
        "anchor_count": len(ordered),
        "offset_intervals": intervals,
        "segments": segments,
        "findings": findings,
        "unobserved_step_reversal_ruled_out": False,
    }


def map_monotonic_interval_to_utc(
    event_lower_ns,
    event_upper_ns,
    anchors,
    max_anchor_interval_ns,
):
    """Map using the min/max offset envelope of bracketing anchors; unobserved excursions remain possible."""
    if (
        not isinstance(event_lower_ns, int)
        or isinstance(event_lower_ns, bool)
        or not isinstance(event_upper_ns, int)
        or isinstance(event_upper_ns, bool)
        or event_lower_ns > event_upper_ns
    ):
        raise ValueError("event monotonic bounds must be ordered integers")
    ordered, offsets, segments = _clock_anchor_segments(anchors, max_anchor_interval_ns)
    if not ordered:
        return {
            "status": "mapping_gap",
            "utc_lower_ns": None,
            "utc_upper_ns": None,
            "findings": [{"code": "mapping_gap", "detail": "no clock anchors are available"}],
        }
    left_candidates = [
        index
        for index, anchor in enumerate(ordered)
        if anchor["monotonic_before_ns"] <= event_lower_ns
    ]
    right_candidates = [
        index
        for index, anchor in enumerate(ordered)
        if anchor["monotonic_after_ns"] >= event_upper_ns
    ]
    if not left_candidates or not right_candidates:
        return {
            "status": "mapping_gap",
            "utc_lower_ns": None,
            "utc_upper_ns": None,
            "findings": [
                {
                    "code": "mapping_gap",
                    "affected_monotonic_interval_ns": [event_lower_ns, event_upper_ns],
                    "detail": "event is not bracketed by available clock anchors",
                }
            ],
        }
    left_index = max(left_candidates)
    right_index = min(right_candidates)
    if left_index > right_index:
        left_index, right_index = right_index, left_index
    relevant_segments = segments[left_index:right_index]
    invalid_segments = [segment for segment in relevant_segments if segment["status"] != "valid"]
    if invalid_segments:
        findings = [finding for segment in invalid_segments for finding in segment["findings"]]
        status = findings[0]["code"]
        return {
            "status": status,
            "utc_lower_ns": None,
            "utc_upper_ns": None,
            "affected_monotonic_interval_ns": [
                min(segment["start_monotonic_ns"] for segment in invalid_segments),
                max(segment["end_monotonic_ns"] for segment in invalid_segments),
            ],
            "findings": findings,
        }
    relevant_offsets = offsets[left_index : right_index + 1]
    return {
        "status": "mapped",
        "utc_lower_ns": event_lower_ns + min(offset["lower_ns"] for offset in relevant_offsets),
        "utc_upper_ns": event_upper_ns + max(offset["upper_ns"] for offset in relevant_offsets),
        "findings": [],
    }


def assess_utc_grid_reconstruction(
    events,
    anchors,
    sample_times_utc_ns,
    max_anchor_interval_ns,
    *,
    event_stream_complete,
    primary_analysis_checks_pass,
):
    lifecycle_types = {"enqueued", "service_started", "service_completed", "processing_failed"}
    mapped_events = []
    mapping_findings = []
    unmapped_event_ids = []
    mapping_status = "valid"
    for event in events:
        if event.get("event_type") not in lifecycle_types:
            continue
        if event.get("monotonic_ns") is None:
            lower_ns = event.get("monotonic_ns_lower")
            upper_ns = event.get("monotonic_ns_upper")
        else:
            lower_ns = upper_ns = event["monotonic_ns"]
        mapped = map_monotonic_interval_to_utc(
            lower_ns,
            upper_ns,
            anchors,
            max_anchor_interval_ns,
        )
        if mapped["status"] != "mapped":
            if mapping_status == "valid":
                mapping_status = mapped["status"]
            unmapped_event_ids.append(event.get("event_id"))
            mapping_findings.extend(
                {**finding, "event_id": event.get("event_id"), "job_id": event.get("job_id")}
                for finding in mapped["findings"]
            )
            continue
        mapped_event = dict(event)
        mapped_event["monotonic_ns"] = None
        mapped_event["monotonic_ns_lower"] = mapped["utc_lower_ns"]
        mapped_event["monotonic_ns_upper"] = mapped["utc_upper_ns"]
        mapped_events.append(mapped_event)

    ordered_anchors, _, segments = _clock_anchor_segments(anchors, max_anchor_interval_ns)
    unmapped_grid_samples = []
    for sample_index, sample_time_ns in enumerate(sample_times_utc_ns):
        coverage_segments = []
        invalid_coverages = []
        for segment_index, segment in enumerate(segments):
            left = ordered_anchors[segment_index]
            right = ordered_anchors[segment_index + 1]
            left_utc_ns = _utc_timestamp_ns(left["timestamp_utc"])
            right_utc_ns = _utc_timestamp_ns(right["timestamp_utc"])
            left_precision = left["utc_reading_precision_ns"]
            right_precision = right["utc_reading_precision_ns"]
            utc_lower_ns = min(left_utc_ns - left_precision, right_utc_ns - right_precision)
            utc_upper_ns = max(left_utc_ns + left_precision, right_utc_ns + right_precision)
            if utc_lower_ns <= sample_time_ns <= utc_upper_ns:
                if segment["status"] == "valid":
                    coverage_segments.append(segment)
                else:
                    invalid_coverages.append(segment)
        if len(ordered_anchors) == 1:
            anchor = ordered_anchors[0]
            anchor_utc_ns = _utc_timestamp_ns(anchor["timestamp_utc"])
            precision_ns = anchor["utc_reading_precision_ns"]
            if anchor_utc_ns - precision_ns <= sample_time_ns <= anchor_utc_ns + precision_ns:
                coverage_segments.append({"status": "valid"})
        if coverage_segments:
            continue
        unmapped_grid_samples.append(sample_index)
        invalid_findings = [
            finding
            for segment in invalid_coverages
            for finding in segment["findings"]
        ]
        finding = (
            invalid_findings[0]
            if invalid_findings
            else {
                "code": "mapping_gap",
                "detail": "UTC-grid sample is outside valid anchor coverage",
            }
        )
        if mapping_status == "valid":
            mapping_status = finding["code"]
        mapping_findings.append({**finding, "sample_index": sample_index, "sample_time_utc_ns": sample_time_ns})

    if unmapped_event_ids:
        waiting_depth = [None] * len(sample_times_utc_ns)
        active_jobs = [None] * len(sample_times_utc_ns)
        unfinished_backlog = [None] * len(sample_times_utc_ns)
        reconstruction_findings = mapping_findings
        ambiguous_samples = list(range(len(sample_times_utc_ns)))
    else:
        reconstruction = reconstruct_queue_occupancy(mapped_events, sample_times_utc_ns)
        waiting_depth = reconstruction["waiting_depth"]
        active_jobs = reconstruction["active_jobs"]
        unfinished_backlog = reconstruction["unfinished_backlog"]
        reconstruction_findings = reconstruction["findings"] + mapping_findings
        ambiguous_samples = [
            index
            for index, waiting in enumerate(waiting_depth)
            if waiting is None
        ]
        for index in unmapped_grid_samples:
            waiting_depth[index] = None
            active_jobs[index] = None
            unfinished_backlog[index] = None
            if index not in ambiguous_samples:
                ambiguous_samples.append(index)
    ambiguous_samples.sort()
    queue_eligible = (
        event_stream_complete
        and not unmapped_event_ids
        and not unmapped_grid_samples
        and not ambiguous_samples
        and not reconstruction_findings
    )
    return {
        "event_stream_completeness": "complete" if event_stream_complete else "incomplete",
        "clock_mapping_status": mapping_status,
        "queue_reconstruction_eligible": queue_eligible,
        "primary_prediction_eligible": queue_eligible and primary_analysis_checks_pass,
        "waiting_depth": waiting_depth,
        "active_jobs": active_jobs,
        "unfinished_backlog": unfinished_backlog,
        "ambiguous_grid_samples": ambiguous_samples,
        "unmapped_event_ids": unmapped_event_ids,
        "unmapped_grid_samples": unmapped_grid_samples,
        "findings": reconstruction_findings,
        "unobserved_step_reversal_ruled_out": False,
    }


def validate_event_stream(events):
    findings = []
    event_ids = set()
    producer_sequences = {}
    lifecycle = {}

    def add_finding(code, event, detail):
        findings.append(
            {
                "code": code,
                "event_id": event.get("event_id"),
                "job_id": event.get("job_id"),
                "detail": detail,
            }
        )

    for event in events:
        for field in _REQUIRED_FIELDS:
            if field not in event or (
                field in {"run_id", "event_id", "event_type", "timestamp_utc", "clock_domain_id", "producer_id"}
                and not event[field]
            ):
                add_finding("missing_required_field", event, field)

        event_id = event.get("event_id")
        if event_id in event_ids:
            add_finding("duplicate_event_id", event, "event ID is repeated")
        event_ids.add(event_id)

        timestamp = event.get("timestamp_utc")
        if timestamp:
            try:
                parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            except (AttributeError, ValueError):
                parsed = None
            if parsed is None or parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
                add_finding("invalid_utc_timestamp", event, "timestamp must be timezone-aware UTC")

        if event.get("monotonic_ns") is None:
            lower = event.get("monotonic_ns_lower")
            upper = event.get("monotonic_ns_upper")
            if not isinstance(lower, int) or not isinstance(upper, int) or lower > upper:
                add_finding("invalid_monotonic_bounds", event, "uncertain event needs ordered integer bounds")

        producer_id = event.get("producer_id")
        sequence = event.get("producer_sequence")
        if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 1:
            add_finding("invalid_producer_sequence", event, "producer sequence must be a positive integer")
        elif producer_id:
            previous = producer_sequences.get(producer_id, 0)
            if sequence > previous + 1:
                add_finding("producer_sequence_gap", event, f"expected {previous + 1}, got {sequence}")
            elif sequence <= previous:
                add_finding("producer_sequence_not_increasing", event, f"previous sequence was {previous}")
            producer_sequences[producer_id] = sequence

        job_id = event.get("job_id")
        event_type = event.get("event_type")
        if not job_id:
            continue
        state = lifecycle.setdefault(job_id, {"state": "new", "enqueue_event_id": None, "start_event_id": None})
        if event_type == "enqueued":
            if state["state"] != "new":
                add_finding("invalid_lifecycle_transition", event, "job was enqueued more than once")
            else:
                state["state"] = "enqueued"
                state["enqueue_event_id"] = event_id
        elif event_type == "service_started":
            if state["state"] != "enqueued":
                add_finding("invalid_lifecycle_transition", event, "service start must follow enqueue")
            elif event.get("causal_parent_event_id") != state["enqueue_event_id"]:
                add_finding("invalid_causal_parent", event, "service start must reference enqueue event")
            else:
                state["state"] = "in_service"
                state["start_event_id"] = event_id
        elif event_type in {"service_completed", "processing_failed"}:
            if state["state"] != "in_service":
                add_finding("invalid_lifecycle_transition", event, "terminal event must follow service start")
            elif event.get("causal_parent_event_id") != state["start_event_id"]:
                add_finding("invalid_causal_parent", event, "terminal event must reference service start")
            else:
                state["state"] = "terminal"
        elif event_type == "unfinished_at_shutdown" and state["state"] not in {"enqueued", "in_service"}:
            add_finding("invalid_lifecycle_transition", event, "shutdown snapshot needs unfinished accepted work")

    return findings


def reconstruct_queue_occupancy(events, sample_times_ns):
    events = list(events)
    lifecycle_findings = [
        finding
        for finding in validate_event_stream(events)
        if finding["code"] in {"invalid_lifecycle_transition", "invalid_causal_parent"}
    ]
    invalid_lifecycle_event_ids = {
        finding["event_id"] for finding in lifecycle_findings
    }
    findings = list(lifecycle_findings)
    jobs = {}
    ambiguous_samples = set()

    for event in events:
        event_type = event.get("event_type")
        if event_type not in {"enqueued", "service_started", "service_completed", "processing_failed"}:
            continue
        job_id = event.get("job_id")
        if not job_id:
            findings.append(
                {"code": "missing_job_id", "event_id": event.get("event_id"), "detail": "lifecycle event has no job ID"}
            )
            continue
        job_events = jobs.setdefault(job_id, [])
        if event.get("monotonic_ns") is None:
            lower = event.get("monotonic_ns_lower")
            upper = event.get("monotonic_ns_upper")
        else:
            lower = upper = event["monotonic_ns"]
        if not isinstance(lower, int) or not isinstance(upper, int) or lower > upper:
            findings.append(
                {"code": "invalid_event_time", "event_id": event.get("event_id"), "detail": "event has no usable monotonic time"}
            )
            if event.get("event_id") in invalid_lifecycle_event_ids:
                ambiguous_samples.update(range(len(sample_times_ns)))
            continue
        job_events.append((event_type, lower, upper, event))
        if event.get("event_id") in invalid_lifecycle_event_ids:
            ambiguous_samples.update(
                index
                for index, sample_time in enumerate(sample_times_ns)
                if upper <= sample_time
            )
        if lower < upper:
            for index, sample_time in enumerate(sample_times_ns):
                if lower <= sample_time <= upper:
                    ambiguous_samples.add(index)
                    findings.append(
                        {
                            "code": "ambiguous_event_time_at_sample",
                            "event_id": event.get("event_id"),
                            "job_id": job_id,
                            "sample_time_ns": sample_time,
                        }
                    )

    waiting_depth = []
    active_jobs = []
    unfinished_backlog = []
    for index, sample_time in enumerate(sample_times_ns):
        if index in ambiguous_samples:
            waiting_depth.append(None)
            active_jobs.append(None)
            unfinished_backlog.append(None)
            continue

        waiting = 0
        active = 0
        unfinished = 0
        for job_events in jobs.values():
            occurred = [
                event_type
                for event_type, _, upper, _ in job_events
                if upper <= sample_time
            ]
            if "enqueued" not in occurred:
                continue
            has_started = "service_started" in occurred
            has_terminal = any(
                event_type in occurred for event_type in ("service_completed", "processing_failed")
            )
            if not has_started:
                waiting += 1
            if has_started and not has_terminal:
                active += 1
            if not has_terminal:
                unfinished += 1
        waiting_depth.append(waiting)
        active_jobs.append(active)
        unfinished_backlog.append(unfinished)

    return {
        "waiting_depth": waiting_depth,
        "active_jobs": active_jobs,
        "unfinished_backlog": unfinished_backlog,
        "findings": findings,
    }


class EventStreamWriter:
    def __init__(self, output_dir, run_id, buffer_capacity=DEFAULT_EVENT_BUFFER_CAPACITY):
        if (
            isinstance(buffer_capacity, bool)
            or not isinstance(buffer_capacity, int)
            or buffer_capacity < 1
        ):
            raise ValueError("buffer_capacity must be a positive integer")
        self.output_dir = Path(output_dir)
        self.run_id = run_id
        self.buffer_capacity = buffer_capacity
        self.clock_domain_id = f"app:{uuid.uuid4().hex}"
        self._events_path = self.output_dir / "lifecycle-events.jsonl"
        self._metadata_path = self.output_dir / "events_metadata.json"
        self._queue = queue.Queue(maxsize=buffer_capacity)
        self._lock = threading.Lock()
        self._anchor_lock = threading.Lock()
        self._anchor_sequence = 0
        self._last_anchor_actual_monotonic_ns = None
        self._producer_sequences = {}
        self._attempted_events = 0
        self._written_events = 0
        self._dropped_events = 0
        self._queue_high_water_mark = 0
        self._buffered_event_count = 0
        self._overflowed = False
        self._first_overflow_timestamp_utc = None
        self._first_overflow_monotonic_ns = None
        self._writer_error = None
        self._started = False
        self._closing = False
        self._closed = False
        self._thread = threading.Thread(target=self._write_loop, name="queueing-event-writer", daemon=True)

    def start(self):
        with self._lock:
            if self._started:
                raise RuntimeError("event writer can only be started once")
            self._started = True
        self._thread.start()

    def record(
        self,
        event_type,
        job_id=None,
        *,
        enqueue_sequence=None,
        causal_parent_event_id=None,
        worker_id=None,
        monotonic_ns=_UNSET,
        monotonic_bounds=None,
        reason=None,
        occupancy=None,
        timestamp_utc=None,
        event_fields=None,
    ):
        producer_id = f"{threading.current_thread().name}:{threading.get_ident()}"
        if monotonic_ns is _UNSET:
            monotonic_ns = time.monotonic_ns()
        event = {
            "run_id": self.run_id,
            "job_id": job_id,
            "event_id": uuid.uuid4().hex,
            "event_type": event_type,
            "event_schema_version": EVENT_SCHEMA_VERSION,
            "timestamp_utc": timestamp_utc or utc_timestamp(),
            "monotonic_ns": monotonic_ns,
            "clock_domain_id": self.clock_domain_id,
            "producer_id": producer_id,
            "producer_sequence": None,
            "enqueue_sequence": enqueue_sequence,
            "causal_parent_event_id": causal_parent_event_id,
            "worker_id": worker_id,
        }
        if monotonic_bounds is not None:
            event["monotonic_ns_lower"], event["monotonic_ns_upper"] = monotonic_bounds
        if reason is not None:
            event["reason"] = reason
        if occupancy is not None:
            event.update(occupancy)
        if event_fields is not None:
            event.update(event_fields)

        with self._lock:
            self._attempted_events += 1
            if not self._started or self._closing or self._overflowed:
                self._dropped_events += 1
                return event["event_id"]
            sequence = self._producer_sequences.get(producer_id, 0) + 1
            event["producer_sequence"] = sequence
            try:
                self._queue.put_nowait(event)
            except queue.Full:
                self._dropped_events += 1
                self._overflowed = True
                self._first_overflow_timestamp_utc = utc_timestamp()
                self._first_overflow_monotonic_ns = time.monotonic_ns()
                return event["event_id"]
            self._producer_sequences[producer_id] = sequence
            self._buffered_event_count += 1
            self._queue_high_water_mark = max(
                self._queue_high_water_mark,
                self._buffered_event_count,
            )
        return event["event_id"]

    def record_clock_anchor(self, *, anchor_kind, scheduled_monotonic_ns=None):
        with self._anchor_lock:
            monotonic_before_ns = time.monotonic_ns()
            utc_ns = time.time_ns()
            monotonic_after_ns = time.monotonic_ns()
            utc_seconds, utc_fraction_ns = divmod(utc_ns, 1_000_000_000)
            utc_second = datetime.fromtimestamp(utc_seconds, timezone.utc)
            utc_timestamp_value = f"{utc_second:%Y-%m-%dT%H:%M:%S}.{utc_fraction_ns:09d}Z"
            monotonic_clock = time.get_clock_info("monotonic")
            utc_clock = time.get_clock_info("time")
            actual_monotonic_ns = monotonic_before_ns
            if scheduled_monotonic_ns is None:
                scheduled_monotonic_ns = monotonic_before_ns
            anchor_lateness_ns = max(0, actual_monotonic_ns - scheduled_monotonic_ns)
            anchor_interval_ns = (
                None
                if self._last_anchor_actual_monotonic_ns is None
                else actual_monotonic_ns - self._last_anchor_actual_monotonic_ns
            )
            self._last_anchor_actual_monotonic_ns = actual_monotonic_ns
            self._anchor_sequence += 1
            anchor_sequence = self._anchor_sequence
        return self.record(
            "clock_anchor",
            monotonic_ns=None,
            timestamp_utc=utc_timestamp_value,
            monotonic_bounds=(monotonic_before_ns, monotonic_after_ns),
            event_fields={
                "anchor_sequence": anchor_sequence,
                "monotonic_before_ns": monotonic_before_ns,
                "monotonic_after_ns": monotonic_after_ns,
                "anchor_kind": anchor_kind,
                "anchor_scheduled_monotonic_ns": scheduled_monotonic_ns,
                "anchor_actual_monotonic_ns": actual_monotonic_ns,
                "anchor_lateness_ns": anchor_lateness_ns,
                "anchor_interval_ns": anchor_interval_ns,
                "anchor_method_version": 2,
                "anchor_schema_version": 2,
                "clock_source": monotonic_clock.implementation,
                "clock_resolution_seconds": monotonic_clock.resolution,
                "utc_clock_source": utc_clock.implementation,
                "utc_clock_resolution_seconds": utc_clock.resolution,
                "utc_reading_precision_ns": max(1, round(utc_clock.resolution * 1_000_000_000)),
                "utc_precision_assumption": "UTC uncertainty includes the reported wall-clock resolution; absolute UTC accuracy is not independently calibrated",
            },
        )

    def close(self):
        enqueue_sentinel = False
        with self._lock:
            if not self._closing:
                self._closing = True
                enqueue_sentinel = self._started
                if not self._started:
                    self._closed = True
            thread = self._thread
        if enqueue_sentinel:
            self._queue.put(None)
        if self._started:
            thread.join()
        else:
            self._write_metadata()
        return self.metadata()

    def metadata(self):
        with self._lock:
            clock = time.get_clock_info("monotonic")
            utc_clock = time.get_clock_info("time")
            ineligibility_reasons = []
            if self._overflowed:
                ineligibility_reasons.append("event_overflow")
            if self._writer_error:
                ineligibility_reasons.append("event_writer_error")
            if self._dropped_events and not self._overflowed and not self._writer_error:
                ineligibility_reasons.append("event_loss")
            event_data_eligible = not ineligibility_reasons
            return {
                "run_id": self.run_id,
                "event_schema_version": EVENT_SCHEMA_VERSION,
                "clock_domain_id": self.clock_domain_id,
                "clock_source": clock.implementation,
                "clock_resolution_seconds": clock.resolution,
                "clock_monotonic": clock.monotonic,
                "clock_adjustable": clock.adjustable,
                "utc_clock_source": utc_clock.implementation,
                "utc_clock_resolution_seconds": utc_clock.resolution,
                "utc_reading_precision_assumption": "UTC uncertainty includes the reported wall-clock resolution; absolute UTC accuracy is not independently calibrated",
                "cross_process_alignment": "unsupported",
                "queue_capacity": self.buffer_capacity,
                "queue_high_water_mark": self._queue_high_water_mark,
                "event_overflow": self._overflowed,
                "first_overflow_timestamp_utc": self._first_overflow_timestamp_utc,
                "first_overflow_monotonic_ns": self._first_overflow_monotonic_ns,
                "incomplete_prefix": self._overflowed or self._dropped_events > 0,
                "attempted_events": self._attempted_events,
                "written_events": self._written_events,
                "dropped_events": self._dropped_events,
                "event_data_eligible": event_data_eligible,
                "analysis_eligibility": {
                    "primary_queue_reconstruction": event_data_eligible,
                    "nrmse": event_data_eligible,
                },
                "ineligibility_reasons": ineligibility_reasons,
                "writer_error": self._writer_error,
                "writer_closed": self._closed,
            }

    def _write_loop(self):
        stream = None
        try:
            stream = self._events_path.open("x", encoding="utf-8")
        except OSError as error:
            with self._lock:
                self._writer_error = str(error)
        while True:
            event = self._queue.get()
            if event is None:
                self._queue.task_done()
                break
            with self._lock:
                self._buffered_event_count -= 1
            if stream is None:
                with self._lock:
                    self._dropped_events += 1
            else:
                try:
                    stream.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")
                    stream.flush()
                    with self._lock:
                        self._written_events += 1
                except OSError as error:
                    with self._lock:
                        self._writer_error = str(error)
                        self._dropped_events += 1
                    stream.close()
                    stream = None
            self._queue.task_done()
        if stream is not None:
            stream.close()
        with self._lock:
            self._closed = True
        self._write_metadata()

    def _write_metadata(self):
        metadata = self.metadata()
        temporary_path = self._metadata_path.with_suffix(".json.tmp")
        try:
            with temporary_path.open("x", encoding="utf-8") as stream:
                json.dump(metadata, stream, indent=2, sort_keys=True)
                stream.write("\n")
                stream.flush()
            temporary_path.replace(self._metadata_path)
        except OSError as error:
            with self._lock:
                self._writer_error = str(error)
