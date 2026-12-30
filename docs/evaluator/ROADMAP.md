# Roadmap for a cross-architecture telemetry evaluator

## Product and scope

Build a program that takes telemetry about a workload and answers three questions. Is the workload meeting its objectives? Can we trust the data behind that result? What evidence should an operator examine next? Support scheduled evaluation and historical replay. Give operators the same rule interface across workloads while allowing each workload to define its own unit of work, deadline, and success criteria.

This is a greenfield plan. The proposed first release serves one operations team, uses one telemetry backend, and proves portability on an HTTP monolith and an asynchronous queue worker. Live paging, additional backends, and advanced detectors follow the milestones below. The order assumes the team can instrument or access both pilot workloads.

## Design and build order

```mermaid
flowchart LR
    A[Applications and platforms] --> B[Collectors and source adapters]
    B --> C[Telemetry backend]
    C --> D[Typed backend reader]
    D --> E[Versioned evaluator]
    F[Workload catalog and rule definitions] --> E
    E --> G[Run and evidence store]
    G --> H[CLI, API, and dashboard]
    G --> I[Notification router]
```

Use OpenTelemetry Protocol (OTLP) as the first collection interface and pin the semantic conventions supported by each adapter. Where telemetry is already centralized, use a read-only backend adapter. Use an existing telemetry store for signals and a small relational database for workload metadata, rules, evaluation history, and delivery state. Run the evaluator as one deployable with a CLI and a scheduler until measured load justifies separating workers. Keep source adapters, backend readers, and rule execution behind separate interfaces so changes in one layer can be tested independently. [OTLP specification](https://opentelemetry.io/docs/specs/otlp/) · [OpenTelemetry semantic conventions](https://opentelemetry.io/docs/specs/semconv/)

| Phase | Build | Exit criterion |
| --- | --- | --- |
| 0. Define the evaluation contract | Inventory pilot sources, workload owners, signal gaps, expected volumes, retention, and data access. Agree on user-facing objectives, the definition of eligible work, publication delay, allowable lateness, and the consequence of a bad verdict. Establish workload and evaluator SLOs separately. | Both workload owners sign off on one measurable objective and one data-quality expectation. The team has representative good, bad, slow, and incomplete examples with expected outcomes. |
| 1. Establish telemetry inputs | Configure a collector or connect a backend reader. Normalize stable workload identity, timestamps, units, and signal semantics. Preserve source capabilities and version mappings. Capture deployment markers. Instrument the collector and reader for lag, rejection, and drops. Apply redaction before persistence and set label cardinality limits. | The pilot data conforms to the documented contract. An observable source outage, stale input, schema mismatch, and counter restart each produce the expected quality or calculation result. |
| 2. Deliver an end-to-end evaluator | Implement typed rules for success ratios, latency objectives, completion deadlines, and data freshness. Build the CLI and run database in the [first vertical slice](#first-vertical-slice). | One engine reproduces the expected verdicts and evidence for both pilots. |
| 3. Add scheduled evaluation and operator workflows | Add scheduling, bounded retries, restart recovery, rule rollout, run history, a read API, and a dashboard for evaluation results. Show traffic mix and exposure in deployment comparisons. Implement notification routing, ownership, grouping, and suppression. | Overlapping runs and retries produce one result per revision and one notification per alert transition in the tested scenarios. |
| 4. Expand architecture coverage | Build the adapters and correlation rules for the remaining [workload profiles](#workload-profiles-and-telemetry-experiments). Publish which metrics and conclusions each source supports. | Each adapter passes the shared contract tests, and each supported profile meets the reliability gates. |
| 5. Harden and roll out | Implement the operational controls in [release verification](#release-verification). Run in shadow mode and tune thresholds with operators before enabling paging. | The service meets its capacity and cost targets, passes recovery and isolation tests, and earns operator sign-off. |
| 6. Improve detection | Start with transparent baselines segmented by workload and seasonality. Backtest on historical incidents and quiet periods. Measure alert precision, incident recall, time to detection, and alerts per operator shift. Add dependency attribution and change correlation where evidence supports them. | Each detector meets a pre-agreed alert-quality target on held-out incidents and is versioned, explainable, and independently reversible. |

## Data and evaluation contracts

**Normalized telemetry.** Record workload, environment, source, signal type, event time, observation time, and schema version. Preserve signal-specific fields such as metric kind, units, counter start time, temporality, histogram structure, and trace or span identifiers when available. Use separate per-signal representations. Use stable resource identity across deploys and retain version and instance information for drilldowns. Keep request IDs and message IDs in evidence or correlation storage with access and retention limits. [OpenTelemetry metrics data model](https://opentelemetry.io/docs/specs/otel/metrics/data-model/) · [OpenTelemetry log data model](https://opentelemetry.io/docs/specs/otel/logs/data-model/)

**Rule input.** Version each rule and define workload scope, eligible population, the good-event predicate, window, threshold, source precedence, minimum sample size, freshness, coverage requirements, lateness policy, and owner. Define treatment of cancellations, retries, duplicates, and partial completions where applicable. Use explicit half-open event-time windows and UTC timestamps. Keep local schedules and calendar rules in the workload configuration.

**Evaluation result.** Return the rule and version, scope, exact window, observed value and unit, objective, numerator and denominator where applicable, verdict, data-quality status and reasons, revision or finality, and evidence references. Use separate fields for workload verdict and telemetry quality. A window can pass, fail, lack sufficient evidence, or have no eligible work. Only emit the last outcome when the evaluator has evidence that the source was reporting and that the eligible population was empty. Default incomplete windows to provisional or insufficient under the rule's coverage policy.

**Correctness and replay.** Use per-stream identity and restart-aware counter conversions. Combine compatible histogram observations before computing fleet percentiles. Evaluate threshold-based latency SLIs from compatible buckets or raw measurements and document approximation if the threshold falls inside a bucket. Use an authoritative acceptance count or inventory where possible and a validated estimator when sampled evidence is used for counts. Mark sampled trace or log examples. Give each rule, scope, and window a stable run identity with traceable revisions. Reproduce a result with pinned rules, evaluator version, and frozen inputs or a stored query snapshot. Record the evidence that retention may later remove.

**Alerts and diagnosis.** Compute budget burn as observed bad-event fraction divided by allowed bad-event fraction. Use paired short and long windows with thresholds chosen for the objective and traffic volume. Route telemetry quality alerts independently. Explain probable contributors with evidence links, coverage, and timestamps. Use deployment and topology correlation as evidence of association. [Google SRE Workbook on alerting on SLOs](https://sre.google/workbook/alerting-on-slos/)

## First vertical slice

1. Instrument a monolith that records eligible requests, outcomes, and latency, and a worker that records accepted work, completion time, and terminal outcome. Add a trace or log example for each failure mode.
2. Implement `validate`, `evaluate`, and `replay` commands and a backend reader. Define the input schema, rule schema, result schema, and fixtures before wiring the collector, reader, and evaluator together.
3. Configure one HTTP success rule and one queue deadline rule. Define the queue cohort by acceptance time and finalize only after the latest deadline in the cohort plus the allowed telemetry delay.
4. Replay a healthy period, an API error spike, a queue slowdown with retries, and a collection outage. Verify expected counts, verdicts, evidence, and window finality. Then replay with delayed and reordered data and verify convergence to the expected final results.

## Workload profiles and telemetry experiments

Start with three small applications that perform the same business operation, such as generating a report. Reuse the input data, workload schedules, and expected outcomes so differences in telemetry can be traced to how each application executes the work.

| Starter application | Unit of work and evaluation | Experiment and diagnostic evidence |
| --- | --- | --- |
| Synchronous API in a monolith or modular monolith | Eligible request or transaction. Measure throughput, success, and end-to-end latency by bounded route or operation. | Vary request rate, slow the database, and introduce client timeouts. Inspect process saturation, database latency, module timing, and request traces. |
| Event-driven service or queue worker | Unique accepted message or business operation. Measure timely terminal completion. | Vary arrival rate and worker count. Pause consumers, redeliver messages, and exhaust retries. Inspect backlog growth and recovery, message age, consumer lag, dead letters, and trace links. |
| API backed by a queue | Submitted business operation. Apply the mixed workflow gates below. | Keep the API healthy while slowing workers. Retry submissions and delay completion telemetry. Observe how late evidence affects verdicts. |

Add the following applications during Phase 4 to exercise behaviors the starter applications leave uncovered.

| Expansion application | Unit of work and evaluation | Experiment and diagnostic evidence |
| --- | --- | --- |
| Synchronous microservices | Entry-point request or user journey. Evaluate the journey at its boundary. | Slow a dependency in a fan-out request. Inspect dependency spans, retry amplification, timeouts, downstream errors, and the effect of partial traces on diagnosis. |
| Scheduled batch job | Expected run or partition. Evaluate it when due under its schedule and deadline. | Skip a run or fail one partition. Compare the scheduler inventory with completion events and output manifests. Inspect retries and duration. |
| Streaming pipeline | Event, partition, or output watermark. Measure lag, freshness, and expected output coverage. | Delay events and overload one partition. Compare event-time and processing-time lag. Inspect partition backlog, reprocessing, and sink health. |
| Serverless function | Logical trigger or invocation, chosen for each objective. Measure success and elapsed time. | Send bursts after idle periods and trigger throttling. Inspect cold starts, platform timeouts, and provider delivery and invocation counters. |
| Offline-capable client or edge device | User operation or device cohort. Track when work happened and when it was uploaded. | Disconnect devices and upload buffered telemetry after reconnecting. Inspect upload delay, clock skew, coverage by region and app version, and sampled client errors. |

Use a simulator to generate repeatable workloads with known arrivals, outcomes, and faults. Run the same scenarios where practical against small instrumented applications through the real collector and backend. Keep an independent record of submissions, outcomes, and fault timing in both cases. Compare evaluator output with that record to locate discrepancies in application behavior, telemetry collection, or evaluation. Save the workload configuration, fault schedule, expected verdicts, and observed results so each scenario can be replayed as a regression check.

## Reliability gates for queued and non-queued workloads

Use these as release gates for each supported workload profile. Define the target evaluation delay, telemetry coverage, verdict agreement, and recovery objectives in Phase 0. A profile earns production support after it meets its own targets in replay, an end-to-end fault test, and a pilot with independently recorded outcomes. Include normal operation, sparse work, and the applicable failure scenarios in each profile's fixtures.

| Scope | What the evaluator must get right | Evidence required to ship |
| --- | --- | --- |
| Queued work | Define when a logical operation enters the eligible cohort, when it is due, and which outcomes count as terminal. Track queue wait, processing time, and end-to-end completion separately. Reconcile unique accepted operations with their outcomes. Describe the queue's delivery, acknowledgement, retry, ordering, and redrive semantics in the profile. | Compare with a producer acceptance ledger and durable business outcomes. Exercise duplicate delivery, a crash between a side effect and acknowledgement, retry exhaustion, dead-letter redrive, consumer stalls, growing backlog, and missing completions. Verify that retries neither inflate successful work nor erase deadline breaches. |
| Non-queued work | Define the observable boundary and success conditions for each request, transaction, or scheduled operation. A synchronous success may require a valid response by a deadline, a committed state change, or both. For scheduled operations, derive the expected population from the schedule. | Compare HTTP results with a test client that records timeouts and validates responses, transactions with durable state, and scheduled work with an independently recorded schedule. Exercise slow and partial responses, disconnects, dependency failures, client retries, and a missed scheduled run. |
| Mixed workflows | Measure acceptance and final completion separately. Define completion for workflows that fan out or partially succeed. Preserve correlation across the boundary and record how much work could be joined. | Submit work through an API and verify the accepted cohort against downstream outcomes. Test partial completion, missing correlation, and cases where the API stays healthy while workers fall behind. |
| Evaluator and collection pipeline | Handle delayed, missing, duplicated, and contradictory evidence. Recover scheduled runs and alert delivery after restarts. | Use the public interfaces and real collection path. Interrupt collection, lose a partition, delay outcomes past the lateness limit, and restart the backend and evaluator during a run. Verify that insufficient evidence never produces a pass, replay agrees with live evaluation on the same inputs, and operators can recover missed windows. Test notification redelivery and rule changes. |

For queued work, a missing completion after the deadline counts as a failure when the acceptance record and outcome coverage are both verified. If outcome coverage is uncertain, report insufficient evidence according to the rule's coverage policy. Apply the same principle to a missing response record for a non-queued request. A client-observed timeout is direct evidence of a missed deadline. A gap in the response telemetry calls for a coverage check.

Keep a release scorecard by workload profile and failure scenario. Track agreement with independently recorded outcomes, false passes, false failures, insufficient-evidence rates, p95 time to verdict, and recovery time after an interruption. Require zero false passes in the predefined release fault cases. Compare live pilot rates against the agreed thresholds and retain sample counts alongside rates so sparse traffic is visible. Repeat the reliability suite whenever a rule definition, adapter, or backend query changes. Run changed evaluations in shadow mode before they drive paging.

## Release verification

- **Calculation and adapters** — Hand-computed and golden datasets cover zero traffic, mismatched histogram buckets, reset and overlapping counters, time skew, late points, duplicates, missing partitions, unjoinable spans, partial sampling, time-zone schedule transitions, and schema upgrades. Equivalent fixtures from two signal paths produce equivalent results when their coverage and semantics match.
- **Performance and cost** — Set capacity budgets using measured ingest volume, label cardinality, retained bytes, rules per workload, evaluation frequency, and query fan-out. Load-test burst traffic and backfills. Measure backlog recovery and evaluation delay from window close to usable result.
- **Governance and operation** — Implement least-privilege access, team or tenant isolation where required, and audit history. Verify redaction, evidence-link access, retention and deletion, backup restoration, and configuration rollback. Monitor evaluator lag, query errors, rule failures, dropped telemetry, and stale results. Assign owners for each alert and workload.
- **Product acceptance** — Review known good periods and labeled incidents with operators. Document discrepancies and supported conclusions. Ship a workload onboarding guide, sample rules, an operator runbook, and a reproducible demo.
