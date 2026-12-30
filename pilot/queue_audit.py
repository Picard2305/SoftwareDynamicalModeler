"""Compare queue telemetry against producer receipts and independently read report state."""

from collections import Counter, defaultdict
import json

from pilot.evaluate import milliseconds, percentile_ns, valid_report
from pilot.queue_evaluate import MS


def _indexed(rows, field):
    return {row[field]: row for row in rows}


def _verify_scenario(rule, scenario, result, ledger, business):
    operations = _indexed(business["operations"], "operation_id")
    reports = _indexed(business["reports"], "operation_id")
    history = defaultdict(list)
    for transition in business["transitions"]:
        history[transition["operation_id"]].append(transition)
    discrepancies = []
    if (
        len(ledger) != scenario["count"]
        or {key: row["accepted_ns"] for key, row in operations.items()} != ledger
        or result.get("accepted") != ledger
        or len(operations) != len(business["operations"])
    ):
        discrepancies.append("accepted inventory differs across producer, durable store, and telemetry")
    valid_reports = len(reports) == len(business["reports"]) and all(
        valid_report({"transport": "complete", "status": 200, "body": row["body"]})
        for row in reports.values()
    )
    if not valid_reports:
        discrepancies.append("unique durable report contents differ from the seeded oracle")
    if not (reports.keys() | history.keys()) <= ledger.keys():
        discrepancies.append("durable terminal evidence contains an unaccepted operation")
    deadline_ns = scenario.get("deadline_ms", rule["deadline_ms"]) * MS
    oracle = {}
    for key, accepted in ledger.items():
        report = reports.get(key)
        if report and valid_report({"transport": "complete", "status": 200, "body": report["body"]}):
            oracle[key] = "success" if report["committed_ns"] <= accepted + deadline_ns else "late"
        elif history[key] and history[key][-1]["outcome"] == "dead_letter":
            oracle[key] = "terminal_failure"
        else:
            oracle[key] = "missing"
    oracle_counts = Counter(oracle.values())
    verdict = result["verdict"]
    if not ledger:
        oracle_verdict = "no_eligible_work"
    elif len(ledger) < rule["minimum_admissions"]:
        oracle_verdict = "insufficient_evidence"
    elif oracle_counts["success"] * 100 >= len(ledger) * rule["success_percent"]:
        oracle_verdict = "pass"
    else:
        oracle_verdict = "fail"
    expected = scenario["expected"]
    for field, value in expected.items():
        if result.get(field) != value:
            discrepancies.append(f"expected {field}={value!r}; observed {result.get(field)!r}")
    for field in ("success", "late", "missing", "terminal_failure"):
        if expected["verdict"] != "insufficient_evidence" and result.get(field) != oracle_counts[field]:
            discrepancies.append(f"independent {field} count differs")
    if expected["verdict"] != "insufficient_evidence" and oracle_verdict != verdict:
        discrepancies.append("independent verdict differs")
    evidence = result.get("terminal_evidence", {})
    for key, outcome in result.get("outcomes", {}).items():
        independent = [{field: row[field] for field in ("sequence", "outcome", "event_ns")}
                       for row in history[key]]
        if outcome != oracle.get(key) or evidence.get(key) != independent:
            discrepancies.append(f"independent outcome or transition history differs for {key}")
    if expected["verdict"] == "insufficient_evidence" and scenario.get("fault") == "loss":
        missing = {f"{scenario['name']}-{index:04d}" for index in range(scenario["fault_from"], len(ledger))}
        if ledger.keys() - evidence.keys() != missing or oracle_counts["success"] != len(ledger):
            discrepancies.append("simulated telemetry loss differs from the planned IDs or business outcomes")
    if scenario.get("outage") and oracle_counts["success"] != len(ledger):
        discrepancies.append("workload did not remain timely through Collector interruption")
    return {
        "scenario": scenario["name"], "sample_count": len(ledger), "verdict": verdict,
        "expected_verdict": expected["verdict"], "oracle_verdict_with_full_data": oracle_verdict,
        "oracle_counts": dict(sorted(oracle_counts.items())),
        "compared_operations": len(evidence), "report_contents_verified": valid_reports,
        "false_pass": verdict == "pass" and (oracle_verdict != "pass" or expected["verdict"] != "pass"),
        "false_failure": verdict == "fail" and oracle_verdict != "fail",
        "discrepancies": discrepancies,
    }


def audit_queue(directory, rule, results):
    producer = defaultdict(dict)
    with (directory / "producer-validation.jsonl").open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            accepted = producer[row["scenario"]]
            if row["operation_id"] in accepted:
                raise ValueError("Duplicate producer validation record")
            accepted[row["operation_id"]] = row["accepted_ns"]
    business = json.loads((directory / "business-validation.json").read_text(encoding="utf-8"))
    execution = json.loads((directory / "run.json").read_text(encoding="utf-8"))
    configured = {scenario["name"] for scenario in rule["scenarios"]}
    if business.keys() != configured or producer.keys() - configured:
        raise ValueError("Independent validation scenario inventory differs from contract")
    checks = [
        _verify_scenario(rule, scenario, result, producer[scenario["name"]], business[scenario["name"]])
        for scenario, result in zip(rule["scenarios"], results, strict=True)
    ]
    count = len(checks)
    agree = sum(check["verdict"] == check["expected_verdict"] for check in checks)
    oracle_agree = sum(check["verdict"] == check["oracle_verdict_with_full_data"] for check in checks)
    insufficient = sum(check["verdict"] == "insufficient_evidence" for check in checks)
    delays = [execution["as_of_ns"] - row["window_end_unix_ns"]
              for row in results if row["finality"] == "final"]
    maturation = [row["cutoff_unix_ns"] - row["window_end_unix_ns"]
                  for row in results if row["finality"] == "final"]
    return {
        "passes": not any(check["discrepancies"] or check["false_pass"] or check["false_failure"]
                          for check in checks),
        "scenarios": checks,
        "scorecard": {
            "scenario_count": count, "expected_verdict_agreement": agree / count,
            "full_data_oracle_verdict_agreement": oracle_agree / count,
            "false_passes": sum(check["false_pass"] for check in checks),
            "false_failures": sum(check["false_failure"] for check in checks),
            "insufficient_evidence_rate": insufficient / count,
            "p95_window_close_to_batch_verdict_ms": milliseconds(percentile_ns(delays, 95)),
            "p95_window_close_to_finalization_cutoff_ms": milliseconds(percentile_ns(maturation, 95)),
            "collection_recovery_ms": {
                key: milliseconds(fault["recovered_ns"] - fault["stopped"]["offline_ns"])
                for key, fault in execution["collection_faults"].items()
            },
        },
    }
