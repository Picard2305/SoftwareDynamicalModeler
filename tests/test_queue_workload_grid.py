from datetime import datetime, timedelta, timezone

from runs.queue_workload_grid import assess_workload_grid, legacy_queue_comparison

def exchange(sequence, send, receive):
    return {
        "calibration_schema_version": 1, "run_id": "r", "phase": "baseline",
        "exchange_sequence": sequence, "generator_clock_domain_id": "k6:r:test-run",
        "app_clock_domain_id": "app:r", "calibration_method": "sampled_existing_post_round_trip",
        "generator_send_monotonic_ns": send, "generator_receive_monotonic_ns": receive,
        "app_receive_before_monotonic_ns": send + 102,
        "app_receive_after_monotonic_ns": send + 103,
        "app_response_before_monotonic_ns": receive + 97,
        "app_response_after_monotonic_ns": receive + 98,
    }


def test_missing_origin_blocks_all_scored_states():
    report = assess_workload_grid({}, [], [], [], run_id="r", app_clock_domain_id="app:r",
                                  event_stream_complete=True)
    assert report["clock_mapping_status"] == "BLOCKED"
    assert report["queue_reconstruction_eligible"] is False
    assert report["primary_prediction_eligible"] is False
    assert report["scored_samples"] == []
    assert report["prediction_analysis_performed"] is False


def grid_inputs():
    origin = {
        "status": "valid", "run_id": "r", "generator_monotonic_clock_domain_id": "k6:r:test-run",
        "generator_clock_domain_id": "k6:r:unix", "observation_method": "k6 exec.scenario.startTime",
        "origin_interval_unix_ns": [10_000_000_000, 10_000_000_000],
        "origin_observation_wall_bounds_ms": [10000, 10000],
        "origin_observation_monotonic_bounds_ns": [5_000_000_000, 5_000_000_000],
    }
    exchanges = []
    for phase, times in (("calibration_pre", [4_000_000_000 + i * 100 for i in range(3)]),
                         ("baseline", [5_500_000_000 + i * 1_000_000_000 for i in range(90)]),
                         ("calibration_post", [96_000_000_000 + i * 100 for i in range(3)])):
        for sequence, send in enumerate(times):
            record = exchange(sequence, send, send + 20)
            record["phase"] = phase
            if phase != "baseline":
                record["calibration_method"] = "dedicated_boundary_probe_round_trip"
            exchanges.append(record)
    epoch = datetime(2026, 1, 1, tzinfo=timezone.utc)
    anchors = [{"run_id": "r", "clock_domain_id": "app:r", "anchor_sequence": i + 1,
                "anchor_kind": "startup" if i == 0 else "shutdown" if i == 94 else "periodic",
                "monotonic_before_ns": (3 + i) * 1_000_000_000,
                "monotonic_after_ns": (3 + i) * 1_000_000_000 + 1,
                "utc_reading_precision_ns": 1000,
                "timestamp_utc": (epoch + timedelta(seconds=i)).isoformat()}
               for i in range(95)]
    return origin, exchanges, anchors


def test_full_grid_separates_initial_state_from_scored_samples():
    origin, exchanges, anchors = grid_inputs()
    report = assess_workload_grid(origin, exchanges, [], anchors, run_id="r",
                                  app_clock_domain_id="app:r", event_stream_complete=True)
    assert report["initial_state"]["grid_index"] == 0
    assert [sample["grid_index"] for sample in report["scored_samples"]] == list(range(1, 91))
    assert report["queue_reconstruction_eligible"] is True
    assert report["primary_prediction_eligible"] is False
    missing_middle = [item for item in exchanges if item["phase"] != "baseline"]
    blocked = assess_workload_grid(origin, missing_middle, [], anchors, run_id="r",
                                 app_clock_domain_id="app:r", event_stream_complete=True)
    assert blocked["clock_mapping_status"] == "BLOCKED"
    assert any(item["code"] == "calibration_coverage_gap" for item in blocked["findings"])


def test_transition_overlap_makes_required_sample_ineligible():
    origin, exchanges, anchors = grid_inputs()
    event = {
        "run_id": "r", "event_id": "e", "job_id": "job", "event_type": "enqueued",
        "event_schema_version": 1, "timestamp_utc": "2026-01-01T00:00:00Z",
        "clock_domain_id": "app:r", "producer_id": "producer", "producer_sequence": 1,
        "monotonic_ns": None, "monotonic_ns_lower": 5_999_500_100,
        "monotonic_ns_upper": 6_000_500_100, "enqueue_sequence": 1,
        "causal_parent_event_id": None, "worker_id": None,
    }
    report = assess_workload_grid(origin, exchanges, [event], anchors, run_id="r",
                                  app_clock_domain_id="app:r", event_stream_complete=True)
    assert report["clock_mapping_status"] == "mapped"
    assert report["scored_samples"][0]["ambiguous"] is True
    assert report["scored_samples"][0]["waiting_depth"] is None
    assert report["queue_reconstruction_eligible"] is False
    assert report["primary_prediction_eligible"] is False


def test_incomplete_stream_does_not_inherit_mapping_eligibility():
    origin, exchanges, anchors = grid_inputs()
    report = assess_workload_grid(origin, exchanges, [], anchors, run_id="r",
                                  app_clock_domain_id="app:r", event_stream_complete=False)
    assert report["clock_mapping_status"] == "mapped"
    assert report["event_stream_completeness"] == "incomplete"
    assert report["queue_reconstruction_eligible"] is False
    assert report["primary_prediction_eligible"] is False


def test_short_app_horizon_blocks_grid():
    origin, exchanges, anchors = grid_inputs()
    anchors = anchors[:87]
    anchors[-1]["anchor_kind"] = "shutdown"
    report = assess_workload_grid(origin, exchanges, [], anchors, run_id="r",
                                  app_clock_domain_id="app:r", event_stream_complete=True)
    assert report["clock_mapping_status"] == "BLOCKED"
    assert report["scored_samples"] == []
    assert any(item["code"] == "incomplete_app_observation_horizon" for item in report["findings"])


def test_missing_app_anchor_blocks_even_with_matching_endpoints():
    origin, exchanges, anchors = grid_inputs()
    del anchors[40]
    report = assess_workload_grid(origin, exchanges, [], anchors, run_id="r",
                                  app_clock_domain_id="app:r", event_stream_complete=True)
    assert report["clock_mapping_status"] == "BLOCKED"
    assert any(item["code"] == "invalid_app_anchor_coverage" for item in report["findings"])


def test_app_anchor_from_another_run_blocks_mapping():
    origin, exchanges, anchors = grid_inputs()
    anchors[40]["run_id"] = "other"
    report = assess_workload_grid(origin, exchanges, [], anchors, run_id="r",
                                  app_clock_domain_id="app:r", event_stream_complete=True)
    assert report["clock_mapping_status"] == "BLOCKED"
    assert report["queue_reconstruction_eligible"] is False


def test_lifecycle_states_are_reconstructed_on_mapped_grid():
    origin, exchanges, anchors = grid_inputs()
    events = []
    for index, (kind, instant, parent) in enumerate((
        ("enqueued", 6_200_000_000, None),
        ("service_started", 7_200_000_000, "e0"),
        ("service_completed", 8_200_000_000, "e1"),
    )):
        events.append({"run_id": "r", "event_id": f"e{index}", "job_id": "job",
                       "event_type": kind, "event_schema_version": 1,
                       "timestamp_utc": "2026-01-01T00:00:00Z", "clock_domain_id": "app:r",
                       "producer_id": "producer", "producer_sequence": index + 1,
                       "monotonic_ns": instant, "enqueue_sequence": 1,
                       "causal_parent_event_id": parent, "worker_id": None})
    report = assess_workload_grid(origin, exchanges, events, anchors, run_id="r",
                                  app_clock_domain_id="app:r", event_stream_complete=True)
    assert report["queue_reconstruction_eligible"] is True
    samples = report["scored_samples"]
    assert [(s["waiting_depth"], s["active_jobs"], s["unfinished_backlog"])
            for s in samples[:4]] == [(0, 0, 0), (1, 0, 1), (0, 1, 1), (0, 0, 0)]
    events[0]["run_id"] = "other"
    blocked = assess_workload_grid(origin, exchanges, events, anchors, run_id="r",
                                   app_clock_domain_id="app:r", event_stream_complete=True)
    assert blocked["clock_mapping_status"] == "BLOCKED"


def test_legacy_comparison_uses_earliest_submission_and_inferred_start(tmp_path):
    jobs = tmp_path / "jobs.csv"
    jobs.write_text(
        "submitted_at,accepted_at_utc,completed_at_utc\n"
        "2026-01-01T00:00:00Z,2026-01-01T00:00:00Z,2026-01-01T00:00:03Z\n"
        "2026-01-01T00:00:01Z,2026-01-01T00:00:01Z,2026-01-01T00:00:04Z\n",
        encoding="utf-8",
    )
    result = legacy_queue_comparison(jobs)
    assert result["status"] == "comparison_only"
    assert result["eligibility_effect"] == "none"
    assert result["waiting_depth_by_second"][:5] == [0, 1, 1, 0, 0]
