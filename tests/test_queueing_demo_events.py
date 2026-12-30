import json
import threading
from pathlib import Path

from experiments.queueing_demo.events import (
    EventStreamWriter,
    clock_offset_interval,
    compare_clock_intervals,
    reconstruct_queue_occupancy,
    validate_event_stream,
)


def _event(event_id, event_type, job_id, monotonic_ns=None, **values):
    return {
        "run_id": "run-events",
        "job_id": job_id,
        "event_id": event_id,
        "event_type": event_type,
        "event_schema_version": 1,
        "timestamp_utc": "2026-10-01T12:00:00Z",
        "monotonic_ns": monotonic_ns,
        "clock_domain_id": "app-clock",
        "producer_id": "app-worker-1",
        "producer_sequence": 1,
        "enqueue_sequence": None,
        "causal_parent_event_id": None,
        "worker_id": None,
        **values,
    }


def test_event_stream_validation_reports_duplicate_ids_sequence_gaps_and_invalid_lifecycle():
    events = [
        _event("same-id", "service_started", "job-a", 20, producer_sequence=1),
        _event("same-id", "service_completed", "job-a", 30, producer_sequence=3),
    ]

    findings = validate_event_stream(events)

    assert {finding["code"] for finding in findings} >= {
        "duplicate_event_id",
        "producer_sequence_gap",
        "invalid_lifecycle_transition",
    }


def test_event_stream_validation_reports_missing_producer_sequence():
    event = _event("event-a", "offered", "job-a", 10)
    event["producer_sequence"] = None

    findings = validate_event_stream([event])

    assert any(finding["code"] == "invalid_producer_sequence" for finding in findings)


def test_clock_offset_interval_contains_known_synthetic_offset():
    interval = clock_offset_interval(
        app_transition_lower_ns=1_000_000_100,
        app_transition_upper_ns=1_000_000_200,
        generator_before_ns=100,
        generator_after_ns=300,
    )

    assert interval == {"lower_ns": 999_999_800, "upper_ns": 1_000_000_100}


def test_overlapping_clock_intervals_are_not_ordered():
    assert compare_clock_intervals((100, 200), (150, 250)) == "overlap"
    assert compare_clock_intervals((100, 200), (200, 300)) == "overlap"
    assert compare_clock_intervals((100, 150), (200, 250)) == "before"
    assert compare_clock_intervals((300, 350), (200, 250)) == "after"


def test_queue_reconstruction_excludes_service_from_waiting_and_includes_unfinished():
    events = [
        _event(
            "enqueue-a",
            "enqueued",
            "job-a",
            None,
            monotonic_ns_lower=10,
            monotonic_ns_upper=10,
            enqueue_sequence=1,
        ),
        _event(
            "start-a",
            "service_started",
            "job-a",
            20,
            enqueue_sequence=1,
            causal_parent_event_id="enqueue-a",
        ),
        _event(
            "enqueue-b",
            "enqueued",
            "job-b",
            None,
            monotonic_ns_lower=15,
            monotonic_ns_upper=15,
            enqueue_sequence=2,
        ),
        _event(
            "complete-a",
            "service_completed",
            "job-a",
            30,
            enqueue_sequence=1,
            causal_parent_event_id="start-a",
        ),
        _event(
            "start-b",
            "service_started",
            "job-b",
            30,
            enqueue_sequence=2,
            causal_parent_event_id="enqueue-b",
        ),
    ]

    states = reconstruct_queue_occupancy(events, [10, 20, 30, 40])

    assert states["waiting_depth"] == [1, 1, 0, 0]
    assert states["active_jobs"] == [0, 1, 1, 1]
    assert states["unfinished_backlog"] == [1, 2, 1, 1]
    assert states["findings"] == []


def test_uncertain_transition_crossing_sample_time_is_reported_as_ambiguous():
    events = [
        _event(
            "enqueue-a",
            "enqueued",
            "job-a",
            None,
            monotonic_ns_lower=19,
            monotonic_ns_upper=21,
            enqueue_sequence=1,
        ),
    ]

    states = reconstruct_queue_occupancy(events, [20])

    assert states["waiting_depth"] == [None]
    assert any(
        finding["code"] == "ambiguous_event_time_at_sample"
        for finding in states["findings"]
    )


def test_uncertain_transition_ending_at_sample_time_is_reported_as_ambiguous():
    events = [
        _event(
            "enqueue-a",
            "enqueued",
            "job-a",
            None,
            monotonic_ns_lower=18,
            monotonic_ns_upper=20,
            enqueue_sequence=1,
        ),
    ]

    states = reconstruct_queue_occupancy(events, [20])

    assert states["waiting_depth"] == [None]
    assert any(
        finding["code"] == "ambiguous_event_time_at_sample"
        for finding in states["findings"]
    )


def test_reconstruction_does_not_infer_occupancy_from_invalid_equal_time_causality():
    events = [
        _event("enqueue-a", "enqueued", "job-a", 10, enqueue_sequence=1),
        _event("start-a", "service_started", "job-a", 10, enqueue_sequence=1),
    ]

    states = reconstruct_queue_occupancy(events, [10])

    assert states["waiting_depth"] == [None]
    assert states["active_jobs"] == [None]
    assert any(
        finding["code"] == "invalid_causal_parent"
        for finding in states["findings"]
    )


def test_event_writer_latches_bounded_overflow_and_marks_stream_ineligible(tmp_path, monkeypatch):
    original_open = Path.open
    writer_blocked = threading.Event()
    second_write_started = threading.Event()
    release_writer = threading.Event()

    class BlockingStream:
        def __init__(self, stream):
            self.stream = stream
            self.write_count = 0

        def write(self, value):
            self.write_count += 1
            if self.write_count == 1:
                writer_blocked.set()
                assert release_writer.wait(2)
            elif self.write_count == 2:
                second_write_started.set()
            return self.stream.write(value)

        def flush(self):
            return self.stream.flush()

        def close(self):
            return self.stream.close()

    def block_event_stream(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        if path.name == "lifecycle-events.jsonl" and args and args[0] == "x":
            return BlockingStream(stream)
        return stream

    monkeypatch.setattr(Path, "open", block_event_stream)
    writer = EventStreamWriter(tmp_path, "run-events", buffer_capacity=1)
    writer.start()
    writer.record("offered", "job-a")
    assert writer_blocked.wait(2)
    writer.record("offered", "job-b")
    writer.record("offered", "job-c")
    release_writer.set()
    assert second_write_started.wait(2)
    writer.record("offered", "job-d")

    metadata = writer.close()
    events = [
        json.loads(line)
        for line in (tmp_path / "lifecycle-events.jsonl").read_text(encoding="utf-8").splitlines()
    ]

    assert [event["job_id"] for event in events] == ["job-a", "job-b"]
    assert metadata["event_overflow"] is True
    assert metadata["dropped_events"] == 2
    assert metadata["attempted_events"] == 4
    assert metadata["queue_capacity"] == 1
    assert metadata["queue_high_water_mark"] == 1
    assert metadata["first_overflow_timestamp_utc"]
    assert metadata["first_overflow_monotonic_ns"] > 0
    assert metadata["event_data_eligible"] is False
    assert metadata["analysis_eligibility"] == {
        "primary_queue_reconstruction": False,
        "nrmse": False,
    }
    assert "event_overflow" in metadata["ineligibility_reasons"]


def test_event_writer_reports_lost_events_after_storage_failure(tmp_path, monkeypatch):
    original_open = Path.open

    def fail_event_stream(path, *args, **kwargs):
        if path.name == "lifecycle-events.jsonl":
            raise OSError("simulated event storage failure")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_event_stream)
    writer = EventStreamWriter(tmp_path, "run-events")
    writer.start()
    writer.record("offered", "job-a")

    metadata = writer.close()

    assert metadata["writer_error"]
    assert metadata["written_events"] == 0
    assert metadata["dropped_events"] == 1


def test_event_schema_validation_rejects_naive_utc_and_missing_clock_domain():
    event = _event("event-a", "enqueued", "job-a", None)
    event["timestamp_utc"] = "2026-10-01T12:00:00"
    event["clock_domain_id"] = ""

    findings = validate_event_stream([event])

    assert {finding["code"] for finding in findings} >= {
        "invalid_utc_timestamp",
        "missing_required_field",
    }


def _clock_anchor(sequence, monotonic_ns, utc_ns, precision_ns=0):
    from datetime import datetime, timezone

    utc_seconds, fractional_ns = divmod(utc_ns, 1_000_000_000)
    utc_second = datetime.fromtimestamp(utc_seconds, timezone.utc)
    timestamp = f"{utc_second:%Y-%m-%dT%H:%M:%S}.{fractional_ns:09d}Z"
    return {
        "run_id": "run-clock",
        "clock_domain_id": "app-clock",
        "event_type": "clock_anchor",
        "anchor_sequence": sequence,
        "anchor_method_version": 1,
        "monotonic_before_ns": monotonic_ns,
        "timestamp_utc": timestamp,
        "monotonic_after_ns": monotonic_ns,
        "utc_reading_precision_ns": precision_ns,
        "clock_source": "synthetic",
        "clock_resolution_seconds": 1e-9,
    }


def test_clock_anchor_offset_bounds_include_capture_and_utc_precision():
    from experiments.queueing_demo.events import clock_anchor_offset_interval

    anchor = _clock_anchor(1, 100, 10_000, precision_ns=1_000)
    anchor["monotonic_after_ns"] = 200

    offset = clock_anchor_offset_interval(anchor)

    assert offset["lower_ns"] == 8_800
    assert offset["upper_ns"] == 10_900


def test_clock_anchor_without_utc_precision_is_rejected():
    import pytest

    from experiments.queueing_demo.events import clock_anchor_offset_interval

    anchor = _clock_anchor(1, 100, 10_000)
    del anchor["utc_reading_precision_ns"]

    with pytest.raises(ValueError, match="UTC precision"):
        clock_anchor_offset_interval(anchor)


def test_monotonic_event_maps_to_interval_containing_smooth_offset_drift():
    from experiments.queueing_demo.events import map_monotonic_interval_to_utc

    anchors = [
        _clock_anchor(1, 1_000, 10_000),
        _clock_anchor(2, 2_000, 11_050),
    ]

    mapped = map_monotonic_interval_to_utc(1_500, 1_501, anchors, 2_000)

    assert mapped["status"] == "mapped"
    assert mapped["utc_lower_ns"] == 10_500
    assert mapped["utc_upper_ns"] == 10_551


def test_forward_offset_change_is_reported_as_suspected_mapping_discontinuity():
    from experiments.queueing_demo.events import map_monotonic_interval_to_utc

    anchors = [
        _clock_anchor(1, 1_000, 10_000),
        _clock_anchor(2, 2_000, 1_012_000),
    ]

    mapped = map_monotonic_interval_to_utc(1_500, 1_501, anchors, 2_000)

    assert mapped["status"] == "suspected_mapping_discontinuity"
    assert any(
        finding["code"] == "suspected_mapping_discontinuity"
        for finding in mapped["findings"]
    )
    assert "clock_step" not in {finding["code"] for finding in mapped["findings"]}


def test_utc_regression_invalidates_its_monotonic_mapping_segment():
    from experiments.queueing_demo.events import map_monotonic_interval_to_utc

    anchors = [
        _clock_anchor(1, 1_000, 10_000),
        _clock_anchor(2, 2_000, 9_000),
    ]

    mapped = map_monotonic_interval_to_utc(1_500, 1_501, anchors, 2_000)

    assert mapped["status"] == "utc_regression"
    assert mapped["utc_lower_ns"] is None
    assert mapped["utc_upper_ns"] is None
    assert mapped["affected_monotonic_interval_ns"] == [1_000, 2_000]


def test_missing_anchor_sequence_produces_a_mapping_gap():
    from experiments.queueing_demo.events import map_monotonic_interval_to_utc

    anchors = [
        _clock_anchor(1, 1_000, 10_000),
        _clock_anchor(3, 2_000, 11_000),
    ]

    mapped = map_monotonic_interval_to_utc(1_500, 1_501, anchors, 2_000)

    assert mapped["status"] == "mapping_gap"
    assert mapped["utc_lower_ns"] is None


def test_anchors_from_different_clock_domains_are_not_combined():
    from experiments.queueing_demo.events import map_monotonic_interval_to_utc

    anchors = [
        _clock_anchor(1, 1_000, 10_000),
        _clock_anchor(2, 2_000, 11_000),
    ]
    anchors[1]["clock_domain_id"] = "different-clock"

    mapped = map_monotonic_interval_to_utc(1_500, 1_501, anchors, 2_000)

    assert mapped["status"] == "invalid_anchor_domain"
    assert mapped["utc_lower_ns"] is None
    assert any(finding["code"] == "invalid_anchor_domain" for finding in mapped["findings"])


def test_anchor_interval_at_approved_1_1_second_limit_remains_mappable():
    from experiments.queueing_demo.events import map_monotonic_interval_to_utc

    anchors = [
        _clock_anchor(1, 0, 10_000),
        _clock_anchor(2, 1_100_000_000, 1_100_010_000),
    ]

    mapped = map_monotonic_interval_to_utc(
        500_000_000,
        500_000_001,
        anchors,
        max_anchor_interval_ns=1_100_000_000,
    )

    assert mapped["status"] == "mapped"
    assert mapped["utc_lower_ns"] is not None
    assert mapped["utc_upper_ns"] is not None


def test_anchor_interval_over_approved_1_1_second_limit_is_a_mapping_gap():
    from experiments.queueing_demo.events import map_monotonic_interval_to_utc

    anchors = [
        _clock_anchor(1, 0, 10_000),
        _clock_anchor(2, 1_100_000_001, 1_100_010_001),
    ]

    mapped = map_monotonic_interval_to_utc(
        500_000_000,
        500_000_001,
        anchors,
        max_anchor_interval_ns=1_100_000_000,
    )

    assert mapped["status"] == "mapping_gap"
    assert mapped["utc_lower_ns"] is None
    assert mapped["utc_upper_ns"] is None


def test_utc_grid_assessment_marks_overlapping_event_interval_ambiguous():
    from experiments.queueing_demo.events import assess_utc_grid_reconstruction

    anchors = [
        _clock_anchor(1, 0, 0),
        _clock_anchor(2, 2_000_000_000, 2_000_000_000),
    ]
    events = [
        _event(
            "enqueue-a",
            "enqueued",
            "job-a",
            None,
            monotonic_ns_lower=999_999_999,
            monotonic_ns_upper=1_000_000_001,
            enqueue_sequence=1,
        ),
    ]

    assessment = assess_utc_grid_reconstruction(
        events,
        anchors,
        [1_000_000_000],
        max_anchor_interval_ns=2_000_000_000,
        event_stream_complete=True,
        primary_analysis_checks_pass=True,
    )

    assert assessment["event_stream_completeness"] == "complete"
    assert assessment["waiting_depth"] == [None]
    assert assessment["ambiguous_grid_samples"] == [0]
    assert assessment["queue_reconstruction_eligible"] is False
    assert assessment["primary_prediction_eligible"] is False


def test_utc_grid_assessment_keeps_nonoverlapping_queue_state_and_separate_eligibility():
    from experiments.queueing_demo.events import assess_utc_grid_reconstruction

    anchors = [
        _clock_anchor(1, 0, 0),
        _clock_anchor(2, 2_000_000_000, 2_000_000_000),
    ]
    events = [
        _event(
            "enqueue-a",
            "enqueued",
            "job-a",
            None,
            monotonic_ns_lower=500_000_000,
            monotonic_ns_upper=500_000_001,
            enqueue_sequence=1,
        ),
    ]

    assessment = assess_utc_grid_reconstruction(
        events,
        anchors,
        [1_000_000_000],
        max_anchor_interval_ns=2_000_000_000,
        event_stream_complete=True,
        primary_analysis_checks_pass=False,
    )

    assert assessment["waiting_depth"] == [1]
    assert assessment["ambiguous_grid_samples"] == []
    assert assessment["queue_reconstruction_eligible"] is True
    assert assessment["primary_prediction_eligible"] is False


def test_utc_grid_sample_outside_anchor_coverage_is_ineligible():
    from experiments.queueing_demo.events import assess_utc_grid_reconstruction

    anchors = [
        _clock_anchor(1, 0, 0),
        _clock_anchor(2, 2_000_000_000, 2_000_000_000),
    ]

    assessment = assess_utc_grid_reconstruction(
        [],
        anchors,
        [3_000_000_000],
        max_anchor_interval_ns=2_000_000_000,
        event_stream_complete=True,
        primary_analysis_checks_pass=False,
    )

    assert assessment["event_stream_completeness"] == "complete"
    assert assessment["clock_mapping_status"] == "mapping_gap"
    assert assessment["ambiguous_grid_samples"] == [0]
    assert assessment["queue_reconstruction_eligible"] is False


def test_mapping_gap_does_not_change_event_completeness_and_step_reversal_is_not_ruled_out():
    from experiments.queueing_demo.events import assess_utc_grid_reconstruction

    anchors = [
        _clock_anchor(1, 0, 0),
        _clock_anchor(2, 3_000_000_000, 3_000_000_000),
    ]
    events = [
        _event(
            "enqueue-a",
            "enqueued",
            "job-a",
            None,
            monotonic_ns_lower=1_500_000_000,
            monotonic_ns_upper=1_500_000_001,
            enqueue_sequence=1,
        ),
    ]

    assessment = assess_utc_grid_reconstruction(
        events,
        anchors,
        [1_500_000_000],
        max_anchor_interval_ns=1_000_000_000,
        event_stream_complete=True,
        primary_analysis_checks_pass=True,
    )

    assert assessment["event_stream_completeness"] == "complete"
    assert assessment["clock_mapping_status"] == "mapping_gap"
    assert assessment["queue_reconstruction_eligible"] is False
    assert assessment["primary_prediction_eligible"] is False
    assert assessment["unobserved_step_reversal_ruled_out"] is False
