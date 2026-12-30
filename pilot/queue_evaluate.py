"""Deadline evaluation for the versioned accepted-report cohort."""

from collections import Counter, defaultdict
import re


MS = 1_000_000
VERSION = 1
KINDS = {"queue_window", "queue_accept", "queue_terminal", "queue_coverage", "queue_diagnostic"}


def validate_rule(rule):
    if rule["version"] != 1 or rule["minimum_coverage_percent"] != 100:
        raise ValueError("Unsupported queue contract")
    for key in ("deadline_ms", "window_ms", "lateness_ms", "minimum_admissions", "success_percent"):
        if type(rule[key]) is not int or rule[key] <= 0:
            raise ValueError(f"Invalid {key}")
    if rule["success_percent"] > 100 or not rule["scenarios"]:
        raise ValueError("Invalid queue objective or empty scenario list")
    names = set()
    for scenario in rule["scenarios"]:
        name, count = scenario["name"], scenario["count"]
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name in names:
            raise ValueError(f"Invalid or duplicate scenario name {name!r}")
        if type(count) is not int or not 0 <= count <= 9999:
            raise ValueError(f"Invalid acceptance count for {name}")
        deadline = scenario.get("deadline_ms", rule["deadline_ms"])
        if type(deadline) is not int or deadline <= 0:
            raise ValueError(f"Invalid deadline for {name}")
        names.add(name)
    return rule


def _unique(records, key, reasons, kind):
    groups = defaultdict(list)
    for record in records:
        if record["kind"] == kind:
            groups[key(record)].append(record)
    if any(len(group) > 1 for group in groups.values()):
        reasons.add(f"conflicting {kind} records")
    return {identity: group[0] for identity, group in groups.items() if len(group) == 1}


def _acceptances(records, expected, start, end, reasons):
    accepted = _unique(records, lambda row: row["operation_id"], reasons, "queue_accept")
    if accepted.keys() != expected or any(not start <= row["event_ns"] < end for row in accepted.values()):
        reasons.add("acceptance inventory mismatch")
    return {key: row for key, row in accepted.items() if key in expected and start <= row["event_ns"] < end}


def _covered_outcomes(records, accepted, latest, reasons):
    proof = _unique(records, lambda _: "checkpoint", reasons, "queue_coverage").get("checkpoint")
    if proof is None or not latest <= proof["through_ns"] <= proof["event_ns"]:
        reasons.add("missing or invalid outcome checkpoint")
        return {}, {}, set()
    inventory = proof["transitions"]
    if inventory.keys() != accepted.keys():
        reasons.add("outcome checkpoint inventory mismatch")
    terminals = _unique(
        [row for row in records if row["event_ns"] <= proof["through_ns"]],
        lambda row: (row["operation_id"], row["sequence"]), reasons, "queue_terminal",
    )
    if any(key not in accepted or sequence not in inventory.get(key, []) for key, sequence in terminals):
        reasons.add("unexpected terminal transition")
    outcomes, evidence, covered = {}, {}, set()
    for key, admission in accepted.items():
        expected = inventory.get(key)
        if (
            not isinstance(expected, list)
            or expected != list(range(1, len(expected) + 1))
            or any((key, sequence) not in terminals for sequence in expected)
        ):
            reasons.add("missing or invalid terminal transitions")
            continue
        history = [terminals[key, sequence] for sequence in expected]
        timestamps = [row["event_ns"] for row in history]
        states = [row["outcome"] for row in history]
        if (
            timestamps != sorted(timestamps)
            or any(stamp < admission["event_ns"] for stamp in timestamps)
            or any(state not in {"success", "dead_letter"} for state in states)
            or "success" in states[:-1]
        ):
            reasons.add("invalid terminal chronology")
            continue
        covered.add(key)
        if history:
            outcomes[key] = history[-1]
        evidence[key] = [{"sequence": row["sequence"], "outcome": row["outcome"],
                          "event_ns": row["event_ns"]} for row in history]
    return outcomes, evidence, covered


def _diagnostics(records):
    rows = [
        {key: value for key, value in row.items() if key not in {"received_ns", "observed_ns"}}
        for row in records if row["kind"] == "queue_diagnostic"
    ]
    return sorted(rows, key=lambda row: (row["event_ns"], row.get("operation_id", ""),
                                         row["diagnostic"], row.get("attempt", 0)))


def _valid_fields(row):
    kind = row["kind"]
    if kind == "queue_window":
        ids = row.get("ids")
        return (
            type(row.get("start_ns")) is int and type(row.get("end_ns")) is int
            and isinstance(ids, list) and all(isinstance(key, str) for key in ids)
        )
    if kind in {"queue_accept", "queue_terminal"}:
        if not isinstance(row.get("operation_id"), str):
            return False
        return kind == "queue_accept" or (
            type(row.get("sequence")) is int and isinstance(row.get("outcome"), str)
        )
    if kind == "queue_coverage":
        inventory = row.get("transitions")
        return (
            type(row.get("through_ns")) is int and isinstance(inventory, dict)
            and all(isinstance(sequences, list) and all(type(seq) is int for seq in sequences)
                    for sequences in inventory.values())
        )
    return (
        kind == "queue_diagnostic" and isinstance(row.get("diagnostic"), str)
        and isinstance(row.get("operation_id", ""), str) and type(row.get("attempt", 0)) is int
    )


def evaluate_window(rule, scenario, records, as_of_ns):
    if type(as_of_ns) is not int or as_of_ns <= 0:
        raise ValueError("Queue evaluation needs a positive frozen observation time")
    reasons = set()
    name = scenario["name"]
    deadline_ms = scenario.get("deadline_ms", rule["deadline_ms"])
    deadline = deadline_ms * MS
    allowance = rule["lateness_ms"] * MS
    objective = rule["success_percent"]
    expected = {f"{name}-{index:04d}" for index in range(scenario["count"])}
    result = {
        "scenario": name, "workload": "queue_report", "rule": "queue_deadline",
        "rule_version": rule["version"], "evaluator_version": VERSION,
        "objective_percent": objective, "deadline_ms": deadline_ms,
        "expected_eligible": len(expected), "evidence_source": "otlp.jsonl",
    }
    visible = []
    invalid_receipts = []
    for row in records:
        if row["received_ns"] > as_of_ns:
            continue
        if not 0 < row["event_ns"] <= row["observed_ns"] <= row["received_ns"]:
            invalid_receipts.append((row["received_ns"], "invalid evidence timestamps"))
        elif not _valid_fields(row):
            invalid_receipts.append((row["received_ns"], "invalid queue evidence fields"))
        else:
            visible.append(row)
    windows = sorted(
        (row for row in visible if row["kind"] == "queue_window"),
        key=lambda row: (row["received_ns"], row["start_ns"], row["end_ns"], row["ids"]),
    )
    if not windows:
        return {**result, "verdict": "insufficient_evidence", "finality": "unknown",
                "quality": sorted({"missing or conflicting window seal"} |
                                  {reason for _, reason in invalid_receipts}), "eligible": None}
    seal = windows[0]
    start, end = seal["start_ns"], seal["end_ns"]
    if seal["event_ns"] < end or end - start != rule["window_ms"] * MS or sorted(expected) != seal["ids"]:
        reasons.add("invalid window seal")

    fallback = end + (deadline if expected else 0)
    possible = [row for row in visible if row["received_ns"] <= fallback + allowance]
    candidate = {}
    for row in sorted(possible, key=lambda item: (item["received_ns"], item["event_ns"])):
        if (
            row["kind"] == "queue_accept" and row["operation_id"] in expected
            and start <= row["event_ns"] < end
        ):
            candidate.setdefault(row["operation_id"], row)
    latest = fallback
    if candidate and candidate.keys() == expected:
        latest = max(row["event_ns"] for row in candidate.values()) + deadline
    cutoff = max(end, latest) + allowance
    timely = [row for row in possible if row["received_ns"] <= cutoff]
    if sum(row["kind"] == "queue_window" for row in timely) > 1:
        reasons.add("conflicting window seals")
    reasons.update(reason for receipt, reason in invalid_receipts if receipt <= cutoff)
    if seal["received_ns"] > cutoff:
        reasons.add("window seal received after cutoff")
    accepted = _acceptances(timely, expected, start, end, reasons)
    outcomes, evidence, covered = _covered_outcomes(timely, accepted, latest, reasons)
    eligible = len(accepted)
    if expected and eligible < rule["minimum_admissions"]:
        reasons.add("minimum admissions unmet")
    final = as_of_ns >= cutoff

    classifications = {}
    for key in covered:
        terminal = outcomes.get(key)
        if terminal is None:
            classifications[key] = "missing"
        elif terminal["outcome"] == "dead_letter":
            classifications[key] = "terminal_failure"
        elif terminal["event_ns"] - accepted[key]["event_ns"] <= deadline:
            classifications[key] = "success"
        else:
            classifications[key] = "late"
    counts = Counter(classifications.values())
    verdict = "insufficient_evidence"
    if final and not reasons:
        if not eligible:
            verdict = "no_eligible_work"
        else:
            verdict = "pass" if counts["success"] * 100 >= eligible * objective else "fail"
    return {
        **result, "window_start_unix_ns": start, "window_end_unix_ns": end,
        "run_id": f"queue_deadline/queue_report/{name}/{start}/{end}",
        "cutoff_unix_ns": cutoff, "finality": "final" if final else "provisional",
        "as_of_unix_ns": min(as_of_ns, cutoff),
        "verdict": verdict, "quality": sorted(reasons), "eligible": eligible,
        "success": counts["success"], "late": counts["late"],
        "terminal_failure": counts["terminal_failure"], "missing": counts["missing"],
        "timely_percent": counts["success"] * 100 / eligible if eligible else None,
        "coverage_percent": len(covered) * 100 / eligible if eligible else None,
        "accepted": {key: row["event_ns"] for key, row in accepted.items()},
        "outcomes": classifications, "terminal_evidence": evidence,
        "diagnostics": _diagnostics(timely),
    }
