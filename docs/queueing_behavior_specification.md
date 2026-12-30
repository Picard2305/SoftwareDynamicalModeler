# Queueing module — Stage 1 behavior discovery

**Target:** sdmodeler 0.2.0 (proposed)  
**Status:** Draft for owner review; Stage 1 only; no implementation authorized  
**Date:** 2026-12-30

## 1. Purpose and problem

A researcher can already fit a sparse ordinary differential equation to queueing telemetry with sdmodeler. Yet a general learned equation need not respect the empty-queue boundary, and a fit to one workload need not predict another. The proposed capability is a deterministic, queue-aware forecasting baseline that can be checked against known mathematics and then compared with telemetry. It should permit a user to change the anticipated arrival schedule, simulate queue buildup and recovery, and assess the predictions without fitting to the observations reserved for evaluation.

The first release should concern one work-conserving service station, constant nonnegative effective capacity during each forecast, an unlimited fluid buffer, and nonnegative piecewise-constant admitted-work input. The fluid state is an approximation measured in jobs, not an integer-valued FIFO simulator. Initial conditions may be nonzero. Stochastic waiting-time distributions, multiple workers, finite buffers and rejection policies, queue networks, changing capacity, and hybrid sparse identification are future work. This proposal does not alter the original V6 experimental assignment or authorize new experiments.

## 2. Sources and evidence inventory

Repository snapshots inspected through GitHub (not a local checkout):

- [Research repository main, a51b1c8](https://github.com/Picard2305/SoftwareDynamicalModeler/tree/a51b1c8a4db09b908230681cbc8b3c165b8158d8). Reviewed [AGENTS.md](https://github.com/Picard2305/SoftwareDynamicalModeler/blob/a51b1c8a4db09b908230681cbc8b3c165b8158d8/AGENTS.md), development process, Zenflow workflow, complete V6 assignment and original process instructions, and the applicable scope, lifecycle, grid and evidence records in [requirements traceability](https://github.com/Picard2305/SoftwareDynamicalModeler/blob/a51b1c8a4db09b908230681cbc8b3c165b8158d8/docs/requirements_traceability.md).
- [Package repository main, 442737c](https://github.com/Picard2305/sdmodeler/tree/442737c708f45a3cfffa20dde4ac1b8e9c538d10). Reviewed tree, README, public exports, packaging and validation implementation. The research repository's sdmodeler gitlink is pinned at 852cd714dc342ba2476ae1064c791573c3b29cb3; it is not automatically equivalent to the current package main or the published PyPI build. The package README identifies the latter build as e34ccf0d214648fe479f82b869c60869a9e987e4.
- [Historical analysis script](https://github.com/Picard2305/SoftwareDynamicalModeler/blob/a51b1c8a4db09b908230681cbc8b3c165b8158d8/runs/analyze_queue_new_arrival_study.py), [historical result](https://github.com/Picard2305/SoftwareDynamicalModeler/blob/a51b1c8a4db09b908230681cbc8b3c165b8158d8/runs/queue-new-arrival-profile-study-002.json), and [experiment README](https://github.com/Picard2305/SoftwareDynamicalModeler/blob/a51b1c8a4db09b908230681cbc8b3c165b8158d8/experiments/queueing_demo/README.md).
- Owner-supplied general software development workflow and historical result attachment (read locally; no raw attachment copied into the repository).
- The research repository paper.tex at the inspected revision describes the general identification workflow and a synthetic CPU demonstration, not the queueing study's paper. It is not independent documentary verification of the queue experiment.

| Observation | Evidence classification | Implication |
|---|---|---|
| Package identifies as 0.1.0; source root is mapped to sdmodeler by setuptools with explicit package list; no queueing directory in inspected tree | Established by source | New work is an additive capability; eventual installed-package discovery requires verification. Do not invent a nested source tree or break existing imports. |
| Existing simulate_forward uses RK4 and u_trajectory[i] at the step ending at index i | Established by source, validation.py | Do not change that existing public convention silently. New interval-based queue behavior must be explicit. |
| Existing normalized_rmse uses observed population SD and substitutes 1 for very small scales; validate_model uses trailing fitting window | Established by source | Cannot call this independent held-out or V6 training-normalized evaluation. Preserve legacy results separately. |
| Historical script uses QueueDepth, ArrivalRate, one-second grid, linear library with state, constant, input, STLSQ threshold .001, Savitzky–Golay window 7/order 2 | Established by source | Preserve when comparing with historical sparse model; do not retune on held-out runs. |
| Historical script checks worker count, clean shutdown, completion/acceptance counts, generator delivery and listener probes | Established by source | These are historical eligibility checks, not universal guarantees of event alignment. |
| Waiting queue depth reconstructed from accepted and completed timestamps by inferring service start as max(acceptance, previous completion) after sorting accepted timestamps | Established by source | Actual service-start events and UTC clock alignment are not established by that reconstruction; compare only where provenance warrants. |
| 55 ms configured workload, three training executions, nine held-out executions (three per A/B/C), zero initial state and known arrival schedule | Established by archived result and analysis source | Historical exploratory reference; not scientific validation of the new package or unknown-demand prediction. |
| Existing traceability approves enqueue as acceptance, FIFO insertion order, service start as worker ownership, terminal failures distinct, unfinished shutdown snapshot not cancellation, fail-closed mapping and overflow handling | Established by approved repository records (prior test evidence, not rerun here) | Retain exact lifecycle semantics for research evaluation; do not overwrite records or expand approved experiment scope. |
| Existing tree contains run configurations and raw historical jobs/telemetry paths | Established by repository inventory only | Data exists at listed paths; availability, hashes, exact fidelity and reproducibility have not been checked in this stage. |
| Historical build/runtime and source revision fidelity, independently measured service capacity, new confirmatory outcomes | Unverified/unavailable in this stage | No claim of replication, service calibration, or confirmatory improvement. |

### 2.1 Historical result provenance

The inspected repository's historical result explicitly applies the input at index k-1 to the interval ending at k. The supplied comparison attachment describes the input at index k instead. These are distinct artifacts, not interchangeable versions of one score. The difference in convention is directly observed; causation of every numerical difference has not been verified by rerunning either analysis.

Equal-weight means of the three archived profile means, using each file's historical NRMSE definition (rounded):

| Comparator | Repository result | Supplied comparison attachment |
|---|---:|---:|
| Empty baseline | 1.323 | 1.323 |
| Reflected, configured capacity | 0.168 | 0.220 |
| Reflected, training-estimated capacity | 0.0784 | 0.1075 |
| Sparse, nonnegative projection | 0.617 | 0.629 |
| Sparse, unconstrained | 0.650 | 0.659 |

Repository reflected estimated-capacity profile means: a = 0.0426555, b = 0.0839163, c = 0.1087133; historical capacity estimated as 17.7354 jobs/s from inverse mean FIFO-inferred duration 0.0563844 s. Configured reference is 1/0.055 = 18.1818 jobs/s. These are historical exploratory scores, normalized using historical evaluation observations (not V6 training-only normalization). Neither file is a new benchmark. Do not average the two artifacts, hardcode their scores, use them as a new performance threshold, or treat them as untouched confirmatory evidence. Reproduction and any new campaign require separate scope, provenance and authorization.

## 3. Intended users and their questions

| Perspective | Desired observable outcome |
|---|---|
| Researcher | Given known input, initial queue and capacity, obtain a repeatable prediction of congestion, peak and recovery; distinguish physical constraints from empirical accuracy. |
| Software developer | Use a queue-specific capability without rewriting the general identification pipeline, existing APIs, telemetry collectors or evaluator; understand units and input conventions. |
| Tester / scientific reviewer | Independently compute small reference examples, verify conservation with an independent oracle, expose incorrect indexing and leakage, and distinguish historical evidence from fresh verification. |

## 4. Vocabulary and modeling boundary

- **Offered, accepted, enqueued, service-started, completed:** different lifecycle concepts. A configured schedule is neither an observed offered stream nor an admitted stream. In the current experimental app, acceptance is the enqueue transition; HTTP 202 acknowledges enqueue, not service completion.
- **Waiting queue Q:** jobs enqueued but not in service. **B:** jobs in service (0 or 1 for one worker). In the general lifecycle description P is accepted but not yet enqueued/dispatched and N = P + Q + B. Exact waiting-state balance uses enqueues and service starts, with cancellations where supported; completions remove jobs from B or N, not Q. Current app does not turn unfinished-at-shutdown into cancellation.
- **q:** deterministic nonnegative fluid approximation to waiting occupancy, measured in job-equivalents. Fractional results are legitimate. The effective removal flow stands for work leaving this modeled state, not observed discrete job completions. At a quiet boundary q can be zero even with a busy worker. This model does not encode residual time of the in-service job, individual waiting time, admission delay, burst order inside an interval, or idle-server startup transients.
- **lambda:** supplied rate in jobs/s, intended as admitted/enqueue flow; known configured schedule is a proxy and must be explicitly labeled as such. A known accepted-arrival schedule supplied retrospectively is an oracle/known-input experiment, not an unknown-demand forecast. Do not infer acceptance from offered counts.
- **mu:** effective constant service/removal capacity in jobs/s, either configured or separately estimated from relevant training or service-calibration data. Capacity differs from realized throughput and idle-inclusive completion rate.
- **Time:** elapsed seconds, strictly increasing finite timestamps. For N time boundaries, N-1 rates describe the half-open intervals [t_k, t_(k+1)). For observed discrete lifecycle states, retain the existing right-continuous convention only when event ordering and grid alignment are established.
- **Model validity:** the equations can be verified mathematically, but empirical usefulness remains dependent on workload, measurement integrity, and resolution.

### 4.1 Mathematical reference behavior (not an implementation design)

Let dt = t_(k+1) - t_k > 0, A = lambda_k dt, C = mu dt. In the proposed work-conserving fluid approximation the amount leaving the modeled queue is D = min(q_k + A, C); unused capacity is C - D. The endpoint is q_(k+1) = q_k + A - D = max(0, q_k + dt (lambda_k - mu)). This is the exact endpoint of the reflected continuous fluid equation for each constant-rate interval, not a general precise solution for arbitrary within-interval arrival timing. Unused capacity is not stored for a later burst.

When q > 0, the fluid derivative is lambda - mu; when q = 0, it is max(0, lambda - mu). With a constant underload and positive q_0, the earliest empty time is q_0/(mu-lambda). At equilibrium the queue remains where it starts. At mu = 0, accepted work accumulates. Conservation refers only to this model; checking it with departures derived solely from the same predicted queue is circular as empirical evidence. For real telemetry, independently validate enqueues, starts, terminals and observation coverage under the existing lifecycle contract.

## 5. Candidate behavioral rules

These discovery IDs are stable discussion references, not approved PRD requirements. Preserve existing REQ/AC/INT/OC records in the research traceability file. Stage 2 will map these IDs to an additive QUE inventory and acceptance criteria; no statuses are being changed here.

| ID | Intended behavior |
|---|---|
| QR-001 | A valid simulated fluid queue never has negative depth. For nonempty fluid queues, the sign and magnitude of the net flow govern buildup or drainage until the boundary. |
| QR-002 | Finite nonnegative initial depth, rates and capacity, and positive elapsed increments are required. Zero rates and zero configured capacity are valid. Invalid or ambiguous inputs fail visibly, never silently repair, sort, clamp or impute. |
| QR-003 | One input rate describes each half-open interval; different interval durations and abrupt changes are permitted; split intervals at known changes, or explicitly label a coarser constant-rate approximation. |
| QR-004 | Valid predicted states conserve the defined fluid flow, with nonnegative effective outflow bounded by available work and capacity; idle capacity does not carry forward. |
| QR-005 | Simulation is deterministic, includes the initial state and produces aligned results for each boundary. More initial work or arrivals cannot lower the next endpoint; greater capacity cannot raise it. Subdividing a constant-rate interval preserves its endpoint within an approved numerical tolerance. |
| QR-006 | Capacity may be independently specified or estimated from complete, positive, finite service durations (proposed inverse arithmetic mean). Do not confuse observed physical duration with inferred duration; report provenance and units. Reject invalid or empty duration sets. |
| QR-007 | Forecasts depend only on the initial condition, fixed capacity and supplied schedule; observations after origin are evaluation-only, including for capacity estimation and normalization. |
| QR-008 | Accuracy is assessed at matched timestamps, excluding observed initialization from forecast error. Nonfinite, missing, misaligned or incomplete forecasts/observations must be reported explicitly; do not silently shorten or fill a horizon. |
| QR-009 | Report MAE, RMSE, declared normalization, peak and peak-time measures, recovery condition if applicable, negative prediction diagnostics for comparators, and conservation diagnostics with units and conventions. Distinguish sampled from event-level peaks and descriptive diagnostics from claim of validity. |
| QR-010 | Existing general identification, validation, telemetry recording and evaluator behavior should remain unchanged by the new additive capability. Historical comparisons preserve their methodology and labels, and any new research uses separately approved protocol. |

## 6. Behavioral examples (BDD)

All examples below are synthetic hand-calculated reference cases. They are not production runs, executable acceptance tests, or observed benchmark scores.

### QR-001/002/004: Flow and reflection

Given a valid single-station fluid queue with the following initial depth and constant rates, when simulated over the indicated interval, then its endpoint, effective removal and unused capacity equal the reference values below.

| Case | q0 jobs | lambda jobs/s | mu jobs/s | dt s | q1 jobs | D jobs | C-D jobs |
|---|---:|---:|---:|---:|---:|---:|---:|
| Overload | 10 | 25 | 18 | 1 | 17 | 18 | 0 |
| Underload | 10 | 10 | 18 | 1 | 2 | 18 | 0 |
| Empty boundary | 0 | 10 | 18 | 1 | 0 | 10 | 8 |
| Drain within interval | 3 | 10 | 18 | 1 | 0 | 13 | 5 |
| Balanced | 10 | 18 | 18 | 1 | 10 | 18 | 0 |
| Service unavailable | 10 | 5 | 0 | 1 | 15 | 0 | 0 |
| Fractional | 0 | 2.5 | 1 | 0.5 | 0.75 | 0.5 | 0 |
| No arrivals, no capacity | 4 | 0 | 0 | 2 | 4 | 0 | 0 |

For the drain case, empty time = 3/8 = 0.375 seconds. Do not claim that sampled observations reveal that exact time.

### QR-003/005: Step changes and irregular grid

Given boundaries [0, 1, 3, 3.5, 5] s, interval rates [10, 25, 0, 18] jobs/s, capacity 18 jobs/s, and q0 = 0,
when forecasting across the complete grid,
then the trajectory at those boundaries is [0, 0, 14, 5, 5] jobs.

Given an empty state and boundaries [0, 1, 2] with rates [0, 30] and capacity 18, when forecasting, then [0, 0, 12] is expected. If the first interval incorrectly takes the next interval's rate, this example fails.

Given q0 = 10, lambda = 10, mu = 18, when advancing one second or two successive half-second intervals under the same rates, then the endpoint equals 2 in either case. For [0, 1, 2], [0, 30], mu = 18, unused first-interval capacity never reduces the next interval's backlog.

### QR-006: Capacity

Given complete service durations of 0.04, 0.05, and 0.06 seconds, when estimating constant capacity by inverse arithmetic mean, then it is 20 jobs/s; the result does not use the mean of reciprocals. Given a configured 55 ms duration, the nominal rate is approximately 18.1818 jobs/s, not a measured capacity. Given no service durations, zero, negative, NaN, infinite, censored or invalid service durations, no credible estimate is returned. Zero capacity is permitted as an explicit scenario, not inferred by dividing by zero.

### QR-007/008: Independent prediction and evaluation

Given capacity learned only from training, a known schedule and initial state, when held-out queue values or completion histories are changed, then the predicted trajectory and fitted capacity remain unchanged. Accuracy scores may change. Evaluation may not reinitialize later in a run.

Given times [0, 1, 2], observed [0, 4, 6], predicted [0, 2, 8], when computing post-origin errors, then MAE = 2 jobs, RMSE = 2 jobs and NRMSE = 0.5 if the frozen training scale is 4 jobs. Peak magnitude error is 2 jobs and sampled peak-time error is 0 seconds. This fixture checks the intended metric, not existing sdmodeler validation.

Given either trajectory lacks a required timestamp or contains a nonfinite value, then the result is ineligible/failed with a reason, not a normal complete-horizon score. Given zero training scale, NRMSE is undefined while absolute metrics remain available.

### QR-009: Boundary cases for metrics

Given two identical maxima at times 1 and 2, the proposed sampled peak-time convention is earliest occurrence; it must be recorded, not inferred silently. Given a trajectory that does not recover within the horizon, no recovery time is invented. Given no defined baseline or transition, recovery is not applicable. For V6 scientific evaluation, use the approved baseline + epsilon and stabilization period, and keep the historical first sample <= 0.5 jobs after recovery phase separate. Negative predictions from a comparator remain visible; they are not clipped by the scorer.

### QR-002/010: Invalid input and compatibility

Examples of invalid forecast input: negative rate/capacity/depth; NaN/infinity; duplicate or descending times; rates whose length differs from the number of intervals; missing data; invalid time units; arithmetic overflow. Reject rather than return plausible but invalid results. Proposed edge behavior: a single finite time with no intervals returns the initial condition only, while a metric requiring forecast samples is not applicable. An empty time axis is invalid. Final exception types, tolerances and supported containers are Stage 4 decisions.

Given an existing caller of sdmodeler general identification or validation functions, when the queueing capability is introduced, then the previous input and output contracts and numerical conventions remain intact.

## 7. Two different conservation claims

The exact discrete waiting balance is Q(t) = Q(0) + E(t) - S_q(t) - C_q(t), for supported lifecycle transitions. The total unfinished balance uses accepted jobs, terminal departures and supported cancellations/aborts. In the current accepted-at-enqueue app P is absent for that atomic transition. A service start transfers work from Q to B; a completion removes it from B. These facts are independent of the fluid formula.

An example with one job accepted and sent immediately into service yields Q = 0 and B = 1 before completion. Completion changes B to 0 while Q remains 0. Counting the completion as a departure from Q would imply Q = -1. The fluid model deliberately lacks the discrete in-service state. Its conservation check cannot validate missing lifecycle events or identify a residual service time. Do not represent the fluid model as an exact conservation law for waiting jobs or as a substitute for lifecycle reconstruction.

## 8. Scientific evaluation behavior to carry into later specification

- Keep a pure prediction input boundary; support known-input schedules, with input semantics and provenance declared. Validation receives observed states and eligibility information separately.
- Keep training, validation and test executions distinct. Freeze capacity, preprocessing, model, normalization and protocol before new confirmatory results. Historical held-out results already inspected are exploratory.
- Compare baseline, configured/estimated reflected and both sparse comparators only under a common approved input convention and evaluation protocol; do not change original general sparse API indexing to make comparisons work.
- V6 primary outcome: common uniform grid with strictly defined origin, horizon and interval; exclude t0; equal weight per forecast sample, equal weight per eligible training run when deriving population SD (ddof=0). For training runs r with n_r samples, compute the overall mean as the mean of per-run means and variance as the mean of per-run mean squared deviations from that overall mean. Use the approved configurable tolerance (default 1e-12 in canonical units); scale <= tolerance makes NRMSE undefined. Preserve historical evaluation-normalized NRMSE as a labeled separate metric.
- Irregular simulation grids may be supported, but do not treat irregular observations as equally weighted for V6 primary NRMSE. A general diagnostic metric must be distinguished from that primary protocol.
- Never invent a grid origin or repair uncertain lifecycle order. Existing traceability requires validated k6 phase-zero activation for the authorized repository-baseline smoke, and clock mapping/eligibility evidence; legacy inferred timing remains comparison-only. No new authorization is inferred from this specification.
- Keep failure reasons and denominators visible: application, workload delivery, telemetry/clock, invalid lifecycle, incomplete horizon, numerical failure; genuine application failure is an outcome rather than ordinary exclusion. Keep raw evidence immutable. Report execution-level inference separately from workload-population inference.
- Current historical metrics motivate a simple baseline; they do not establish expected accuracy on other queues. A new accuracy criterion (effect size or acceptable absolute error) must be agreed before any new confirmatory campaign.

## 9. Decisions for owner review

| ID | Material question | Recommended choice (not yet approved) |
|---|---|---|
| D-01 | State meaning | Approximate waiting-depth fluid state to match historical study; document inability to model in-service occupancy. Alternative: total unfinished fluid backlog would change target and historical comparison. |
| D-02 | Input meaning and provenance | Admitted/enqueue rate conceptually; allow a labeled configured schedule proxy/known input for planning and historical comparisons. No silent switch to observed accepted or offered input. |
| D-03 | Scope | First increment: deterministic single-station constant capacity, interval-based simulation, duration-based capacity estimation and metric support; defer discrete event simulation, variable capacity, network and sparse hybrid. |
| D-04 | Estimator | Inverse arithmetic mean of valid independently measured or explicitly labeled training-inferred durations; raw event reconstruction, calibration execution and workload-dependent estimates remain separate. |
| D-05 | Metrics | Use V6 training-only run-balanced normalization for new scientific primary results; historical NRMSE separately labeled; earliest tied sampled peak, recovery with prespecified semantics, explicit failures. |
| D-06 | Grid | Positive strictly increasing seconds; N-1 interval inputs, initial sample present, one-timestamp identity allowed; irregular forecasts supported but uniform fixed grid for scientific primary NRMSE. |
| D-07 | Benchmark scope | Deliver synthetic mathematical verification first. Historical reanalysis and fresh independent science are separately authorized; reconcile artifact provenance and inspect raw inputs before attempted reproduction. |
| D-08 | Claim threshold | Do not commit to a historical numeric target or superiority claim yet; decide meaningful error/effect and design before testing new confirmatory outcomes. |
| D-09 | Integration boundary | Stage 2/4 should confirm target package revision and submodule relationship; preserve existing traceability and add queue-specific records, not alter inherited requirement evidence. |

## 10. Handoff and exit gate

- Behavior discovery draft: complete for review; shared understanding is pending owner decisions D-01–D-09.
- Source inspection and manual mathematical examples: completed at the stated review scope. Raw-run verification, local working-tree baseline, full historical fidelity, package installation and independent model accuracy remain unverified.
- No production code, test code, experiment, confirmatory data inspection, agent delegation, or changes to existing requirements traceability. No RED/GREEN claim. The existing documented test results are not this stage's results. Clean Code production/test review is not applicable to a documentation-only stage; the eventual completion gate remains mandatory.
- Stage 2 after review: create PRD and stable acceptance IDs; Stage 3: extend traceability without overwriting existing entries; Stage 4: technical design and detailed test plan. Obtain explicit design/test-plan approval before any implementation. No new historical replay or test campaign without the applicable authorization.
