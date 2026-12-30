"""Run a control and a real Collector process outage against the report API."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time

from pilot.api import ReportServer, seed_database
from pilot.evaluate import MS, calculate, evaluate, load_rule, oracle_result, replay, save_json
from pilot.run import run_window
from pilot.telemetry import CaptureBackend, Publisher, read_capture


RECEIVER = ("127.0.0.1", 4318)
ENDPOINT = "http://127.0.0.1:4318/v1/logs"
OUTCOME_RETENTION_MS = 1000
OTHER_RETENTION_MS = 5000
SCENARIO = {"name": "collector_outage", "count": 24}


def receiver_is_up():
    try:
        with socket.create_connection(RECEIVER, timeout=0.1):
            return True
    except OSError:
        return False


class Collector:
    def __init__(self, executable, config, log):
        self.command = [str(executable), f"--config={config}"]
        self.log = log
        self.process = None

    def start(self):
        if receiver_is_up() or self.process is not None:
            raise RuntimeError("Collector receiver is already occupied")
        with self.log.open("ab") as output:
            self.process = subprocess.Popen(
                self.command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        limit = time.monotonic() + 5
        while self.process.poll() is None and time.monotonic() < limit:
            if receiver_is_up():
                return {"pid": self.process.pid, "ready_ns": time.time_ns()}
            time.sleep(0.025)
        raise RuntimeError(f"Collector did not become ready. See {self.log}")

    def stop(self):
        if self.process is None:
            return
        requested_ns = time.time_ns()
        if self.process.poll() is None:
            self.process.kill()
        exit_code = self.process.wait(timeout=5)
        offline_ns = time.time_ns()
        self.process = None
        if receiver_is_up():
            raise RuntimeError("Receiver still accepts connections after terminating the Collector")
        return {"exit_code": exit_code, "requested_ns": requested_ns, "offline_ns": offline_ns}


def publish_live(publisher, finished, outcome_retention_ms, other_retention_ms):
    """Retry OTLP transport failures and record the final disposition of each event."""
    pending = []
    dispositions = []
    failures = []
    drain_deadline = None

    def disposition(event, state, decided_ns, attempts):
        dispositions.append({
            "kind": event["kind"], "request_id": event.get("request_id"),
            "event_ns": event["event_ns"], "decided_ns": decided_ns,
            "state": state, "attempts": attempts,
        })

    while True:
        pending.extend((event, 0) for event in publisher.drain())
        now = time.time_ns()
        batch = []
        for event, attempts in pending:
            budget_ms = outcome_retention_ms if event["kind"] == "client_result" else other_retention_ms
            if now >= event["observed_ns"] + budget_ms * MS:
                disposition(event, "expired", now, attempts)
            else:
                batch.append((event, attempts + 1))
        pending = batch
        if pending:
            try:
                publisher.export(ENDPOINT, events=[event for event, _ in pending], timeout=0.15)
            except OSError as error:
                failures.append({
                    "attempt_ns": now, "failed_ns": time.time_ns(), "error": str(error),
                    "records": len(pending),
                })
            else:
                acknowledged = time.time_ns()
                for event, attempts in pending:
                    disposition(event, "acknowledged", acknowledged, attempts)
                pending = []
        if finished.is_set():
            if not pending:
                # The last record may have been queued after this iteration's drain.
                pending.extend((event, 0) for event in publisher.drain())
                if not pending:
                    return {"records": dispositions, "transport_failures": failures}
            if drain_deadline is None:
                drain_deadline = time.monotonic() + 1.5
            if time.monotonic() > drain_deadline:
                raise RuntimeError("OTLP publisher did not drain after window close")
        time.sleep(0.05)


async def restart_during_traffic(collector, offline_ms):
    await asyncio.sleep(2)
    stopped = await asyncio.to_thread(collector.stop)
    await asyncio.sleep(offline_ms / 1000)
    restart_requested_ns = time.time_ns()
    restarted = await asyncio.to_thread(collector.start)
    return {"stopped": stopped, "restart_requested_ns": restart_requested_ns, "restarted": restarted}


async def drive(database, rule, publisher, collector, backend, directory, offline_ms, expect_late_recovery):
    snapshot_ns = None
    async with asyncio.TaskGroup() as tasks:
        with ReportServer(database, SCENARIO, publisher.emit) as server:
            restart = tasks.create_task(restart_during_traffic(collector, offline_ms)) if offline_ms else None
            records, start, end, deadline = await run_window(server.server_port, rule, SCENARIO, publisher)
        while time.time_ns() < end:
            await asyncio.sleep(max(0, end - time.time_ns()) / 1_000_000_000)
        publisher.emit(
            "window", event_ns=end, start_ns=start, end_ns=end,
            expected_count=SCENARIO["count"], deadline_ms=deadline,
        )
        if expect_late_recovery:
            cutoff = end + rule["lateness_ms"] * MS
            while time.time_ns() < cutoff:
                await asyncio.sleep(max(0, cutoff - time.time_ns()) / 1_000_000_000)
            snapshot = directory / "at-cutoff"
            snapshot.mkdir()
            save_json(snapshot / "contract.json", rule)
            with backend.lock:
                shutil.copyfile(backend.output, snapshot / "otlp.jsonl")
                snapshot_ns = time.time_ns()
            save_json(snapshot / "results.json", evaluate(snapshot))
    return records, restart.result() if restart is not None else None, snapshot_ns


def run_case(
    directory, database, executable, config, rule, *, offline_ms=0,
    outcome_retention_ms, other_retention_ms, expect_full_recovery=False, expect_late_recovery=False,
):
    directory.mkdir()
    save_json(directory / "contract.json", rule)
    publisher = Publisher(SCENARIO["name"], lambda *_: True)
    finished = threading.Event()
    collector = Collector(executable, config, directory / "collector.log")
    exporting = None
    with CaptureBackend(directory / "otlp.jsonl", 14319) as backend, ThreadPoolExecutor(1) as pool:
        try:
            initial = collector.start()
            exporting = pool.submit(publish_live, publisher, finished, outcome_retention_ms, other_retention_ms)
            records, restart, snapshot_ns = asyncio.run(
                drive(database, rule, publisher, collector, backend, directory, offline_ms, expect_late_recovery)
            )
        finally:
            finished.set()
            try:
                if exporting is not None:
                    export_record = exporting.result()
            finally:
                collector.stop()
    with (directory / "client-validation.jsonl").open("w", encoding="utf-8") as output:
        for row in records:
            output.write(json.dumps({"scenario": SCENARIO["name"], **row}, sort_keys=True) + "\n")
    save_json(directory / "process.json", {"initial": initial, "restart": restart, "cutoff_snapshot_ns": snapshot_ns})
    save_json(directory / "export.json", export_record)
    result, = evaluate(directory)
    save_json(directory / "results.json", [result])
    save_json(directory / "replay.json", replay(directory))
    if expect_late_recovery:
        return verify_late_case(directory, records, initial, restart, snapshot_ns, export_record, result, rule)
    return verify_case(directory, records, initial, restart, export_record, result, expect_full_recovery)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_late_case(directory, records, initial, restart, snapshot_ns, export_record, result, rule):
    cutoff = result["cutoff_unix_ns"]
    stopped = restart["stopped"]["offline_ns"]
    requested = restart["restart_requested_ns"]
    require(
        stopped < cutoff <= snapshot_ns < requested and initial["pid"] != restart["restarted"]["pid"],
        "The cutoff snapshot must be taken while the original Collector is offline",
    )
    snapshot = directory / "at-cutoff"
    all_events = list(read_capture(directory / "otlp.jsonl"))
    timely_events = list(read_capture(snapshot / "otlp.jsonl"))
    require(timely_events == [event for event in all_events if event["received_ns"] <= cutoff],
            "Live cutoff snapshot differs from the on-time portion of the full capture")
    at_cutoff, = evaluate(snapshot)
    require(
        at_cutoff["verdict"] == result["verdict"] == "insufficient_evidence",
        "The verdict should remain insufficient evidence after late delivery",
    )
    without_late_outcomes = [
        event for event in all_events if event["kind"] != "client_result" or event["received_ns"] <= cutoff
    ]
    require(calculate(rule, without_late_outcomes) == [result], "Late caller outcomes changed the evaluation")
    save_json(snapshot / "replay.json", replay(snapshot))

    first_receipts = {}
    for event in sorted(all_events, key=lambda item: item["received_ns"]):
        identity = (event["kind"], event.get("request_id"))
        first = first_receipts.setdefault(identity, event)
        require(
            first == {**event, "received_ns": first["received_ns"]},
            f"Conflicting telemetry for {identity}",
        )
    caller = {
        request_id: event for (kind, request_id), event in first_receipts.items() if kind == "client_result"
    }
    late = {request_id: event for request_id, event in caller.items() if event["received_ns"] > cutoff}
    rows = {row["request_id"]: row for row in records}
    exported = {record["request_id"]: record for record in export_record["records"] if record["kind"] == "client_result"}
    require(
        len(rows) == SCENARIO["count"] and caller.keys() == rows.keys() == exported.keys()
        and 0 < len(late) < len(rows) and bool(export_record["transport_failures"])
        and result["caller_evidence"].keys() == caller.keys() - late.keys()
        and all(record["state"] == "acknowledged" for record in export_record["records"]),
        "Caller outcomes, receipt-time classification and exporter acknowledgements did not reconcile",
    )
    require(
        all(oracle_result(row) == caller[request_id]["outcome"] == "success"
            and row["finished_ns"] == caller[request_id]["event_ns"] < cutoff
            and row["elapsed_ns"] == caller[request_id]["duration_ns"]
            for request_id, row in rows.items())
        and all(event["received_ns"] >= requested and exported[request_id]["attempts"] > 1
                for request_id, event in late.items()),
        "Late outcomes did not match successful client responses retried through restart",
    )
    window = first_receipts["window", None]
    return {
        "evaluation_cutoff_unix_ns": cutoff, "snapshot_unix_ns": snapshot_ns,
        "collector_pid_before": initial["pid"], "collector_pid_after": restart["restarted"]["pid"],
        "confirmed_offline_ms": round((requested - stopped) / MS, 3),
        "restart_requested_after_cutoff_ms": round((requested - cutoff) / MS, 3),
        "window_receipt_after_cutoff_ms": round((window["received_ns"] - cutoff) / MS, 3),
        "verdict_at_cutoff": at_cutoff["verdict"], "quality_at_cutoff": at_cutoff["quality"],
        "verdict_after_restart": result["verdict"], "quality_after_restart": result["quality"],
        "late_caller_outcomes_change_evaluation": False,
        "independently_verified_successes": len(rows), "eventually_delivered_outcomes": len(caller),
        "duplicate_backend_records": len(all_events) - len(first_receipts),
        "on_time_outcomes": len(caller) - len(late), "late_outcomes": len(late),
        "on_time_ids": sorted(caller.keys() - late.keys()), "late_ids": sorted(late),
        "late_receipts_after_cutoff_ms": {
            request_id: round((event["received_ns"] - cutoff) / MS, 3)
            for request_id, event in late.items()
        },
    }


def verify_case(directory, records, initial, restart, export_record, result, expect_full_recovery):
    rows = {row["request_id"]: row for row in records}
    require(
        len(rows) == SCENARIO["count"] and all(oracle_result(row) == "success" for row in rows.values()),
        "Independent client did not validate every report",
    )
    events = list(read_capture(directory / "otlp.jsonl"))
    server_ids = {event["request_id"] for event in events if event["kind"] == "server_result"}
    caller_events = [event for event in events if event["kind"] == "client_result"]
    results = {event["request_id"]: event for event in caller_events}
    outcomes = result["caller_evidence"]
    cutoff = result["cutoff_unix_ns"]
    require(
        all(event["received_ns"] < cutoff for event in caller_events),
        "A caller outcome reached the backend at or after the evaluation cutoff",
    )
    require(
        rows.keys() == set(result["admission_ids"]) == server_ids and results.keys() == outcomes.keys(),
        "Captured admissions, diagnostics or timely caller outcomes do not reconcile",
    )
    for request_id, outcome in outcomes.items():
        row = rows[request_id]
        require(outcome == {
            "outcome": oracle_result(row), "duration_ns": row["elapsed_ns"],
            "status": row["status"], "admitted_ns": row["admitted_ns"], "finished_ns": row["finished_ns"],
        }, f"Caller telemetry differs from validation for {request_id}")

    caller_export = {
        record["request_id"]: record for record in export_record["records"]
        if record["kind"] == "client_result"
    }
    require(caller_export.keys() == rows.keys(), "Missing caller exporter dispositions")
    expired = {request_id for request_id, record in caller_export.items() if record["state"] == "expired"}
    require(expired == rows.keys() - results.keys() == set(result["missing_ids"]), "Missing IDs differ from exporter expirations")

    summary = {
        "eligible": result["eligible"], "independently_verified_successes": len(rows),
        "captured_successes": result["success"], "coverage_percent": result["coverage_percent"],
        "verdict": result["verdict"], "expired_ids": sorted(expired),
        "transport_failures": len(export_record["transport_failures"]),
        "evaluation_cutoff_unix_ns": cutoff,
        "last_caller_receipt_unix_ns": max(event["received_ns"] for event in caller_events),
    }
    if restart is None:
        require(
            result["verdict"] == "pass" and not expired and not summary["transport_failures"],
            "Control window did not pass with all outcomes and no transport failures",
        )
        return summary

    offline = restart["stopped"]["offline_ns"]
    requested = restart["restart_requested_ns"]
    ready = restart["restarted"]["ready_ns"]
    require(initial["pid"] != restart["restarted"]["pid"], "Collector PID did not change")
    during = {request_id for request_id, row in rows.items() if offline <= row["finished_ns"] < requested}
    recovered = during & results.keys()
    require(
        bool(recovered)
        and all(results[request_id]["received_ns"] >= requested and caller_export[request_id]["attempts"] > 1
                for request_id in recovered),
        "Expected successful retry of outcomes produced while Collector was down",
    )
    if expect_full_recovery:
        require(
            not expired and results.keys() == rows.keys() and result["verdict"] == "pass"
            and not result["quality"],
            "Expected every caller outcome before the cutoff and a passing verdict after restart",
        )
    else:
        require(
            bool(expired & during) and result["verdict"] == "insufficient_evidence"
            and result["quality"] == ["caller outcome coverage below minimum"],
            "Expected outcome expiration during the outage and insufficient evidence",
        )
    before = {request_id for request_id, event in results.items() if event["received_ns"] < offline}
    after = {request_id for request_id, row in rows.items() if row["finished_ns"] >= ready}
    require(
        bool(before) and after <= results.keys()
        and bool(summary["transport_failures"]),
        "Expected transport failures and delivery of outcomes completed before the outage or after readiness",
    )
    summary.update({
        "collector_pid_before": initial["pid"], "collector_pid_after": restart["restarted"]["pid"],
        "confirmed_offline_ms": round((requested - offline) / MS, 3),
        "restart_to_ready_ms": round((ready - requested) / MS, 3),
        "completed_while_offline_ids": sorted(during),
        "recovered_after_restart_ids": sorted(recovered),
        "delivered_before_outage_ids": sorted(before),
        "completed_after_ready_ids": sorted(after),
        "completed_during_restart_ids": sorted(
            request_id for request_id, row in rows.items() if requested <= row["finished_ns"] < ready
        ),
    })
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collector", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--outcome-retention-ms", type=int, default=OUTCOME_RETENTION_MS)
    parser.add_argument("--other-retention-ms", type=int, default=OTHER_RETENTION_MS)
    parser.add_argument("--offline-ms", type=int, default=2000)
    parser.add_argument("--lateness-ms", type=int, help="Override the pilot's evaluation lateness allowance")
    expectations = parser.add_mutually_exclusive_group()
    expectations.add_argument("--expect-full-recovery", action="store_true")
    expectations.add_argument("--expect-late-recovery", action="store_true")
    args = parser.parse_args()
    if min(args.outcome_retention_ms, args.other_retention_ms, args.offline_ms) <= 0:
        parser.error("Retention and offline intervals must be positive")
    rule = load_rule(Path(__file__).with_name("scenarios.json"))
    if args.lateness_ms is not None:
        if args.lateness_ms <= rule["deadline_ms"]:
            parser.error("--lateness-ms must exceed the request deadline")
        rule["lateness_ms"] = args.lateness_ms
    rule.update(window_ms=6000, scenarios=[SCENARIO])
    executable = args.collector.resolve(strict=True)
    config = Path(__file__).with_name("otel-collector.yaml").resolve()
    subprocess.run([str(executable), "validate", f"--config={config}"], check=True)
    version = subprocess.check_output([str(executable), "--version"], text=True).strip()
    args.out.mkdir(parents=True)
    shutil.copyfile(config, args.out / "collector-config.yaml")
    with tempfile.TemporaryDirectory(prefix="collector-outage-") as temporary:
        database = Path(temporary) / "seed.sqlite"
        seed_database(database)
        control = run_case(
            args.out / "control", database, executable, config, rule,
            outcome_retention_ms=args.outcome_retention_ms, other_retention_ms=args.other_retention_ms,
        )
        print("Verified Collector online control", flush=True)
        outage = run_case(
            args.out / "outage", database, executable, config, rule, offline_ms=args.offline_ms,
            outcome_retention_ms=args.outcome_retention_ms, other_retention_ms=args.other_retention_ms,
            expect_full_recovery=args.expect_full_recovery, expect_late_recovery=args.expect_late_recovery,
        )
    summary = {
        "collector_version": version, "outcome_retention_ms": args.outcome_retention_ms,
        "other_retention_ms": args.other_retention_ms, "configured_offline_ms": args.offline_ms,
        "evaluation_lateness_ms": rule["lateness_ms"],
        "control": control, "outage": outage,
    }
    save_json(args.out / "comparison.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
