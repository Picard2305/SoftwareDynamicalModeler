"""Validate, evaluate, replay and audit a frozen report pilot capture."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from pilot.telemetry import read_capture


VERSION = 1
MS = 1_000_000
OUTCOMES = {"success", "error", "timeout"}


def load_rule(path):
    return validate_rule(json.loads(path.read_text(encoding="utf-8")))


def validate_rule(rule):
    if rule.get("workload") == "queue_report":
        from pilot.queue_evaluate import validate_rule

        return validate_rule(rule)
    if rule["version"] != 1 or rule["minimum_coverage_percent"] != 100:
        raise ValueError("Unsupported pilot contract")
    for key in ("window_ms", "lateness_ms", "minimum_admissions", "p95_ms", "deadline_ms"):
        if type(rule[key]) is not int or rule[key] <= 0:
            raise ValueError(f"Invalid {key}")
    if type(rule["success_percent"]) is not int or not 0 < rule["success_percent"] <= 100:
        raise ValueError("Invalid success threshold")
    lateness_ms = rule["lateness_ms"]
    names = set()
    for scenario in rule["scenarios"]:
        name = scenario["name"]
        count = scenario["count"]
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name in names:
            raise ValueError(f"Invalid or duplicate scenario name {name!r}")
        if type(count) is not int or not rule["minimum_admissions"] <= count <= 9999:
            raise ValueError(f"Invalid request count for {name}")
        for key in ("error_range", "drop_range"):
            if key in scenario:
                first, stop = scenario[key]
                if type(first) is not int or type(stop) is not int or not 0 <= first < stop <= count:
                    raise ValueError(f"Invalid {key} for {name}")
        deadline = scenario.get("deadline_ms", rule["deadline_ms"])
        delay = scenario.get("delay_ms", 0)
        if (
            type(deadline) is not int or not 0 < deadline < lateness_ms
            or type(delay) is not int or not 0 <= delay < lateness_ms
        ):
            raise ValueError(f"Invalid deadline, delay or finality allowance for {name}")
        names.add(name)
    if not names:
        raise ValueError("No scenarios configured")
    return rule


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def percentile_ns(values, percent):
    ordered = sorted(values)
    return ordered[(percent * len(ordered) + 99) // 100 - 1] if ordered else None


def milliseconds(value):
    return round(value / MS, 3) if value is not None else None


def collect_unique(events, kind, reasons):
    groups = defaultdict(list)
    for event in events:
        if event["kind"] == kind:
            groups[event["request_id"]].append(event)
    unique = {}
    for request_id, group in groups.items():
        if len(group) == 1:
            unique[request_id] = group[0]
        else:
            reasons.add(f"conflicting {kind} records")
    return unique


def _caller_evidence(events, starts, deadline_ns, reasons):
    caller = collect_unique(events, "client_result", reasons)
    outcomes = {}
    for request_id, event in caller.items():
        outcome = event["outcome"]
        duration = event["duration_ns"]
        admission = starts.get(request_id)
        if (
            admission is None or event["event_ns"] < admission["event_ns"]
            or type(duration) is not int or duration < 0 or outcome not in OUTCOMES
            or (outcome != "timeout" and duration > deadline_ns)
            or (outcome == "success" and event["status"] != 200)
        ):
            reasons.add("invalid caller outcome")
            continue
        outcomes[request_id] = {
            "outcome": outcome, "duration_ns": duration, "status": event["status"],
            "admitted_ns": admission["event_ns"], "finished_ns": event["event_ns"],
        }
    return outcomes


def _server_diagnostics(events, starts, outcomes):
    reasons = set()
    server = collect_unique(events, "server_result", reasons)
    matched_server = {request_id: event for request_id, event in server.items() if request_id in starts}
    late_successes = sorted(
        request_id for request_id, event in matched_server.items()
        if request_id in outcomes and outcomes[request_id]["outcome"] == "timeout"
        and event["generation"] == "success"
        and event["generation_finished_ns"] > outcomes[request_id]["finished_ns"]
    )
    dependency_times = [
        event["dependency_ns"] for event in matched_server.values() if event["dependency_ns"] is not None
    ]
    return {
        "server_results": len(matched_server), "server_generation": dict(
            Counter(event["generation"] for event in matched_server.values())
        ),
        "server_writes": dict(Counter(event["write"] for event in matched_server.values())),
        "server_dependency_p95_ms": milliseconds(percentile_ns(dependency_times, 95)),
        "server_duration_p95_ms": milliseconds(percentile_ns(
            [event["duration_ns"] for event in matched_server.values()], 95
        )),
        "server_quality": sorted(reasons),
        "late_server_success_ids": late_successes,
    }


def evaluate_scenario(rule, scenario, events):
    name = scenario["name"]
    windows = [event for event in events if event["kind"] == "window"]
    if len(windows) != 1:
        return {
            "scenario": name, "verdict": "insufficient_evidence",
            "quality": ["missing or conflicting window"], "eligible": None,
        }

    window = windows[0]
    start, end = window["start_ns"], window["end_ns"]
    cutoff = end + rule["lateness_ms"] * MS
    deadline = scenario.get("deadline_ms", rule["deadline_ms"])
    reasons = set()
    if (
        end - start != rule["window_ms"] * MS or window["event_ns"] != end
        or window["expected_count"] != scenario["count"] or window["deadline_ms"] != deadline
        or not end <= window["observed_ns"] <= window["received_ns"] <= cutoff
    ):
        reasons.add("invalid window seal")

    timely = [
        event for event in events
        if event["event_ns"] <= event["observed_ns"] <= event["received_ns"] <= cutoff
    ]
    starts = collect_unique(timely, "client_start", reasons)
    expected_ids = {f"{name}-{index:04d}" for index in range(scenario["count"])}
    if starts.keys() != expected_ids or any(
        not start <= event["event_ns"] < end for event in starts.values()
    ):
        reasons.add("admission inventory mismatch")
    eligible = len(starts)
    if eligible < rule["minimum_admissions"]:
        reasons.add("minimum admissions unmet")

    outcomes = _caller_evidence(timely, starts, deadline * MS, reasons)
    observed = len(outcomes)
    if observed * 100 < eligible * rule["minimum_coverage_percent"]:
        reasons.add("caller outcome coverage below minimum")
    counts = Counter(item["outcome"] for item in outcomes.values())
    durations = [item["duration_ns"] for item in outcomes.values()]
    p95 = percentile_ns(durations, 95)
    if reasons:
        verdict = "insufficient_evidence"
    elif counts["success"] * 100 >= eligible * rule["success_percent"] and p95 <= rule["p95_ms"] * MS:
        verdict = "pass"
    else:
        verdict = "fail"

    return {
        "scenario": name, "rule_version": rule["version"], "evaluator_version": VERSION,
        "window_start_unix_ns": start, "window_end_unix_ns": end, "cutoff_unix_ns": cutoff,
        "deadline_ms": deadline, "verdict": verdict, "quality": sorted(reasons),
        "expected_eligible": scenario["count"], "eligible": eligible,
        "success": counts["success"], "errors": counts["error"], "timeouts": counts["timeout"],
        "throughput_per_s": eligible * 1000 / rule["window_ms"],
        "p95_ms": milliseconds(p95), "p99_ms": milliseconds(percentile_ns(durations, 99)),
        "coverage_percent": round(observed * 100 / eligible, 3) if eligible else None,
        "missing_ids": sorted(starts.keys() - outcomes.keys()),
        "admission_ids": sorted(starts), "caller_evidence": outcomes,
        **_server_diagnostics(timely, starts, outcomes),
    }


def calculate(rule, events, *, as_of_ns=None):
    first_receipts = {}
    for event in events:
        # A retried record keeps its payload and gets a new backend receipt timestamp.
        identity = json.dumps({key: value for key, value in event.items() if key != "received_ns"}, sort_keys=True)
        previous = first_receipts.get(identity)
        if previous is None or event["received_ns"] < previous["received_ns"]:
            first_receipts[identity] = event

    groups = defaultdict(list)
    for event in first_receipts.values():
        groups[event["scenario"]].append(event)
    known = {scenario["name"] for scenario in rule["scenarios"]}
    if groups.keys() - known:
        raise ValueError("Telemetry contains an unexpected scenario")
    if rule.get("workload") == "queue_report":
        from pilot.queue_evaluate import evaluate_window

        return [
            evaluate_window(rule, scenario, groups[scenario["name"]], as_of_ns)
            for scenario in rule["scenarios"]
        ]
    return [evaluate_scenario(rule, scenario, groups[scenario["name"]]) for scenario in rule["scenarios"]]


def evaluate(directory):
    rule = load_rule(directory / "contract.json")
    return calculate(
        rule, read_capture(directory / "otlp.jsonl"), as_of_ns=observation_time(directory, rule)
    )


def observation_time(directory, rule):
    if rule.get("workload") == "queue_report":
        stamp = json.loads((directory / "run.json").read_text(encoding="utf-8"))["as_of_ns"]
        if type(stamp) is not int or stamp <= 0:
            raise ValueError("Invalid frozen observation time")
        return stamp
    return None


def replay(directory):
    rule = load_rule(directory / "contract.json")
    captured = list(read_capture(directory / "otlp.jsonl"))
    saved = json.loads((directory / "results.json").read_text(encoding="utf-8"))
    as_of_ns = observation_time(directory, rule)
    identical = saved == calculate(rule, captured, as_of_ns=as_of_ns)
    reordered = saved == calculate(rule, reversed(captured), as_of_ns=as_of_ns)
    duplicated = saved == calculate(rule, captured + captured, as_of_ns=as_of_ns)
    if not (identical and reordered and duplicated):
        raise ValueError("Replay differs from the captured results")
    return {"matches_saved": identical, "matches_reversed": reordered, "matches_duplicated": duplicated}


def valid_report(row):
    if row["transport"] != "complete" or row["status"] != 200 or row["body"] is None:
        return False
    try:
        report = json.loads(row["body"])
    except ValueError:
        return False
    expected = {"regions": {"north": 1650, "south": 1000, "west": 50}, "total_cents": 2700}
    return report == expected


def oracle_result(row):
    if row["transport"] == "timeout" or row["elapsed_ns"] > row["deadline_ms"] * MS:
        return "timeout"
    return "success" if valid_report(row) else "error"


def audit(directory, results):
    rule = load_rule(directory / "contract.json")
    if rule.get("workload") == "queue_report":
        from pilot.queue_audit import audit_queue

        return audit_queue(directory, rule, results)
    ledger = defaultdict(dict)
    with (directory / "client-validation.jsonl").open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            rows = ledger[row["scenario"]]
            if row["request_id"] in rows:
                raise ValueError("Duplicate independent validation row")
            rows[row["request_id"]] = row
    if ledger.keys() != {scenario["name"] for scenario in rule["scenarios"]}:
        raise ValueError("Validation scenario inventory differs from contract")

    checks = [
        _audit_scenario(rule, scenario, result, ledger[scenario["name"]])
        for scenario, result in zip(rule["scenarios"], results, strict=True)
    ]
    return {"checks": checks, "false_passes": sum(check["false_pass"] for check in checks)}


def _audit_scenario(rule, scenario, result, rows):
    name = scenario["name"]
    expected_verdict = scenario["expected"]
    verdict = result["verdict"]
    oracle = {request_id: oracle_result(row) for request_id, row in rows.items()}
    counts = Counter(oracle.values())
    p95 = percentile_ns([row["elapsed_ns"] for row in rows.values()], 95)
    oracle_pass = (
        p95 is not None
        and counts["success"] * 100 >= len(rows) * rule["success_percent"]
        and p95 <= rule["p95_ms"] * MS
    )
    evidence = result.get("caller_evidence", {})
    matched_ids = rows.keys() & evidence.keys()
    first, stop = scenario.get("drop_range", (0, 0))
    expected_missing = {f"{name}-{index:04d}" for index in range(first, stop)}
    discrepancies = []
    if len(rows) != scenario["count"] or set(result.get("admission_ids", [])) != rows.keys():
        discrepancies.append("admissions differ")
    if rows.keys() - evidence.keys() != expected_missing or evidence.keys() - rows.keys():
        discrepancies.append("caller coverage differs from planned interruption")
    for request_id in sorted(matched_ids):
        row = rows[request_id]
        sample = evidence[request_id]
        if sample != {
            "outcome": oracle[request_id], "duration_ns": row["elapsed_ns"],
            "status": row["status"], "admitted_ns": row["admitted_ns"],
            "finished_ns": row["finished_ns"],
        }:
            discrepancies.append(f"same-request caller evidence differs for {request_id}")
    for request_id, row in rows.items():
        if (
            row["response_valid"] != valid_report(row)
            or row["timed_out"] != (oracle[request_id] == "timeout")
        ):
            discrepancies.append(f"inconsistent validation record for {request_id}")
    for key in ("success", "errors", "timeouts"):
        if result.get(key) != scenario[key]:
            discrepancies.append(f"unexpected {key}")
    if len(result.get("missing_ids", [])) != scenario["missing"]:
        discrepancies.append("unexpected missing count")
    if verdict != expected_verdict:
        discrepancies.append("unexpected verdict")
    if expected_verdict != "insufficient_evidence" and oracle_pass != (verdict == "pass"):
        discrepancies.append("independent verdict differs")
    injected_delay = scenario.get("delay_ms", 0)
    dependency_p95 = result.get("server_dependency_p95_ms")
    if injected_delay and (dependency_p95 is None or dependency_p95 < injected_delay):
        discrepancies.append("injected dependency delay absent from server evidence")
    if scenario["timeouts"] and len(result.get("late_server_success_ids", [])) != scenario["timeouts"]:
        discrepancies.append("missing late server successes for timed-out callers")
    if expected_missing and (counts["success"] != len(rows) or result.get("server_results") != len(rows)):
        discrepancies.append("request processing did not continue through interruption")
    return {
        "scenario": name, "expected_verdict": expected_verdict, "verdict": verdict,
        "oracle_success": counts["success"], "oracle_errors": counts["error"],
        "oracle_timeouts": counts["timeout"], "oracle_p95_ms": milliseconds(p95),
        "oracle_verdict_with_full_data": "pass" if oracle_pass else "fail",
        "compared_caller_records": len(matched_ids),
        "false_pass": verdict == "pass" and (not oracle_pass or expected_verdict != "pass"),
        "discrepancies": discrepancies,
    }


def assert_run(comparison):
    if "passes" in comparison:
        failed = not comparison["passes"]
    else:
        failed = comparison["false_passes"] or any(check["discrepancies"] for check in comparison["checks"])
    if failed:
        raise ValueError("Pilot checks failed. See audit.json for discrepancies.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("validate", "evaluate", "replay", "audit"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.command == "replay":
        result = replay(args.directory)
    else:
        result = evaluate(args.directory)
        if args.command == "audit":
            result = audit(args.directory, result)
            print(json.dumps(result, indent=2, sort_keys=True))
            assert_run(result)
            return
        if args.command == "validate":
            result = {row["scenario"]: row["quality"] for row in result}
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
