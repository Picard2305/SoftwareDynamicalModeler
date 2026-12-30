"""Run and independently audit the local queued report scenarios."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import time

from pilot.api import seed_database
from pilot.collector_outage import Collector, ENDPOINT
from pilot.evaluate import evaluate, load_rule, replay, save_json
from pilot.queue_audit import audit_queue
from pilot.queue_evaluate import MS
from pilot.queue_worker import QueueStore
from pilot.telemetry import CaptureBackend, Publisher


COLLECTOR_CONFIG = Path(__file__).with_name("otel-collector.yaml").resolve()


def wait_until(stamp):
    while (remaining := stamp - time.time_ns()) > 0:
        time.sleep(remaining / 1_000_000_000)


def scenario_ids(scenario):
    return [f"{scenario['name']}-{index:04d}" for index in range(scenario["count"])]


def _start_crashing_worker(store, publish, operation_id):
    result = subprocess.run(
        [sys.executable, "-B", "-m", "pilot.queue_worker", str(store.path), "--crash-after-commit"],
        capture_output=True, text=True, timeout=10,
    )
    if result.returncode != 77:
        raise RuntimeError(f"Expected crash after report commit, got {result.returncode}: {result.stderr}")
    publish("queue_diagnostic", diagnostic="worker_crash_after_commit", operation_id=operation_id)


def _drive(rule, scenario, store, publisher, endpoint, collector, ledger):
    publish = publisher.emit
    ids = scenario_ids(scenario)
    fault = scenario.get("fault")
    affected = set(ids[scenario.get("fault_from", len(ids)):])
    deadline_ns = scenario.get("deadline_ms", rule["deadline_ms"]) * MS
    lateness_ns = rule["lateness_ms"] * MS
    processing_delay_ms = scenario.get("processing_ms", 0)

    stop = Event()
    consumers_enabled = Event()
    consumers_paused = Event()
    redrive_started = Event()
    if not scenario.get("collection_only", False) and fault != "crash":
        consumers_enabled.set()

    def reject(lease):
        if lease.operation_id not in affected:
            return None
        if fault == "slowdown" and lease.attempt == 1:
            return 2
        if fault == "redrive" and not redrive_started.is_set():
            return 2
        return None

    def run_worker():
        with store.live():
            while not stop.is_set():
                if not consumers_enabled.is_set() or consumers_paused.is_set():
                    stop.wait(0.01)
                    continue

                diagnostic = store.process_one(
                    lease_ns=1000 * MS, reject=reject, delay_ms=processing_delay_ms
                )
                if diagnostic is None:
                    stop.wait(0.012)
                    continue

                publish("queue_diagnostic", **diagnostic)

    def apply_admission_fault(index, operation_id, accepted_ns):
        if index == 0 and fault == "crash":
            duplicate, inserted = store.accept(operation_id, time.time_ns())
            if inserted or duplicate != accepted_ns:
                raise RuntimeError("Duplicate submission unexpectedly altered acceptance")
            publish("queue_diagnostic", diagnostic="duplicate_submission", operation_id=operation_id)
            _start_crashing_worker(store, publish, operation_id)
            consumers_enabled.set()

        if fault == "slowdown" and operation_id in affected and not consumers_paused.is_set():
            consumers_paused.set()
            publish("queue_diagnostic", diagnostic="consumers_paused")

    def submit_operations(start, end):
        last_accepted_ns = None
        for index, operation_id in enumerate(ids):
            wait_until(start + index * scenario["interval_ms"] * MS)
            available_ns = None
            hold_ns = 0
            if operation_id in affected:
                if fault == "pending":
                    available_ns = end + deadline_ns + lateness_ns + 1000 * MS
                if fault == "slowdown":
                    hold_ns = deadline_ns + 250 * MS

            accepted_ns, first = store.accept(operation_id, available_ns=available_ns, hold_ns=hold_ns)
            if not first or not start <= accepted_ns < end:
                raise RuntimeError(f"Acceptance fell outside scenario contract for {operation_id}")
            ledger.write(json.dumps({
                "scenario": scenario["name"], "operation_id": operation_id, "accepted_ns": accepted_ns,
            }) + "\n")
            ledger.flush()
            publish("queue_accept", event_ns=accepted_ns, operation_id=operation_id)
            last_accepted_ns = accepted_ns

            apply_admission_fault(index, operation_id, accepted_ns)
            if index % 4 == 0 or index == len(ids) - 1:
                publish("queue_diagnostic", **store.backlog())
        return last_accepted_ns

    def redrive_dead_letters(latest_deadline):
        wait_until(latest_deadline + 200 * MS)
        redrive_started.set()
        for operation_id in sorted(affected):
            if not store.redrive(operation_id):
                raise RuntimeError(f"Expected a dead letter before redrive for {operation_id}")
            publish("queue_diagnostic", diagnostic="dead_letter_redriven", operation_id=operation_id)

    def wait_for_queue(latest_deadline, cutoff, workers):
        expected_incomplete = len(affected) if fault == "pending" else 0
        last_sample = 0
        while True:
            now = time.time_ns()
            sample = store.backlog()
            if now - last_sample >= 100 * MS:
                publish("queue_diagnostic", **sample)
                last_sample = now
            if now >= latest_deadline and sample["backlog"] <= expected_incomplete:
                return
            if now >= cutoff - 500 * MS:
                raise RuntimeError(f"Queue did not reach its expected end state for {scenario['name']}")
            for future in workers:
                if future.done():
                    future.result()
            time.sleep(0.025)

    outcome = {}
    with ThreadPoolExecutor(max_workers=scenario["workers"]) as pool:
        try:
            workers = [pool.submit(run_worker) for _ in range(scenario["workers"])]
            start = time.time_ns()
            end = start + rule["window_ms"] * MS
            last_accepted_ns = submit_operations(start, end)

            wait_until(end)
            publish("queue_window", event_ns=end, start_ns=start, end_ns=end, ids=ids)
            _export(publisher, endpoint, publisher.drain())
            if consumers_paused.is_set():
                consumers_paused.clear()
                publish("queue_diagnostic", diagnostic="consumers_resumed")
            if scenario.get("outage"):
                outcome["stopped"] = collector.stop()
            consumers_enabled.set()

            latest_deadline = end
            if last_accepted_ns is not None:
                latest_deadline = max(end, last_accepted_ns + deadline_ns)
            cutoff = latest_deadline + lateness_ns
            if fault == "redrive":
                redrive_dead_letters(latest_deadline)
            wait_for_queue(latest_deadline, cutoff, workers)
        finally:
            stop.set()
        for future in workers:
            future.result()

    suppressed_outcomes = affected if fault == "loss" else ()
    _publish_checkpoint(store, publish, ids, suppressed_outcomes)
    return cutoff, outcome


def _publish_checkpoint(store, publish, ids, suppressed_outcomes):
    publish("queue_diagnostic", **store.backlog())
    checkpoint = time.time_ns()
    snapshot = store.snapshot()
    inventory = {key: [] for key in ids}
    for transition in snapshot["transitions"]:
        operation_id = transition["operation_id"]
        inventory[operation_id].append(transition["sequence"])
        if operation_id not in suppressed_outcomes:
            publish("queue_terminal", **transition)
    publish("queue_coverage", event_ns=checkpoint, through_ns=checkpoint, transitions=inventory)


def _export(publisher, endpoint, records):
    # Keep each request below the receiver's size cap, including larger diagnostic runs.
    for start in range(0, len(records), 100):
        publisher.export(endpoint, events=records[start:start + 100], timeout=1)


def _send_checkpoint(publisher, endpoint, collector, scenario, cutoff, outcome, freeze):
    records = publisher.drain()
    if scenario.get("outage"):
        try:
            _export(publisher, endpoint, records)
        except OSError as error:
            outcome["failed_export_ns"] = time.time_ns()
            outcome["error"] = str(error)
        else:
            raise RuntimeError("OTLP export unexpectedly succeeded with the Collector stopped")

        if scenario["outage"] == "after_cutoff":
            wait_until(cutoff)
            freeze(cutoff)
        outcome["restart_requested_ns"] = time.time_ns()
        outcome["restarted"] = collector.start()
    _export(publisher, endpoint, records)
    receipt = time.time_ns()
    if outcome:
        outcome["recovered_ns"] = receipt
    if scenario.get("outage") != "after_cutoff" and receipt > cutoff:
        raise RuntimeError(f"Checkpoint missed the configured cutoff for {scenario['name']}")


def _run_capture(rule, directory, collector):
    capture = directory / "otlp.jsonl"
    captures = {}
    faults = {}
    cutoffs = []
    with (
        CaptureBackend(capture, 14319 if collector else 0) as backend,
        tempfile.TemporaryDirectory(dir=directory, prefix="queue-db-") as temp,
        (directory / "producer-validation.jsonl").open("w", encoding="utf-8") as ledger,
    ):
        if collector:
            collector.start()
        endpoint = ENDPOINT if collector else f"http://127.0.0.1:{backend.server_port}/v1/logs"
        for scenario in rule["scenarios"]:
            name = scenario["name"]
            database = Path(temp) / f"{name}.sqlite"
            seed_database(database)
            store = QueueStore(database)
            publisher = Publisher(name, lambda *_: True, workload="queue_report")
            with store.live():
                cutoff, fault = _drive(rule, scenario, store, publisher, endpoint, collector, ledger)

            def freeze(as_of):
                frozen = directory / "at-cutoff"
                frozen.mkdir()
                save_json(frozen / "contract.json", {**rule, "scenarios": [scenario]})
                save_json(frozen / "run.json", {"as_of_ns": as_of})
                # Isolate the affected cohort while the backend stays alive.
                _freeze_capture(capture, frozen / "otlp.jsonl", name)
                save_json(frozen / "results.json", evaluate(frozen))

            _send_checkpoint(publisher, endpoint, collector, scenario, cutoff, fault, freeze)
            # Read durable business state separately from the exported checkpoint.
            captures[name] = store.snapshot()
            cutoffs.append(cutoff)
            if fault:
                faults[name] = fault
            print(f"Captured {name}", flush=True)
    wait_until(max(cutoffs))
    save_json(directory / "business-validation.json", captures)
    save_json(directory / "run.json", {
        "as_of_ns": time.time_ns(), "collection": "collector" if collector else "direct",
        "collection_faults": faults,
    })


def _freeze_capture(source, destination, name):
    with source.open(encoding="utf-8") as captured, destination.open("w", encoding="utf-8") as frozen:
        for line in captured:
            envelope = json.loads(line)
            records = [
                record
                for resource in envelope["otlp"]["resourceLogs"]
                for scope in resource["scopeLogs"]
                for record in scope["logRecords"]
            ]
            if records and all(json.loads(record["body"]["stringValue"])["scenario"] == name for record in records):
                frozen.write(line)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("queue_scenarios.json"))
    parser.add_argument("--collector", type=Path)
    parser.add_argument("--collection-suite", action="store_true")
    args = parser.parse_args()
    if args.collection_suite and not args.collector:
        parser.error("--collection-suite requires --collector")
    rule = load_rule(args.config)
    rule["scenarios"] = [
        scenario for scenario in rule["scenarios"]
        if bool(scenario.get("collection_only")) == args.collection_suite
    ]
    if not rule["scenarios"]:
        parser.error("no scenarios selected")
    args.out.mkdir(parents=True)
    save_json(args.out / "contract.json", rule)
    collector = None
    if args.collector:
        executable = args.collector.resolve()
        subprocess.run([str(executable), "validate", f"--config={COLLECTOR_CONFIG}"], check=True)
        collector = Collector(executable, COLLECTOR_CONFIG, args.out / "collector.log")
    try:
        _run_capture(rule, args.out, collector)
    finally:
        if collector:
            collector.stop()
    results = evaluate(args.out)
    save_json(args.out / "results.json", results)
    audit = audit_queue(args.out, rule, results)
    save_json(args.out / "audit.json", audit)
    save_json(args.out / "replay.json", replay(args.out))
    if not audit["passes"]:
        raise SystemExit("Queue outcome audit did not pass. See audit.json.")


if __name__ == "__main__":
    main()
