from runs.queue_runtime_calibration import assess_runtime_exchanges, map_generator_interval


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


def test_exchange_offset_bounds_preserve_round_trip_uncertainty():
    result = assess_runtime_exchanges([exchange(0, 1000, 1020)], run_id="r", app_clock_domain_id="app:r")
    assert result["intervals"][0]["app_minus_generator_ns"] == [97, 103]
    assert result["intervals"][0]["uncertainty_ns"] == 6


def test_invalid_domains_and_causality_fail_closed():
    record = exchange(0, 1000, 1020)
    record["app_clock_domain_id"] = "other"
    result = assess_runtime_exchanges([record], run_id="r", app_clock_domain_id="app:r")
    assert result["status"] == "BLOCKED"
    assert result["intervals"] == []
    record = exchange(0, 1000, 1020)
    record["generator_receive_monotonic_ns"] = 999
    assert assess_runtime_exchanges([record], run_id="r", app_clock_domain_id="app:r")["status"] == "BLOCKED"


def test_mapping_requires_bracketing_and_preserves_offset_envelope():
    result = assess_runtime_exchanges(
        [exchange(0, 1000, 1020), exchange(1, 2000, 2020)],
        run_id="r", app_clock_domain_id="app:r",
    )
    mapped = map_generator_interval(1500, 1510, result)
    assert mapped["app_interval_ns"] == [1597, 1613]
    assert map_generator_interval(900, 910, result)["status"] == "BLOCKED"
    assert map_generator_interval(1500, 1510, {**result, "status": "BLOCKED"})["status"] == "BLOCKED"


def test_mapping_blocks_one_second_uncertainty_and_duplicate_exchanges():
    records = [exchange(0, 1000, 1020), exchange(1, 2_000_000_000, 2_000_000_020)]
    result = assess_runtime_exchanges(records, run_id="r", app_clock_domain_id="app:r")
    assert map_generator_interval(2000, 1_000_002_000, result)["status"] == "BLOCKED"
    duplicate = assess_runtime_exchanges([records[0], records[0]], run_id="r",
                                         app_clock_domain_id="app:r")
    assert duplicate["status"] == "BLOCKED"
