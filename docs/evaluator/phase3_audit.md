# Phase 3 verification and specification audit

The user approved the [product requirements](phase3_prd.md), [technical design](phase3_design.md), and [test plan](phase3_test_plan.md) before implementation. Acceptance and component RED/GREEN evidence is recorded by increment in [requirements traceability](requirements_traceability.md). The design includes [operator commands and source configuration](phase3_design.md#run-locally).

## Test environment and dashboard review

The full suite used Python 3.14.2, pytest 9.0.2 and the local OpenTelemetry Collector v0.167.0. Collector configuration validation passed and ports 4318 and 14319 were available. The first full run passed all 49 tests. An expanded run under concurrent browser rendering passed all Phase 3 cases, while two direct queue scenarios missed expected completion counts and the live Collector interruption case missed its independent timely-outcome expectation. The isolated rerun passed all 51 tests in 135.29 seconds with the original pilot contracts and deadlines.

With `QUEUE_PILOT_COLLECTOR` set to the validated binary and Windows temporary paths directed to the workspace, the final command was `python -B -m pytest -q -p no:cacheprovider --basetemp captures/.phase3-verified tests --tb=short`.

The manual dashboard walkthrough inspected authenticated history and comparison responses and followed the detail and evidence links for a final failure. A separate exhausted evaluation displayed its execution state and had no workload result. The served documents showed provisional and final status, telemetry quality, exposure, and evidence. Visual browser rendering was unavailable in the environment.

## Requirement-by-requirement audit

| Requirement | Acceptance evidence | Status |
| --- | --- | --- |
| P3-01 · Durable scheduling and recovery | P3-AC-01. The two-pilot acceptance test interrupted a worker before publish, crossed a due boundary during downtime, and let a contender reclaim an overlapping attempt. The database contained exactly 14 provisional and 14 final rows, with every expected `(run_id, slot)` present. Replay matched every stored revision. P3-AC-02. An incomplete source exhausted a three-attempt budget across independent invocations. An audited retry published the same revision slot. A component test exercised stale fences before pin and publish. | Verified |
| P3-02 · Traceable results and replay | P3-AC-03. Replay matched after the source descriptor was removed. Altering the pinned normalized input triggered a digest mismatch. Unavailable build pins were reported. P3-AC-04. Both calculators accepted exact-cutoff receipts and excluded receipts one nanosecond later. Missing seals remained final insufficient evidence. The retained early, late and cutoff-only outage cases preserved coverage and finality, including the queue distinction between confirmed pending and lost outcomes. | Verified |
| P3-03 · Existing evaluator and CLI | P3-AC-05. The four shared CLI operations ran against both retained pilot formats. Scheduled embedded finals matched the retained records, including the HTTP latency and caller inventory and the queue deadline and coverage calculations. Independent retained audits matched the published verdicts. The full suite included a fresh direct queue pilot and a real Collector outage and recovery. | Verified |
| P3-04 · Rule rollout | P3-AC-06. A stricter staged threshold changed preview without mutating history. Bootstrap, activation and rollback pinned the expected versions by window start. Tests exercised idempotent calls, split windows, conflicting times, immutable rule content and already-pinned windows. | Verified |
| P3-05 · Operator reads and deployment comparison | P3-AC-07. An authenticated loopback HTTP session listed and filtered history, inspected both revisions and followed scoped evidence links. Anonymous reads and out-of-range evidence were rejected. P3-AC-08. Comparison showed time, eligible and observed totals, covered counts, traffic shares and unclassified volume, and identified unavailable or incompatible coverage. Distinct explicit time selections showed their own exposure. | Verified |
| P3-06 · Notification routing and delivery | P3-AC-09. Workload and quality followed different transitions, owners and groups. Telemetry loss left an existing workload alert open. Suppressed transitions were audited, and expiry forwarded a still-open transition only once when required. An unfinished earlier final blocked a later alert. P3-AC-10. The inbox committed before the first dispatcher was killed, a replacement was overlapped by another claimant, and the inbox accepted exactly four distinct transition IDs for four deliverable transitions. Bounded failure and operator retry kept the transition ID. | Verified |
| P3-07 · Deployment and verification constraints | P3-AC-11. The service acceptance test used one process to schedule, render history and alerts, and deliver to the independently durable test inbox. The increment logs, full suite, manual review, analytical checks and Clean Code record provide verification evidence. The Phase 3 route targets the local inbox. | Verified |

## End-to-end persistence checks

- The scheduler's `BEGIN IMMEDIATE` transactions serialize claims. The monotone token and unexpired lease checks fence snapshot and result writes. Snapshot pinning is required before publication. The `(run_id, slot)` primary key and atomic insert/completion prevent duplicate committed results.
- The operator rollout selects versions by event-time window start. Both revision slots are materialized atomically with the same pin. The capture frontier controls input availability, and the existing evaluator still controls coverage and the effective receipt cutoff.
- Alert consumption advances the stream cursor in the same transaction that records state transitions and delivery work. A stale sender cannot acknowledge after its lease is reclaimed. The inbox independently commits an immutable payload by transition ID, so replays of the same payload return the original receipt.
- SQLite `integrity_check` returned `ok` and `foreign_key_check` found no errors in the scheduled recovery store, the notification outbox store, and the test inbox. Direct queries confirmed 14 rows per revision slot, four delivered outbox rows, and four receipts with four distinct transition IDs.

## Clean Code review record

- Change reviewed — Phase 3 scheduling, operator workflows and notification delivery.
- Reviewer and date — Coding agent, 2026-12-27 UTC.
- Scope — All Python and SQL added under `evaluator/`, the contract-validation extraction in `pilot/evaluate.py`, and every `tests/test_phase3_*.py` module.
- Automated checks — Python compiled all 16 changed Python modules without writing bytecode. The full pytest suite exercised the review corrections and the Collector integration.

| Check | Result | Evidence |
| --- | --- | --- |
| Names reveal intent and use the project's domain vocabulary. | Pass | `RunStore.claim`, `final_frontier`, `Rollouts.activate`, `desired_states`, and the acceptance test names express the operations and their boundaries. |
| Functions and modules have clear responsibilities. Functions operate at a consistent level of abstraction. | Pass | `inputs.py` freezes and evaluates inputs, `store.py` owns run persistence, `operator_queries.py` builds read projections, and `notifications.py` owns ordered delivery. The CLI and HTTP handler delegate to these boundaries. |
| Control flow, errors, and side effects are clear at the relevant interfaces. | Pass | `RunStore.pin` and `publish` check fencing before writes. Source-read failures move into bounded attempts, and alert acknowledgment follows independent inbox commit. Review findings CC-01 and CC-02 were corrected. |
| Shared rules are expressed in one place where practical. Abstractions clarify responsibilities or protect meaningful boundaries. | Pass | Scheduled and replayed results use `evaluate_snapshot` and `pilot.evaluate.calculate`. Rollouts reuse pilot rule validation. The inbox's separate commit supplies the delivery idempotency boundary. Comparison uses the same exposure projection for both selections. |
| Comments explain rationale or constraints that the code cannot express clearly. | Pass | The cutoff comment in `inputs.py` explains the late-evidence constraint. Phase design documents the frozen source frontier, queue fallback, and suppression reconciliation. |
| Tests clearly show the behavior under test and expected result. | Pass | Recovery and redelivery tests synchronize on committed boundaries and assert persisted identities. Receipt tests cover equality and one nanosecond past cutoff. Temporary databases and local destinations isolate test cases. |

### Findings

| ID | Code location | Finding | Status | Verification |
| --- | --- | --- | --- | --- |
| CC-01 | `evaluator/store.py`, `pin` and `publish` | The store accepted a commit before its input was pinned and accepted a conflicting repin under the same lease. | Corrected | `test_fences_pin_and_publish_and_retains_input_across_takeover` verifies both preconditions and rejects stale commits. |
| CC-02 | `evaluator/store.py`, `_register_window` | A newly registered window could straddle an earlier rollout decision. | Corrected | `test_new_window_cannot_straddle_an_existing_rollout` verifies rejection. |
| CC-03 | `evaluator/operator_queries.py`, `comparison_side` | Both deployments were forced to share a time range. | Corrected | `test_deployment_periods_can_differ` verifies independently selected exposure and the shared-range acceptance test still passes. |

Gate decision — Pass after the full suite and correction rechecks. All six checks were assessed across new and materially changed production and test code. No deviations were approved.
