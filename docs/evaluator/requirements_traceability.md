# Queue worker pilot requirements traceability

The [approved PRD](queue_worker_pilot_prd.md) defines QP-01 through QP-08 and the associated acceptance criteria. The [technical specification](queue_worker_pilot_design.md) records the approved test plan. The [verification report](queue_worker_pilot_report.md) records the final specification audit and retained captures.

| Requirement and source | Acceptance | Verification and planned test references | Planned components | Evidence and status |
| --- | --- | --- | --- | --- |
| QP-01 · Roadmap first vertical slice and queued-work gates | AC-01 | `test_cohort_identity_and_boundaries`, `test_duplicate_submission_and_concurrent_claim`, `test_healthy_report_capture` | `queue_worker.py`, `queue_run.py`, shared report query, queue rule | Verified. Exact window boundaries and duplicate acceptance exercised. The healthy and higher-rate reports matched the oracle. |
| QP-02 · Roadmap rule input and queued-work gates | AC-02 | `test_deadline_and_threshold_boundaries`, `test_fault_schedules`, `test_dead_letter_redrive_preserves_deadline` | `queue_evaluate.py`, durable transitions | Verified. Exact deadline and threshold equality passed. Late redrive and unresolved work counted as misses. |
| QP-03 · Roadmap evaluation results and missing-completion policy | AC-03 | `test_verified_missing_completion`, `test_unknown_and_conflicting_coverage`, `test_empty_and_sparse_cohorts`, `test_malformed_terminal_and_checkpoint_are_insufficient` | `queue_evaluate.py`, coverage checkpoint in `queue_run.py` | Verified. Confirmed pending failed with full coverage. Lost, malformed, and conflicting evidence produced insufficient evidence. Empty and sparse cohorts had distinct verdicts. |
| QP-04 · Roadmap correctness and first vertical slice | AC-04 | `test_cutoff_and_provisional_result`, `test_replay_order_duplicates_and_late_receipts`, `test_late_conflicting_evidence_cannot_reopen_a_final_cohort` | `queue_evaluate.py`, shared capture reader and replay | Verified. Exact cutoff receipt was eligible. Reordering and duplicates converged. The post-cutoff recovery capture retained the same final result. |
| QP-05 · Roadmap workload experiments and queued-work gates | AC-05 | `test_fault_schedules`, `test_crash_after_commit_before_ack`, `test_stale_lease_cannot_commit`, `test_dead_letter_redrive_preserves_deadline` | `queue_worker.py`, fault schedules and runner | Verified. The subprocess crash preserved one report. Stale leases were fenced. The pause, retries, and dead-letter redrive left correlated evidence. |
| QP-06 · Roadmap phases 1–2 and normalized telemetry | AC-06 | `test_healthy_report_capture`, `test_fault_schedules`, `test_collector_capture_and_recovery`; manual parity comparison and diagnostic inspection | `telemetry.py`, existing Collector configuration, queue diagnostics and result | Verified. All eight direct and Collector cases matched on workload fields. Raw records retain three timestamp types and versioned workload identity. |
| QP-07 · Roadmap first vertical slice and independent evidence | AC-07 | `test_queue_cli_and_audit`, `test_audit_detects_disagreement`, `test_synchronous_capture_regression`; fresh six-scenario HTTP run | `evaluate.py`, `queue_evaluate.py`, `queue_audit.py` | Verified. All four commands exercised, the audit rejected a damaged oracle, and both HTTP regression replays passed. |
| QP-08 · Roadmap reliability gates and release scorecard | AC-08 | `test_collector_capture_and_recovery`; audit of cutoff capture, Collector log, and scorecards | Collector fault harness, frozen artifacts, scorecard | Verified. Control and early recovery passed. Late recovery was still insufficient after captured delivery, with zero false passes across suites. |

## Decisions and deviations

The user explicitly approved the design and test plan. The higher-rate and Collector suites pin scenario-specific deadlines as described in the report. The local high-rate admission test exposed SQLite connection churn during verification, which was corrected by reusing thread-local connections and keeping empty polls read-only. The final suite reran after the fix. The production workload owner, objective agreement, and real workload access remain outside the local pilot and are open prerequisites for production support.

# Phase 3 requirements traceability

The [approved PRD](phase3_prd.md) defines the stable requirement and acceptance-criterion IDs. The [technical design](phase3_design.md) records the contracts, and the [test plan](phase3_test_plan.md) defines the fixture and fault procedures. The [final audit](phase3_audit.md) records the verification and review outcome. Existing queue-pilot IDs and evidence above apply to the completed pilot.

| Requirement and source | Acceptance | Verification and test references | Implementation | Evidence and status |
| --- | --- | --- | --- | --- |
| P3-01 · Phase 3 request, roadmap scheduling and recovery | P3-AC-01, P3-AC-02 | `test_both_pilots_recover_overlapping_runs_and_replay`, `test_retry_budget_survives_restart_and_operator_retry`, lease and transaction verification | `evaluator.store`, `evaluator.scheduler`, retry CLI | Verified. The database held 28 unique revisions across 14 recovered windows. Every revision replayed and exhausted attempts could be retried explicitly. |
| P3-02 · Phase 3 request, roadmap evaluation results and replay | P3-AC-03, P3-AC-04 | `test_frozen_snapshot_replays_after_source_replacement`, `test_delayed_and_missing_evidence_across_both_pilots`, cutoff and input pin checks | `evaluator.inputs`, `evaluator.store`, replay CLI | Verified. Pinned inputs survive source removal, tampering is detected, and missing or late evidence produces insufficient results without reopening a final revision. |
| P3-03 · Phase 3 request, HTTP and queue pilot contracts | P3-AC-05 | `test_legacy_cli_keeps_both_pilot_contracts`, existing pilot tests and independent audit checks | `pilot.evaluate`, `pilot.queue_evaluate`, scheduled adapter | Verified. All four commands passed on both formats. Embedded scheduled finals matched retained verdicts, coverage, counts and pilot evidence. |
| P3-04 · Phase 3 request and roadmap rule rollout | P3-AC-06 | `test_stage_activate_and_rollback_rule_at_window_boundary`, activation and preview isolation tests | `evaluator.rules`, rule registry and admin CLI | Verified. Staged preview was isolated. Activation and rollback took effect at the requested window boundaries with original pins preserved. |
| P3-05 · Phase 3 request and roadmap operator workflows | P3-AC-07, P3-AC-08 | `test_run_history_api_and_dashboard_evidence`, `test_deployment_comparison_reports_exposure_and_traffic_mix`, dashboard walkthrough | `evaluator.operator`, `evaluator.operator_queries`, `evaluator.dashboard` | Verified. Authenticated reads exercised history, scoped evidence, exposure, traffic mix and quality. The manual walkthrough checked served HTML and linked evidence. |
| P3-06 · Phase 3 request, roadmap routing and exit criterion | P3-AC-09, P3-AC-10 | `test_routing_groups_alerts_and_suppresses_transitions`, `test_one_notification_per_transition_after_ambiguous_ack_and_restart`, outbox/inbox transaction review | `evaluator.notifications`, `evaluator/alerts.sql`, test inbox | Verified. Separate alert states, routes and suppressions were exercised. Four deliverable transitions produced four distinct inbox receipts after restart and overlap. |
| P3-07 · Phase 3 request, roadmap deployment guidance and attached development workflow | P3-AC-11 | Test execution log, single-process smoke test, full suite, requirement-by-requirement audit and Clean Code review record | `python -B -m evaluator serve`, verification report and this matrix | Verified. The full Collector-enabled suite passed 51 tests. The single-process acceptance, requirement audit and Clean Code gate passed. |

## Phase 3 decisions and deviations

The user explicitly approved the Phase 3 PRD, technical design and test plan before implementation. No deviations are recorded.

### Increment 1 verification

- RED — `python -B -m pytest -q -p no:cacheprovider --basetemp captures/.phase3-acceptance tests/test_phase3_schedule.py --tb=short` reported seven failures at the missing `evaluator` entry point and two passing legacy CLI regressions. An earlier invocation using the default system temporary directory hit a permission error and does not count as RED evidence.
- RED — `python -B -m pytest -q -p no:cacheprovider --basetemp captures/.phase3-components tests/test_phase3_run_store.py --tb=short` reported four failures for the missing store, scheduler and snapshot modules.
- GREEN — Running both files together with `--basetemp captures/.phase3-green` reported 13 passed. Both pilots ran in one database, with 14 expected windows and two revisions per window. Replay matched each revision and the embedded final pilot evaluations matched their retained results. A blocked worker was killed and its replacement was fenced after overlapping with a contender. Pins, retries, delayed captures and the unchanged pilot CLI passed their targeted checks.

### Increment 2 verification

- RED — `tests/test_phase3_operators.py` reported three failures for the missing `stage` CLI and HTTP server. `tests/test_phase3_operator_components.py` reported three failures for the missing rollout and operator-query modules.
- GREEN — The two files passed together with `--basetemp captures/.phase3-operators-green` (six passed). The checks covered staging and rollback, historical preview, activation boundaries, authenticated history and linked evidence, pagination, and exposure with incomplete and incompatible comparison data.

### Increment 3 verification

- RED — `tests/test_phase3_notifications.py` reported two failures for the missing `route` CLI. The separate single-service acceptance test reached the same missing route boundary before CLI/service wiring was added. `tests/test_phase3_notification_components.py` reported three failures for the missing notification module.
- GREEN — Running both files together with `--basetemp captures/.phase3-notify-green` reported six passed. The crash and overlap test observed four transition IDs and four accepted destination receipts, with an expired crash and an expired stale lease before the successful acknowledgment. The single-service test exercised loopback run and alert reads while the same process scheduled windows and delivered to the inbox.

### Review corrections

- RED — The combined run-store and operator component suite reported three specific failures and eight passes. The failures showed that the store allowed publication before snapshot pinning, a newly registered window could straddle an existing rollout, and comparisons required one shared time selection. The corrections enforce the pin, reject split registrations, and accept an explicit UTC selection per deployment.
- GREEN — All correction rechecks passed in the final suite. `python -B -m pytest -q -p no:cacheprovider --basetemp captures/.phase3-verified tests --tb=short` with Collector v0.167.0 enabled reported 51 passed in 135.29 seconds. SQLite inspection of this run confirmed one row per revision and one inbox receipt per tested deliverable transition.

# Phases 4 and 5 requirements traceability

The user approved the [combined PRD](phase45_prd.md), [design](phase45_design.md), and [incremental test plan](phase45_test_plan.md). Environment abbreviations are L for local, S for staging or a representative isolated target, and P for production sources or real-workload shadow evidence. Local evidence and open release criteria are accounted for in the [verification audit](phase45_audit.md) and [rollout gates](phase45_rollout_gates.md).

| Requirement and source | Acceptance | Verification and environment | Planned implementation | Evidence and status |
| --- | --- | --- | --- | --- |
| P4-01 · Request §4.1 and roadmap mixed/queued gates | P4-AC-01, P4-AC-02 | L `test_phase4_api_queue.py`, independent HTTP/SQLite ledger; S fault drills; P pilot | `profiles.mixed`, `pilot.mixed_workload`, `profile_transport` | Real HTTP/worker/OTLP correlation 4/4. Split verdict, retry, required/optional output, missing ID, exact and late receipts verified. Existing worker crash/redrive tests exercise the shared worker. RG-01/02/05 open. |
| P4-02 · Request §4.2 and roadmap expansion | P4-AC-03 | L `test_phase4_microservices.py`, client boundary probe; S boundary integration; P pilot | Boundary profile and `pilot.service_probe` | Verified healthy, timeout, partial response, missing outcome and loopback fan-out tests. Target dependency, disconnect and retry drills open. |
| P4-03 · Request §4.2 and roadmap expansion | P4-AC-04 | L `test_phase4_batch.py`, schedule/manifest and DST checks; S scheduler and sink integration; P pilot | Batch profile and `utc_instances` | Verified valid, skipped, invalid and missing output. Both DST folds and skipped wall time exercised. RG-01/02 open. |
| P4-04 · Request §4.2 and roadmap expansion | P4-AC-05 | L `test_phase4_streaming.py`, lag, partition and sink fixtures; S broker and sink faults; P pilot | Streaming profile and `partition_result` | Verified overload, missing partition, sink gap, separate lag and invalid overcount. Native broker replay and sink recovery open. |
| P4-05 · Request §4.2 and roadmap expansion | P4-AC-06 | L `test_phase4_serverless.py`, trigger and invocation fixtures; S provider integration; P pilot | Trigger profile and platform inventory | Verified trigger coverage, cold-start diagnosis, late success after throttling and missing platform inventory. Provider burst and timeout reconciliation open. |
| P4-06 · Request §4.2 and roadmap expansion | P4-AC-07 | L `test_phase4_edge.py`, enrollment and upload fixtures; S client integration; P fleet pilot | Edge profile and sync inventory | Verified buffered work, skew, late receipt and absent enrollment. Representative cohorts, sampling and region/version validation open. |
| P4-07 · Request §4.3 and roadmap reliability gates | P4-AC-08, P4-AC-09 | L `test_phase4_adapter_contract.py`, `test_phase4_reliability.py`, pilot and Phase 3 suites; S fault scorecards; P independent pilot | Profile registry, reader, scheduler and scorecard | Direct and Collector each 18/18 expected verdicts, zero false passes/failures, six expected insufficient. Receiver restart and Phase 3 contracts exercised. RG-02/05 open. |
| P5-01 · Request §5.1 and roadmap governance | P5-AC-01 | L `test_phase5_operations.py` and controls inspection; S target fault dashboards | Managed ingress telemetry, run store, status CLI/HTTP | Verified overdue finals, source errors and persisted ingest/drop freshness. Rule failure category implemented at scheduler stage boundary. Target counters and alarm operation open. |
| P5-02 · Request §5.1 and roadmap governance | P5-AC-02 | L `test_phase5_access.py` and policy inspection; S/P IAM and isolation | Governed identity, scoped reads and source binding | Verified local scope denial, evidence capability and root binding. Target principals, TLS, filesystem ACLs and isolation review pending. RG-04 open. |
| P5-03 · Request §5.1 and roadmap governance | P5-AC-03 | L `test_phase5_access.py`, canary and audit inspection; S source/destination review | Managed OTLP projection, safe errors and SQLite audit | Canary absent from managed capture, replayed result and evaluator/inbox files. Audit captured one evidence grant and two denials. Upstream and external-destination redaction and audit review pending. |
| P5-04 · Request §5.1 and roadmap release verification | P5-AC-04, P5-AC-05 | L `test_phase5_lifecycle.py`, rollback/restore and integrity; S/P target recovery | Managed lifecycle, SQLite backup/restore and operational config versions | Verified restore with deletion reconciliation, issue holds, shared capture protection, previous-config reactivation and replay. Coordinated source/inbox backup and target recovery require a drill. |
| P5-05 · Request §5.2 and roadmap performance and cost | P5-AC-06 | L measured harness; S representative load; S/P cost inputs and operating budgets | `pilot.profile_demo` and operator cost worksheet | Four local benchmark settings measured. Operator budgets, target workload/host, rate data and representative target results pending. RG-03 open. |
| P5-06 · Request §5.3 and rollout constraints | P5-AC-07, P5-AC-08 | L `test_phase5_shadow.py`, demo and inbox; S/P operator shadow sign-off and user authorization | Operator materials, shadow mode and rollout register | Local threshold preview, explicit test delivery, 12 Collector-demo receipts and rollback verified. Operator review and authorization pending. Paging disabled. |
| P5-07 · Request and attached development workflow | P5-AC-09 | L RED/GREEN/refactor execution records, full tests, requirements and Clean Code audits; S/P gate records | Increment evidence below and verification audit | Requirement and code quality evidence documented. Target gates remain pending. |

The user explicitly approved the combined PRD, technical design, and incremental test plan and directed that live paging stay disabled. No deviations are recorded. Operator decisions and target evidence remain in the rollout register.

### Increment 1 evidence

- Acceptance RED — `tests/test_phase4_api_queue.py`, five cases failed at public registration because only the legacy pilot definition was supported. The subsequent loopback retry case failed at the missing mixed-workload API.
- Component RED — `tests/test_phase4_adapter_contract.py`, six cases failed at the missing profile adapter primitives.
- GREEN and regression recheck — `python -B -m pytest -q -p no:cacheprovider --basetemp captures/.phase45-mixed-recheck tests/test_phase4_api_queue.py tests/test_phase4_adapter_contract.py tests/test_phase3_run_store.py tests/test_phase3_schedule.py --tb=short` passed 28 tests in 76.45 s. An earlier GREEN attempt exposed direct legacy snapshot callers that did not supply a definition, corrected by retaining the legacy decoder default. The real HTTP acceptance and separate frozen mixed evaluation cases passed. Unified transport coverage and additional queue fault checks remain part of the release increment.

### Increments 2–6 evidence

- Acceptance RED — The five profile files in the test plan failed their 19 cases at public registration with `Unsupported workload profile`.
- Component RED — The schedule fold/gap and sink overcount cases in `test_phase4_adapter_contract.py` failed at the missing schedule and partition primitives.
- GREEN — The five profile files and shared component file passed **27 tests in 46.23 s** with `--basetemp captures/.phase45-expansion-green`. The later real microservices boundary probe established RED at the missing service harness and passed after loopback entry and dependency servers were added.

### Increment 7 evidence

- Acceptance RED — `test_phase4_reliability.py` reported seven failures at the missing scorecard command and profile transport. Component RED — the distinct verdict/count test failed at the missing scorecard module.
- GREEN — the initial eight cases passed in **4.53 s**, including a deliberately false-pass verdict. Later RED/GREEN corrections covered the unavailable recovery mode and a missing scheduled revision in the audit. Receiver recovery GREEN passed in **6.86 s**. Real Collector profile parity passed after handling a successful nonempty OTLP acknowledgement.
- Review RED/GREEN — a late conflicting inventory record originally degraded a valid mixed result. Freezing intake independently corrected it. A second test found nested API and completion verdicts could be final-looking in a provisional result. Both are now withheld until the final revision.

### Increments 8–10 evidence

- Operations and access RED — four acceptance failures at missing status, role policy and managed receiver, plus a component failure at missing source-root validation. GREEN — **15 passed in 20.15 s** including the Phase 3 operator and run-store regressions.
- Lifecycle RED — three failures at missing CLI backup/config and missing lifecycle component. GREEN — **3 passed in 10.65 s**. Shared-capture retirement failed at the missing managed-root interface before implementation and passed with the lifecycle suite (**4 passed in 14.23 s**).
- Shadow and capacity RED — dispatch incorrectly delivered in disabled mode, and the demo and benchmark were absent. GREEN — **3 passed in 7.96 s**. After refactoring measurement and report responsibilities, the shadow and reliability files passed **12 tests in 17.86 s**.

### Increment 11 and final audit

- Collector-enabled full suite — `python -B -m pytest -q -p no:cacheprovider --basetemp captures/.phase45-final tests --tb=short` passed **108 tests in 215.98 s** with Collector v0.167.0.
- The augmented managed-persistence canary and evidence audit recheck passed **3 tests in 5.79 s**.
- The [final verification audit](phase45_audit.md) records the requirement-by-requirement results, capacity measurements, recovery observations and passing local Clean Code review. [Production gates](phase45_rollout_gates.md) remain pending. Paging remains disabled.

## Rollout gate acceptance planning

The user approved the [rollout acceptance test plan](rollout_acceptance_test_plan.md) and specified that paging stay disabled. The [execution record](rollout_acceptance_results.md) tracks the new local runs and target blockers. The Phase 4/5 audit and gate register retain prior evidence.

| Requirement and source | Proposed acceptance IDs | Verification and existing interfaces | Evidence status |
| --- | --- | --- | --- |
| RG-01 · Rollout register, roadmap reliability gate | RG-AC-01A | Staging objective review and per-profile reconciliation with native inventories | Verified for all six designated staging workloads. The owner approved v1 targets and confirmed SQLite evidence-only sync for offline/edge. Thirteen sample finals matched the independent evidence and replayed exactly. |
| RG-02 · Rollout register, P4-01 through P4-07 | RG-AC-02A, RG-AC-02B, RG-AC-02C | Local adapter and replay regressions, native staging faults, real-workload pilot ledger and profile audit | See the [RG-02 audit](rg01_rg02_verification.md). Target faults, representative queue timing and independently labeled real-workload pilots remain open. |
| RG-03 · Rollout register, P5-05 | RG-AC-03A, RG-AC-03B | Staging load, soak and backfill through the deployed path. Staging/production usage and cost reconciliation | Four local probes matched 1,770/1,770 expected results. Approved budgets, rate inputs and representative measurements pending. |
| RG-04 · Rollout register, P5-02 through P5-04 | RG-AC-04A, RG-AC-04B | Staging governed HTTP, source, storage and deployment identity tests. Canary, retention and audit checks. Production policy review | Local scoped pagination/comparison acceptance and redaction/deletion regressions passed. Target privileges, isolation and data-lifecycle checks pending. |
| RG-05 · Rollout register, P5-01 and P5-04 | RG-AC-05A, RG-AC-05B, RG-AC-05C | Staging fault, outbox, restore, replay and rollback checks using public CLI and health views. Approved production deployment recovery exercise | Local recovery and rollback passed. Restored evaluator and test inbox reconciled one durable receipt. Coordinated target recovery, rights, objectives and timings pending. |
| RG-06 · Rollout register, P5-06 | RG-AC-06A, RG-AC-06B | Staging rehearsal and test receipts. Real-workload shadow comparison and named operator review | Each local demo recorded 12 receipts and identified the deliberately loose candidate’s false-pass case. Target feed, labels, review interval, tuning and sign-off pending. |
| RG-07 · Rollout register, P5-06 | RG-AC-07A, RG-AC-07B | Safe-shadow tests, release checklist and explicit production authorization | Paging disabled. Prior gates, destination review and user authorization pending. |


### Integrated local rollout evidence

The [historical local verification and target evidence handoff](rollout_local_verification.md) records the six fixture configurations, 120 passing tests, 144 exact replays, and capacity and recovery measurements. The [current RG-01 and RG-02 audit](rg01_rg02_verification.md) records the staging workload review and correctness evidence. RG-02 through RG-06 remain pending. RG-07 is disabled.
