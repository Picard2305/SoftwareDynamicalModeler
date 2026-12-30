# Phases 4 and 5 verification audit

The user approved the combined PRD, design and test plan before production implementation and kept live paging disabled. This audit records local evidence and the limits of that evidence. [Requirements traceability](requirements_traceability.md#phases-4-and-5-requirements-traceability) · [Production rollout gates](phase45_rollout_gates.md)

## Verification results

- Pre-change baseline on Python 3.14.2 and pytest 9.0.2: **50 passed and one Collector skip** in 148.49 s. The skipped real Collector recovery test passed separately in 21.38 s with validated Collector v0.167.0.
- The first complete Collector-enabled implementation run, `python -B -m pytest -q -p no:cacheprovider --basetemp captures/.phase45-full tests --tb=short`, passed **107 tests in 217.50 s**. The final run, `python -B -m pytest -q -p no:cacheprovider --basetemp captures/.phase45-final tests --tb=short` with Collector v0.167.0, passed **108 tests in 215.98 s**. It included the real chained API/queue/OTLP acceptance. The refactored scorecard, recovery and shadow suites also passed 12 tests in 17.86 s. The augmented persistence and evidence-audit assertions passed separately, **3 tests in 5.79 s**, with `--basetemp captures/.phase45-persistence-recheck tests/test_phase5_access.py`.
- Compiled 49 Python files in memory. SQLite `integrity_check` returned `ok` and `foreign_key_check` returned no rows for all 12 evaluator and inbox databases in the six retained demo/benchmark runs.
- The direct and real Collector profile demos each matched **18/18** expected scenario verdicts. Both reported six expected insufficient results, zero false passes, zero false failures, 189 accepted OTLP records and 12 test inbox receipts. All six per-profile scorecards agreed. The initial Collector attempt exposed a nonempty successful OTLP acknowledgement in the harness. The rerun parsed the acknowledgement and passed. [Direct scorecard](evidence/phase45-verification/direct/summary.json) · [Collector scorecard](evidence/phase45-verification/collector-rerun/summary.json)
- The direct receiver restart test induced one failed export, resumed transport in **0.275 s** and produced the first usable result **5.175 s** after confirmed interruption. The separate legacy Collector suite covers early and post-cutoff process outage recovery. The restart measurement concerns the local receiver drill.
- The evaluator backup/restore drill copied a 356,352-byte SQLite backup to a fresh database in 28.4 ms and reproduced all 18 retained Collector finals by replay. The independent lifecycle test exercised deletion reconciliation. [Restore timing](evidence/phase45-verification/restore-drill/summary.json)

## Requirement-by-requirement result

| Requirement | Local result and remaining evidence |
| --- | --- |
| **P4-01** API-backed queue | Local HTTP submission retry, two-child fan-out, SQLite report commit and OTLP correlation joined 4/4 and replayed. Deterministic cases kept acceptance at 4/4 while work fell to 2/4, exercised optional-child failure, caught missing IDs, and checked exact and late receipt boundaries. The shared worker regression suite exercised commit-before-ack, redrive, exhaustion and backlog. Native queue behavior and an independent target cohort remain open. |
| **P4-02** Synchronous microservices | Verified healthy, dropped caller outcome, caller timeout despite downstream success and a partial response. The real loopback entry joined two distinct dependencies, and the client rejected a truncated response. Full target fault drills, including dependency stalls, caller disconnect and retries, remain open. |
| **P4-03** Scheduled batch | Verified independent due inventory, valid and invalid manifests, skipped partition with proof, unknown outcome coverage, and fold/gap expansion. Production scheduler, manifests and retry/deadline reconciliation remain open. |
| **P4-04** Streaming | Verified per-partition output coverage, event-time and processing-time lag, overload, missing partition, sink gap and overcount. Reprocessing and recovery through a real broker and sink remain open. |
| **P4-05** Serverless | Verified logical trigger denominator, diagnostic cold start, late recovery and an absent authoritative platform roster. Provider-specific burst, invocation and timeout reconciliation remain open. |
| **P4-06** Offline/edge | Verified timely buffered upload, original work time, excessive skew, first receipt after cutoff, and missing enrollment coverage. Representative device cohorts, controlled sampling and region/version cardinality remain open. |
| **P4-07** Reliability and compatibility | Shared adapter and direct OTLP paths ran locally for all six profiles. The Collector demo independently compared three cases per profile. Both original pilot contracts and Phase 3 acceptance behavior passed the complete Collector-enabled suite. Real-workload profile coverage thresholds, full vendor-specific fault matrices, and independently labeled target pilots remain open. |
| **P5-01** Visibility | Local stale and overdue finals, publication delay, durable query failure counts, categorized rule errors, rejection and producer drop freshness are exposed. Target producer counters, alert thresholds and alarm ownership require staging evidence. |
| **P5-02** Least privilege and isolation | Governed HTTP reads used exact scope grants, pre-pagination query filtering, separate evidence access, and explicit operations permission. Tested copied evidence links and denied cross-scope/root access. Deployment IAM, TLS, filesystem ACLs, service identities and physical tenant isolation require target access and review. |
| **P5-03** Redaction and audit | Managed receiver rebuilt approved OTLP records before writing. The acceptance case replayed and delivered a fault after sending a canary in disallowed fields. The canary was absent from the capture, evaluator and inbox files in the test, and the result. The audit showed one successful evidence read and two denials. A production propagation scan through upstream Collector buffers, storage, logs and external destinations remains open. Legacy capture files need reviewed migration treatment. |
| **P5-04** Lifecycle and rollback | Verified dry-run protection, unfinished-work holds, last-reference capture deletion, audit history, backup restore with current tombstones, SQLite integrity, previous operational config reactivation and surviving replay. Rule rollback uses the existing version-pin boundary. A coordinated restore of source generations, evaluator and test inbox is an operational drill. Unavailable current deletion state requires the operator-maintained deletion record before restoring older backups. |
| **P5-05** Capacity and cost | Measured the settings below. The operator has yet to supply target workload mix, capacity and cost budgets, effective retention, representative hardware, and billing usage/rates. |
| **P5-06** Operator acceptance and safe shadow | Onboarding, examples, runbook, runnable demo, disabled shadow configuration and rollback are present. Test delivery opted in and a durable test receipt was verified. The local review fixture compares 95% with 75%, exposing a known discrepancy. Target shadow, operator tuning and sign-off, and user authorization remain pending. Live paging is disabled. |
| **P5-07** Specification and review | Increment RED/GREEN and regression checks are recorded in traceability. See the [Clean Code record](#clean-code-review-record) for the review scope and corrections. No deviations were requested or approved. |

## Local capacity and cost evidence

Windows 10 build 19045, Intel x64 with eight logical CPUs, Python 3.14.2, SQLite 3.50.4 and protobuf 6.33.5. The benchmarks used loopback managed OTLP and local SQLite. The demo parity used Collector v0.167.0. Each profile generation used one environment label and its profile key, yielding one or six profile label values across the runs. IDs are recorded in evidence. Each evaluation pass processed up to 128 revision jobs and interleaved bounded list and comparison reads, followed by one evidence read for the threshold review. Each window produces provisional and final revisions.

| Local case | Profiles / rules / finals | Records / wire bytes | Ingest elapsed | Capture / SQLite bytes | Evaluation drain | Usable verdict p95 | Queries |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [Steady, one profile](evidence/phase45-verification/steady-one/summary.json) | 1 / 1 / 30 | 260 / 48,707 | 0.175 s | 78,981 / 458,752 | 2.284 s | 8.184 s, 20 usable | 3 |
| [Steady, six profiles](evidence/phase45-verification/steady-six/summary.json) | 6 / 24 / 720 | 1,890 / 385,306 | 0.969 s | 607,860 / 7,163,904 | 101.914 s | 104.270 s, 480 usable | 25 |
| [Burst, six profiles](evidence/phase45-verification/burst-six/summary.json) | 6 / 24 / 720 | 1,890 / 385,306 | 0.589 s | 607,860 / 7,163,904 | 100.150 s | 102.849 s, 480 usable | 25 |
| [Backfill](evidence/phase45-verification/backfill-300/summary.json) | 1 / 1 / 300 | 2,600 / 489,066 | 0.406 s | 790,756 / 3,325,952 | 136.776 s | 136.166 s, 200 usable | 11 |

Commands used `python -B -m pilot.profile_demo` with separate output directories. The cases used `--mode steady --profile microservices --windows 30 --rules 1`, `--mode steady --windows 30 --rules 4`, `--mode burst --windows 30 --rules 4`, and `--mode backfill --profile microservices --windows 300 --rules 1`. The steady and burst producer pauses were 50 and 10 ms per batch respectively. Measured wall-clock ingest rates include connection and receiver startup overhead. The verdict clock uses synthetic event timestamps. The backfill also advances the scheduler clock to the historical evaluation frontier. WAL samples taken between scheduler batches showed zero retained sidecar bytes in these runs. They do not measure the peak inside transactions. Two-thirds of finals were usable in each case by fixture design. The 24-rule and backfill drains showed a local evaluation bottleneck under repeated reading of capture generations. No target capacity conclusion or cost estimate is recorded. [Capacity and cost worksheet](phase45_operator_runbook.md#capacity-and-cost-worksheet)

## Clean Code review record

- Change reviewed — Phase 4 profiles, Phase 5 operational controls, and the local verification harness.
- Reviewer and date — Coding agent, 2026-12-29 UTC.
- Scope — New and materially changed modules under `evaluator`, `pilot`, and `tests` and new schema migrations. Inspected profile/receipt boundaries, scoring and command dispatch, test destinations, lifecycle transactions and shadow benchmark helpers.
- Automated checks — Python compilation, focused RED/GREEN reruns, full pytest with the Collector, database integrity and local evidence parity.

| Check | Result | Evidence |
| --- | --- | --- |
| Names reveal intent and use the project's domain vocabulary. | Pass | `stage_cutoff`, `child_is_covered`, `partition_result`, `require_run`, `stage_capture_deletions`, `review_threshold`. |
| Functions and modules have clear responsibilities and consistent abstraction. | Pass | Profile calculation, transport, scorecard, authenticated reads and lifecycle have distinct modules. Benchmark ingestion, draining, oracle scoring and threshold review have distinct functions. |
| Control flow, errors and side effects are clear. | Pass | Leaves mutation in store/lifecycle transactions. Source/rule errors and delivery failures persist bounded categories. Scope filters precede aggregation and evidence dereference. Review findings CC45-01 through CC45-04 corrected. |
| Shared rules are expressed once where practical and boundaries clarify responsibilities. | Pass | Shared cohort, receipt, objective, transport and scorecard functions. Legacy dispatch uses the existing calculators and worker. Retention tombstones prevent recreation of expired revisions. |
| Comments explain rationale or constraints. | Pass | UTC fold expansion and receiver redaction are documented at their boundaries. Design and onboarding define cutoff, authorization and scope constraints. |
| Tests clearly show the behavior and expected result. | Pass | Public command fixtures assert exact scores and join values. Loopback tests assert durable SQL outcomes. Governance checks copied links, scoped denial, expired replay and managed file references. |

| Finding | Location and disposition | Evidence |
| --- | --- | --- |
| CC45-01 | Preserve the legacy reader default when a direct caller supplies no rule definition. Corrected. | Phase 3 snapshot checks and 28-test mixed recheck. |
| CC45-02 | Freeze intake before stage cutoffs to prevent a late contradiction from changing a settled mixed verdict. Withhold nested stage verdicts in provisional output. Corrected. | Targeted cutoff and provisional RED/GREEN cases. |
| CC45-03 | Parse OTLP acknowledgements from the Collector even when a successful response has bytes. Corrected. | Live Collector rerun, 18/18 verdicts. |
| CC45-04 | Report an absent revision as a missing result in the scorecard. Separate demo orchestration from measurement and scorecard details. Corrected. | Missing-revision RED/GREEN and 12-test refactor recheck. |

Gate decision — Review checks passed for the local code and tests reviewed. Target evidence and incomplete fault coverage remain tracked by requirement and rollout gate.
