# Synchronous report pilot

## Contract v1

- **Scope and stack.** Local Python 3.14, a threaded synchronous stdlib HTTP server, SQLite with a fixed seed, an asyncio test client, and OTLP log records using OpenTelemetry protobuf 1.40.0. The workload is `GET /report` on loopback. Route and outcome dimension values come from fixed sets. Request IDs, scenario names, and timings are structured evidence.
- **Eligibility and window.** Each unique, configured test request admitted by the client in the scenario's half-open two-second UTC start window is eligible. A window record declares the expected admission count. Admission is recorded immediately before the first network operation. Each admission gets one attempt, with no retries. Health probes and traffic outside the scenario are excluded. A mismatch between observed and declared admissions blocks a verdict. A late completion belongs to its request's start window.
- **Boundary and deadline.** Measure monotonic time from client admission through connection, full response read, and validation. Success requires HTTP 200 and the complete seeded report, validated at or before the configurable deadline. With no complete valid response by the deadline, a client-observed timeout counts as a miss. An early non-200, transport failure, or invalid response counts as an error. Server report generation and socket write have separate outcomes and cannot override a caller timeout.
- **Objectives.** At least 95% of eligible requests succeed by the deadline and the nearest-rank p95 caller terminal duration is at most 250 ms. Terminal durations include errors and deadline expirations. Throughput is eligible starts per second of the declared observation window. The rule uses exact count and duration comparisons.
- **Data coverage.** The declared admission inventory and unique observed starts must match, with at least 20 eligible requests. Require 100% matching caller terminal events. Absent or contradictory authoritative evidence yields insufficient evidence. Diagnostic server records are independent of caller coverage. Report the observed counts, coverage and observed tail even in an insufficient window, with no imputation for missing outcomes.
- **Finality and replay.** Drain HTTP handlers, seal the cohort, export, and freeze the rule, scenario configuration and captured telemetry. The default lateness allowance is 5,000 ms after window close, measured at backend receipt. Evaluate the frozen telemetry alone. Compare by ID with a separate raw client validation ledger and a fixed report oracle. Replay the same inputs and check order independence. The rule is for a finite, unsampled local experiment evaluated by the runner, with no paging.

## Predeclared scenarios

All schedules use a 2,000 ms admission window and the same seeded report. The deadline is 1,000 ms except in the client timeout scenario. Indices are zero-based and ranges are half-open. Load and timing expectations apply to this loopback experiment.

| Scenario | Count / rate | Injection | Expected caller evidence | Expected verdict |
| --- | ---: | --- | --- | --- |
| Baseline | 24 / 12 per s | None | 24 successful, p95 ≤250 ms | Pass |
| Higher rate | 120 / 60 per s | None | 120 successful, p95 ≤250 ms | Pass |
| Slowed dependency | 24 / 12 per s | Add 425 ms inside the SQLite dependency | 24 successful, p95 >250 ms | Fail |
| API error burst | 24 / 12 per s | HTTP 503 for indices [8, 16) | 16 successful, 8 errors | Fail |
| Client timeouts | 24 / 12 per s | Add 425 ms inside the dependency, client deadline 150 ms | 24 timeouts, with late generation successes | Fail |
| Telemetry interruption | 24 / 12 per s | Drop caller completion export for indices [8, 16), preserve admissions and server logs | 16 visible successes, 8 missing, 24 independently validated successes | Insufficient evidence |

## Implementation and verification plan

1. Build the SQLite fixture and HTTP endpoint in `pilot/api.py`. Capture route, server duration, dependency duration, generation outcome, and socket-write outcome in one correlated server record.
2. Define the configurable schedules in `pilot/scenarios.json`. Build the independent client and runner in `pilot/run.py`. Record raw caller observations in a validation file and send separate start and outcome events via `pilot/telemetry.py`.
3. Add a loopback OTLP storage receiver and Collector configuration. Capture through the Collector if available, or send directly to the local receiver. Keep the wire format and evaluation reader consistent across paths.
4. Implement validation, evaluation, replay, and a per-ID comparison in `pilot/evaluate.py`. Run all six scenarios, check fault-specific assertions and false passes, and review the implementation and conclusions against the code-review checklist. Fix findings and rerun before reporting.
