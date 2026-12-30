import json

from runs.queue_service_time_profile_events import write_generator_events


def test_missing_origin_is_blocked_without_substitution(tmp_path):
    metrics = tmp_path / "metrics.json"
    metrics.write_text("", encoding="utf-8")
    (tmp_path / "k6-summary.json").write_text(
        json.dumps({"run_id": "r", "profile": "original", "phases": [
            {"name": "baseline", "start_seconds": 0}
        ]}), encoding="utf-8"
    )
    write_generator_events(metrics, tmp_path / "events.jsonl", "r")
    origin = json.loads((tmp_path / "workload-origin.json").read_text(encoding="utf-8"))
    assert origin["status"] == "BLOCKED"
    assert origin["origin_unix_ms"] is None
    assert any(f["code"] == "phase_zero_origin_missing" for f in origin["validation_findings"])


def test_runtime_clock_exchange_preserves_both_clock_domains(tmp_path):
    tags = {
        "run_id": "r", "phase": "baseline", "exchange_sequence": "0",
        "generator_clock_domain_id": "k6:r:test-run", "app_clock_domain_id": "app:r",
        "generator_send_monotonic_ns": "10", "generator_receive_monotonic_ns": "40",
        "app_receive_before_monotonic_ns": "20", "app_receive_after_monotonic_ns": "21",
        "app_response_before_monotonic_ns": "30", "app_response_after_monotonic_ns": "31",
        "calibration_method": "sampled_existing_post_round_trip",
    }
    metrics = tmp_path / "metrics.json"
    metrics.write_text(json.dumps({"type": "Point", "metric": "runtime_clock_exchange",
                                   "data": {"value": 1, "tags": tags}}) + "\n", encoding="utf-8")
    write_generator_events(metrics, tmp_path / "events.jsonl", "r")
    exchange = json.loads((tmp_path / "runtime-clock-exchanges.jsonl").read_text(encoding="utf-8"))
    assert exchange["generator_send_monotonic_ns"] == 10
    assert exchange["app_response_after_monotonic_ns"] == 31
    assert exchange["app_clock_domain_id"] == "app:r"
