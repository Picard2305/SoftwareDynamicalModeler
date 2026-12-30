import json
from pathlib import Path
import subprocess
import sys

import pytest


MS = 1_000_000
START = 1_800_000_000_000_000_000


def fixture(count=2, minimum=2, threshold=50):
    rule = {
        "workload": "queue_report", "version": 1, "window_ms": 100,
        "deadline_ms": 100, "lateness_ms": 100, "minimum_admissions": minimum,
        "minimum_coverage_percent": 100, "success_percent": threshold,
        "scenarios": [{"name": "fixture", "count": count}],
    }
    end = START + 100 * MS
    ids = [f"fixture-{index:04d}" for index in range(count)]
    latest = START + 100 * MS if count else end
    cutoff = max(end, latest) + 100 * MS

    def event(kind, timestamp, **fields):
        return {
            "kind": kind, "scenario": "fixture", "event_ns": timestamp,
            "observed_ns": timestamp, "received_ns": timestamp, **fields,
        }

    records = [event("queue_window", end, start_ns=START, end_ns=end, ids=ids)]
    records.extend(event("queue_accept", START, operation_id=key) for key in ids)
    return rule, records, ids, latest, cutoff, event


def calculate(rule, records, as_of):
    from pilot.evaluate import calculate

    return calculate(rule, records, as_of_ns=as_of)[0]


def coverage(event, timestamp, inventory):
    return event("queue_coverage", timestamp, through_ns=timestamp, transitions=inventory)


def test_deadline_and_threshold_boundaries():
    rule, records, ids, due, cutoff, event = fixture()
    records += [
        event("queue_terminal", due, operation_id=ids[0], sequence=1, outcome="success"),
        event("queue_terminal", due + 1, operation_id=ids[1], sequence=1, outcome="success"),
        coverage(event, due + 1, {key: [1] for key in ids}),
    ]
    result = calculate(rule, records, cutoff)
    assert (result["verdict"], result["eligible"], result["success"], result["late"]) == ("pass", 2, 1, 1)
    assert result["cutoff_unix_ns"] == cutoff


def test_cohort_identity_and_boundaries():
    rule, records, ids, due, cutoff, event = fixture()
    records += [records[1], coverage(event, due, {key: [] for key in ids})]
    assert calculate(rule, records, cutoff)["eligible"] == 2
    records[2] = event("queue_accept", START + 100 * MS, operation_id=ids[1])
    assert calculate(rule, records, cutoff + 100 * MS)["verdict"] == "insufficient_evidence"


def test_verified_missing_completion():
    rule, records, ids, due, cutoff, event = fixture()
    records += [
        event("queue_terminal", due, operation_id=ids[0], sequence=1, outcome="dead_letter"),
        coverage(event, due, {ids[0]: [1], ids[1]: []}),
    ]
    result = calculate(rule, records, cutoff)
    assert (result["verdict"], result["terminal_failure"], result["missing"]) == ("fail", 1, 1)
    assert result["coverage_percent"] == 100


def test_unknown_and_conflicting_coverage():
    rule, records, ids, due, cutoff, event = fixture()
    proof = coverage(event, due, {key: [1] for key in ids})
    terminal = event("queue_terminal", due, operation_id=ids[0], sequence=1, outcome="success")
    for invalid in (
        records + [terminal],
        records + [terminal, proof],
        records + [terminal, {**terminal, "outcome": "dead_letter"}, proof],
    ):
        assert calculate(rule, invalid, cutoff)["verdict"] == "insufficient_evidence"


@pytest.mark.parametrize(("count", "expected"), [(0, "no_eligible_work"), (1, "insufficient_evidence")])
def test_empty_and_sparse_cohorts(count, expected):
    rule, records, ids, due, cutoff, event = fixture(count=count)
    records += [coverage(event, due, {key: [] for key in ids})]
    assert calculate(rule, records, cutoff)["verdict"] == expected


def test_cutoff_and_provisional_result():
    rule, records, ids, due, cutoff, event = fixture()
    records += [
        {**event("queue_terminal", due, operation_id=ids[0], sequence=1, outcome="success"),
         "received_ns": cutoff},
        coverage(event, due, {ids[0]: [1], ids[1]: []}),
    ]
    provisional = calculate(rule, records, cutoff - 1)
    assert provisional["finality"] == "provisional"
    assert provisional["verdict"] == "insufficient_evidence"
    assert calculate(rule, records, cutoff)["verdict"] == "pass"
    records[-2]["received_ns"] += 1
    assert calculate(rule, records, cutoff + 1)["verdict"] == "insufficient_evidence"


def test_replay_order_duplicates_and_late_receipts():
    rule, records, ids, due, cutoff, event = fixture()
    terminal = event("queue_terminal", due, operation_id=ids[0], sequence=1, outcome="success")
    records += [terminal, coverage(event, due, {ids[0]: [1], ids[1]: []})]
    expected = calculate(rule, records, cutoff)
    replayed = list(reversed(records)) + records + [{**terminal, "received_ns": cutoff + 1}]
    assert calculate(rule, replayed, cutoff + 1) == expected


def test_late_conflicting_evidence_cannot_reopen_a_final_cohort():
    rule, records, ids, due, cutoff, event = fixture()
    records += [coverage(event, due, {key: [] for key in ids})]
    expected = calculate(rule, records, cutoff)
    records += [
        {**event("queue_accept", START + 1, operation_id=ids[0]), "received_ns": cutoff + 1},
        {**event("queue_window", due, start_ns=START, end_ns=due, ids=[]),
         "received_ns": cutoff + 1},
    ]
    assert calculate(rule, records, cutoff + 1) == expected


def test_malformed_terminal_and_checkpoint_are_insufficient():
    rule, records, ids, due, cutoff, event = fixture()
    valid = coverage(event, due, {key: [] for key in ids})
    for invalid in (
        [event("queue_terminal", due, operation_id=ids[0], outcome="success"), valid],
        [{**valid, "transitions": []}],
        [coverage(event, due, {ids[0]: [True], ids[1]: []})],
    ):
        result = calculate(rule, records + invalid, cutoff)
        assert result["verdict"] == "insufficient_evidence"
        assert "invalid queue evidence fields" in result["quality"]


def test_synchronous_capture_regression():
    directory = Path("captures/pilot-collector-5000ms")
    result = subprocess.run(
        [sys.executable, "-B", "-m", "pilot.evaluate", "replay", str(directory)],
        capture_output=True, text=True, check=True,
    )
    assert all(json.loads(result.stdout).values())
