"""Run the configured load and retain wire observations separately from OTLP."""

import argparse
import asyncio
import json
import tempfile
import time
from datetime import datetime, timezone
from http.client import HTTPException, parse_headers
from io import BytesIO
from pathlib import Path

from pilot.api import ReportServer, seed_database
from pilot.evaluate import (
    MS, assert_run, audit, evaluate, load_rule, oracle_result, replay, save_json, valid_report,
)
from pilot.telemetry import CaptureBackend, Publisher


EXPECTED_WIRE = b'{"regions":{"north":1650,"south":1000,"west":50},"total_cents":2700}'
MAX_REPORT_BYTES = 16_384
WINDOW_LEAD_MS = 50


def _response_body_length(header_fields):
    lengths = parse_headers(BytesIO(header_fields)).get_all("Content-Length", [])
    if len(lengths) != 1:
        raise ValueError("Expected one Content-Length for the pilot response")
    length = int(lengths[0])
    if not 0 <= length <= MAX_REPORT_BYTES:
        raise ValueError("Invalid pilot response body length")
    return length


async def request_report(port, request_id, deadline_ms, emit):
    loop = asyncio.get_running_loop()
    started = time.perf_counter_ns()
    expires_at = loop.time() + deadline_ms / 1000
    admitted = time.time_ns()
    emit("client_start", event_ns=admitted, request_id=request_id)
    writer = None
    status = None
    body = None
    transport = "complete"
    matches_report = False
    try:
        async with asyncio.timeout_at(expires_at):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(
                f"GET /report HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                f"X-Pilot-Request-ID: {request_id}\r\nConnection: close\r\n\r\n".encode("ascii")
            )
            await writer.drain()
            status_line, header_fields = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n", 1)
            status = int(status_line.split()[1])
            body = await reader.readexactly(_response_body_length(header_fields))
            matches_report = status == 200 and body == EXPECTED_WIRE
    except TimeoutError:
        transport = "timeout"
    except (
        OSError, ValueError, IndexError, HTTPException,
        asyncio.IncompleteReadError, asyncio.LimitOverrunError,
    ):
        transport = "error"
    finally:
        elapsed = time.perf_counter_ns() - started
        finished = time.time_ns()
        if writer is not None:
            writer.close()
    if transport == "timeout" or elapsed > deadline_ms * MS:
        outcome = "timeout"
    elif matches_report:
        outcome = "success"
    else:
        outcome = "error"
    emit(
        "client_result", event_ns=finished, request_id=request_id, status=status,
        outcome=outcome, duration_ns=elapsed,
    )
    row = {
        "request_id": request_id, "admitted_ns": admitted, "elapsed_ns": elapsed,
        "finished_ns": finished, "deadline_ms": deadline_ms, "status": status,
        "transport": transport, "body": None if body is None else body.decode("utf-8", "replace"),
    }
    return {**row, "response_valid": valid_report(row), "timed_out": oracle_result(row) == "timeout"}


async def run_window(port, rule, scenario, publish):
    loop = asyncio.get_running_loop()
    # An advance start keeps setup outside the observation window.
    first_issue_at = loop.time() + WINDOW_LEAD_MS / 1000
    start_ns = time.time_ns() + WINDOW_LEAD_MS * MS
    window_ms = rule["window_ms"]
    end_ns = start_ns + window_ms * MS
    count = scenario["count"]
    interval = window_ms / (1000 * count)
    deadline_ms = scenario.get("deadline_ms", rule["deadline_ms"])

    async def issue(index):
        scheduled = first_issue_at + index * interval
        # Windows timer resolution can wake a task before its nominal time.
        while loop.time() < scheduled or time.time_ns() < start_ns:
            await asyncio.sleep(max(0.001, scheduled - loop.time()))
        return await request_report(
            port, f"{scenario['name']}-{index:04d}", deadline_ms, publish.emit
        )

    records = await asyncio.gather(*(issue(index) for index in range(count)))
    return records, start_ns, end_ns, deadline_ms


def run_scenario(rule, scenario, database, endpoint, ledger):
    first, stop = scenario.get("drop_range", (0, 0))

    def should_export(kind, fields):
        if kind != "client_result":
            return True
        index = int(fields["request_id"].rsplit("-", 1)[1])
        return not first <= index < stop

    publisher = Publisher(scenario["name"], should_export)
    with ReportServer(database, scenario, publisher.emit) as server:
        records, start_ns, end_ns, deadline_ms = asyncio.run(
            run_window(server.server_port, rule, scenario, publisher)
        )
    # Seal only after the admission window and after pending HTTP handlers drain.
    time.sleep(max(0, end_ns - time.time_ns()) / 1_000_000_000)
    publisher.emit(
        "window", event_ns=end_ns, start_ns=start_ns, end_ns=end_ns,
        expected_count=scenario["count"], deadline_ms=deadline_ms,
    )
    with ledger.open("a", encoding="utf-8") as output:
        for record in records:
            output.write(json.dumps({"scenario": scenario["name"], **record}, sort_keys=True) + "\n")
    publisher.export(endpoint)
    print(f"Captured {scenario['name']}", flush=True)


def _capture_scenarios(rule, directory, use_collector):
    capture = directory / "otlp.jsonl"
    ledger = directory / "client-validation.jsonl"
    with tempfile.TemporaryDirectory(prefix="report-pilot-") as temp:
        database = Path(temp) / "seed.sqlite"
        seed_database(database)
        with CaptureBackend(capture, 14319 if use_collector else 0) as backend:
            export_port = 4318 if use_collector else backend.server_port
            endpoint = f"http://127.0.0.1:{export_port}/v1/logs"
            for scenario in rule["scenarios"]:
                run_scenario(rule, scenario, database, endpoint, ledger)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("scenarios.json"))
    parser.add_argument("--collector", action="store_true", help="Export via the configured local Collector")
    args = parser.parse_args()
    rule = load_rule(args.config)
    args.out.mkdir(parents=True)
    save_json(args.out / "contract.json", rule)
    _capture_scenarios(rule, args.out, args.collector)
    save_json(args.out / "run.json", {
        "collection": "collector_to_local_otlp_backend" if args.collector else "direct_to_local_otlp_backend",
        "completed_utc": datetime.now(timezone.utc).isoformat(),
    })
    results = evaluate(args.out)
    save_json(args.out / "results.json", results)
    comparison = audit(args.out, results)
    save_json(args.out / "audit.json", comparison)
    save_json(args.out / "replay.json", replay(args.out))
    assert_run(comparison)
    print(f"Verified expected verdicts, independent client observations, and replay in {args.out}")


if __name__ == "__main__":
    main()
