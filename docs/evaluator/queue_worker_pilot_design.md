# Queue worker pilot technical specification

Status: Approved for implementation by the user. See the [PRD](queue_worker_pilot_prd.md) and [requirements traceability matrix](requirements_traceability.md).

## Components and interfaces

| Location | Responsibility |
| --- | --- |
| `pilot/api.py` and report fixture | Retain the synchronous entry point and share the seeded database and report query with the worker. |
| `pilot/queue_worker.py` | Store accepted operations, leases and attempts, durable report outputs, terminal transitions, and acknowledgements. Process reports in local worker processes or threads, with a dedicated subprocess for the crash experiment. |
| `pilot/queue_run.py`, `pilot/queue_scenarios.json` | Read versioned schedules, start producer and consumers, control faults and OTLP delivery, and write frozen run artifacts. Invoke with `python -B -m pilot.queue_run --out <new-directory>`. Support direct capture and a mode using the existing Collector configuration and a supplied local executable. |
| `pilot/telemetry.py`, `pilot/otel-collector.yaml` | Reuse the OTLP transport, append-only capture backend, and Collector. Add a versioned queue identity and event schema alongside the existing HTTP format. |
| `pilot/queue_evaluate.py`, `pilot/evaluate.py` | Dispatch on the pinned workload contract. Use the existing `python -B -m pilot.evaluate {validate,evaluate,replay,audit} <directory>` interface. Share exact retransmission deduplication and replay checks where the workload semantics agree. |
| `tests/` | Use pytest for public CLI acceptance, store and rule tests, and a Collector integration run. Use temporary capture locations and a separately supplied Collector executable for integration. |

Use Python 3.14, stdlib SQLite, and the existing pinned OTLP dependencies. Keep report IDs, attempt IDs, scenario IDs, and diagnostic detail in correlated evidence. Use bounded dimensions for workload, event type, and outcome. Save run artifacts to a new directory, including frozen scenario and rule inputs, raw OTLP, explicit observation time, independent producer and database observations, scenario results, audit and replay checks, and the scorecard.

## Queue and evaluation semantics

1. The producer records first acceptance in a SQLite transaction and records the successful commit in its separate validation ledger. The first committed acceptance timestamp fixes the cohort and deadline. A duplicate submission returns the existing operation. An atomic claim issues a lease token and increments attempts. On retry or expired lease the job becomes eligible for a new claim. Claim order is acceptance sequence among available jobs, with concurrent completion order allowed to differ.
2. Commit report output under a unique logical ID before acknowledging delivery. Make acknowledgement and state transitions conditional on the current lease token. On redelivery after an output commit, reuse the durable outcome and acknowledge without repeating the side effect. On retry exhaustion persist a dead-letter transition. Explicit redrive can reopen processing without changing acceptance or deleting the transition. Preserve durable transition chronology so later recovery cannot retroactively change what was known at the deadline.
3. Export acceptance and terminal transition records, a cohort seal with accepted inventory, and a checkpoint proof covering that cohort and cutoff. The proof names durable transition records required for each accepted ID and explicitly identifies IDs with no recorded terminal transition in its covered interval. The exporter and audit obtain their evidence separately. The audit reads the producer validation ledger and committed state plus report contents without using OTLP or the queue rule to derive reference outcomes. A proof travels through the Collector and needs matching transition payloads. Knowing a transition existed without its usable payload is a coverage gap.
4. In validation check the pinned schema, expected scenario and scope, half-open membership, event and observation ordering, verified inventory, and proof coverage and chronology. Deduplicate exact producer records at their earliest backend receipt. Contradictory authoritative evidence blocks a verdict. Diagnostics are supplementary. Use a frozen UTC as-of instant for provisional versus final evaluation and exclude evidence received after the cutoff. The checkpoint must prove completeness through the latest deadline or through an earlier closure only when all relevant outcomes are settled. Arrange its receipt by the cutoff in eligible cases.
5. Compute timely successes with integer nanoseconds and compare counts to the integer percentage using cross-multiplication. At finality, classify terminal failures, late successes, and verified missing outcomes separately. For an incomplete or provisional result expose counts supported by current evidence without implying a pass. Include rule and evaluator versions, stable rule/scope/window identity, window and cutoff, as-of time, numerator, denominator, ratio and target, verdict, quality reasons, finality, and evidence references. Keep queue wait per attempt, attempt processing duration, and end-to-end time per operation separate. Summarize backlog, message age, consumer lag, and recovery from correlated diagnostic records.
6. A run with a missing diagnostic record can still have complete business evidence. Publish and capture failures are recorded for the audit. Synthetic fault controls act on the worker, transport, or test input as selected by each scenario. The real Collector test observes process exit and restart, holds the receiver and workload online, and preserves results at cutoff and after transmission recovery.

## Acceptance and verification plan

Use compact synthetic timestamp fixtures for exact boundary tests and delays that clearly straddle deadlines in real-time experiments. Fixture expectations are set before implementation and checked by the independent oracle.

| Scenario or fixture | Expected behavior |
| --- | --- |
| Healthy report workload | 24 accepted, 24 timely valid reports, pass. Match durable report contents by ID against the seeded oracle. |
| Higher arrival rate and varied consumer count | Run 120 jobs with one and with multiple consumers. Verify the same accepted inventory and one valid report per job. Record backlog, recovery, and timings as measurements. Use a predeclared generous scenario deadline for the throughput comparison. |
| Slowdown, retry, pause, and backlog | Schedule eight of 24 operations to wait past their deadlines before recovery, with retryable attempt errors included. Expect 16 timely and eight late, fail. Verify backlog grows and drains and the queue-wait and processing observations distinguish the faults. |
| Redelivery and crash before acknowledgement | Force a crash after one report commit, redeliver when its lease expires, and deliver an explicit duplicate. Expect 24 durable reports for 24 accepts and no repeat side effects. The preserved first commit determines the crashed job's SLI outcome. |
| Retry exhaustion and late dead-letter redrive | Exhaust retries on eight of 24 jobs and redrive after the deadline. Expect 16 timely and eight misses, fail. Verify the dead-letter and later valid report coexist in evidence. |
| Confirmed pending vs. lost outcomes | In one run keep eight accepted jobs pending through their deadlines and verify eight misses with full coverage. In another discard eight required transition records while retaining their coverage proof, yielding insufficient evidence. |
| Real Collector interruption and recovery | With a matched healthy control, interrupt collection across publishes and hold required evidence beyond the cutoff. Expect insufficient evidence at cutoff and identical final result after post-cutoff recovery. Exercise a recovery before cutoff that converges to the healthy final result. |
| Window, threshold, and coverage boundaries | Exercise exact window bounds, equal versus one-nanosecond-late deadline and receipt, threshold equality, provisional as-of, empty and sparse work, conflicts and malformed or missing evidence. Verify exact duplicates and arbitrary arrival order. |
| Shared CLI and independent verification | Exercise all four commands, audit negative controls, and replay retained HTTP captures. Compare equivalent direct and Collector results for agreement on business counts and verdicts. |

## Implementation sequence after approval

1. Write and run the public CLI and synthetic acceptance cases for the frozen contract, deadline calculation, quality and replay. Confirm RED for the intended missing behavior. Add failing component tests for validation and evaluation, implement the rule and dispatch, and confirm GREEN.
2. Write and run acceptance cases for the healthy worker, duplicate delivery, crash recovery, and retry or redrive. Add failing transaction and lease tests before implementing each store behavior. Add worker and runner wiring, share the report query, and confirm GREEN.
3. Write and run pipeline and Collector fault tests before adding queue OTLP wiring, independent audit, and the interruption harness. Validate Collector configuration and run the real Collector suite. Refactor after the relevant tests pass and rerun them.
4. Run the complete pytest suite and synchronous regression replays. Inspect the operator evidence and failure timings, review deadline and lease behavior analytically, and reconcile every result to the traceability matrix. Record actual commands, evidence, deviations, and any unverified requirements in the final audit.

The local Collector binary and pytest were found during discovery. Collector configuration, port availability, and the executable fault run remain to be verified after approval.
