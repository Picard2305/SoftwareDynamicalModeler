# sdmodeler 0.2.0 — Functional specification (PRD)

**Revision:** proposed 1.0 · 2026-12-30
**Status:** Draft for explicit owner approval; functional scope and design not yet approved.
**Source:** [Stage 1 behavior discovery](queueing_behavior_specification.md), owner-supplied general workflow, [development process](development_process.md), [Implementation Assignment V6](specifications/implementation_assignment_v6.txt) as applicable to research evaluation, and current package source inspected in Stage 1.

## 1. Problem, intended users and value

A generic sparse dynamical equation can fit queue telemetry yet violate known queue boundaries and perform poorly on unseen workload schedules. The first queueing capability must provide a small deterministic mechanistic baseline that a researcher can use independently of sparse identification. Developers should be able to supply initial state, arrival profile, and configured or learned service capacity without constructing the software experiment; testers should be able to calculate its behavior independently and audit the evidence. The new functionality must be additive, not change existing API conventions or reinterpret historical results.

Success means mathematically verified computation for a defined model and a separately testable evaluation contract. It does not mean proven predictive accuracy for actual queueing systems. Historical exploratory results motivate the work; they do not set a new release-performance threshold.

## 2. Scope and terminology

In scope for 0.2.0: deterministic reflected fluid waiting-depth approximation, one work-conserving station, unbounded buffer, constant effective nonnegative service capacity over a forecast; piecewise-constant admitted-work input, including explicitly labeled schedule proxies; scalar step, time-aligned simulation, fluid accounting; configured and duration-based training/calibration capacity; independent fixed-grid evaluation, training normalization, diagnostics and explicit failure status; synthetic verification, installed-package integration and documentation.

A job-equivalent is the unit of q; fractional depths are allowed. Arrival and capacity rates are jobs/s, time is elapsed seconds. q is an approximation to waiting depth, excludes in-service occupancy, and lacks residual service time. Actual queue Q changes at enqueues and service starts (and supported cancellations), not completions. Fluid outflow is not observed job completion. Exact discrete FIFO, arrival/event reconstruction, clock synchronization, live telemetry ingestion, service-calibration campaigns, unknown-arrival forecasting, stochastic waiting-time distributions, finite queues, multiple workers, changing capacity, networks, hybrid sparse regression, and changes to original analysis scripts/CLI are outside this increment. QUE-013–016 retain their previous roadmap meanings (stochastic/uncertainty/network/hybrid) and are not requirements of 0.2.0.

The historical reproduction gate QUE-011 is distinct from the software-verification gate: do not run any historical replay, pilot or confirmatory experiment under this specification alone. The proposed core can be released with an explicit historical-reproduction BLOCKED status only if the owner approves that release limitation; no claim that QUE-011-AC-02 has passed. Full empirical validation would be a subsequent authorized task.

## 3. Behavioral journey

1. The caller supplies a known schedule of arrival rates per interval and an initial fluid state. The schedule meaning is either admitted input (prescribed), configured-arrival proxy, or observed admitted schedule retrospectively available for known-input evaluation.
2. Supply a configured service rate or estimate one from eligible training or independent calibration durations. Freeze the estimated model and evaluation normalization before using held-out observations.
3. Predict the depth and flow diagnostics on the requested grid. Arrival rate at index k governs [t_k,t_(k+1)); no future observed queue or completions enter simulation.
4. For evaluation, supply observed depths, independent eligibility evidence and matching fixed-grid predictions. Inspect errors, peaks, recovery and failures. No automatic claim of scientific accuracy or suitability for real operations.
5. Use the documented mathematical fixtures for verification; historical comparison and new experiments require the separately authorized research process.

## 4. Requirements and acceptance criteria

IDs below are stable. Stage 1 QR rules map to QUE identifiers. Criteria are observable behaviors, not completed tests. Proposed evidence methods are indicated per criterion; detailed test design and planned file references are in the [technical specification](queueing_technical_specification.md) and [traceability record](requirements_traceability.md#queueing-module-020--proposed-requirements-and-traceability).

### QUE-001 — Deterministic reflected simulation

**Source:** QR-001, QR-005; Stage 1 §§4–6  
**Requirement:** Return reproducible fluid waiting-depth predictions at every requested boundary, including the initial condition.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-001-AC-01 | Given q0=10, dt=1, rate=25 and capacity=18, one step returns depth 17, in jobs. | AT, analytical |
| QUE-001-AC-02 | Given q0=10 and rate=capacity=18, one second returns 10; given q0=10, rate=0, capacity=0, returns 10. | AT |
| QUE-001-AC-03 | Repeated calls on identical inputs give identical values, do not mutate inputs and return the initial state at the first timestamp; fractional q0=0, rate=2.5, capacity=1, dt=.5 gives .75. | AT, property |

### QUE-002 — Reflect at empty boundary

**Source:** QR-001, QR-005; Stage 1 §§4–6  
**Requirement:** Enforce nonnegative modeled occupancy and proper drainage without banking unused service.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-002-AC-01 | q0=3, rate=10, capacity=18, dt=1 returns 0; q0=0 at same rates remains 0; q0=10 returns 2. | AT |
| QUE-002-AC-02 | Across valid bounded generated inputs, depth is nonnegative; increasing arrivals or initial depth cannot decrease depth; increasing capacity cannot increase it, within specified tolerance. | property, analytical |
| QUE-002-AC-03 | Empty queue, t=[0,1,2], rates=[0,30], capacity=18 returns [0,0,12]; capacity from first interval does not carry forward. | AT |

### QUE-003 — Changing arrival profiles

**Source:** QR-003, QR-005; Stage 1 §6  
**Requirement:** Support piecewise-constant input schedules with one rate per half-open interval; never shift the rate index.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-003-AC-01 | For t=[0,1,2], rates=[0,30], capacity=18, q0=0, trajectory is [0,0,12]. | AT |
| QUE-003-AC-02 | For t=[0,30,60,90], rates=[8,22,8], capacity=18, q0=0, boundary depths are [0,0,120,0]; analytical within-interval empty time is 72 s, not a sampled observation at 72 s. | AT, analytical |
| QUE-003-AC-03 | Given times [0,1,2], rates [10,25], capacity 20, and q0=0, depth is [0,0,5]; a mismatched rate count is rejected. | AT |

### QUE-004 — Fluid flow conservation

**Source:** QR-004; Stage 1 §§4.1,7  
**Requirement:** Expose interval arrival work, available capacity, effective removal and unused service, and assess independently supplied flow records as fluid diagnostics; distinguish from exact discrete conservation.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-004-AC-01 | q0=3, lambda=10, mu=18, dt=1 returns next depth 0, arrival work 10, capacity 18, removal 13, unused 5; q0=10, lambda=25 gives depth 17, removal 18, unused 0. | AT, analytical |
| QUE-004-AC-02 | Independent generated reference flow satisfies balance, capacity bounds, work-conserving removal and unused capacity relationship; perturb recorded removal, queue endpoint or unused capacity to create a visible violation. | AT, property, analytical |
| QUE-004-AC-03 | Documentation explicitly distinguishes fluid removal from real waiting departures (service starts), and a busy worker with zero waiting queue is not a modeled individual job. | manual, analytical |

### QUE-005 — Configured service capacity

**Source:** QR-002, QR-006; Stage 1 §6  
**Requirement:** Allow explicitly configured nonnegative constant capacity, including outage.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-005-AC-01 | Configured 18 jobs/s is used unchanged; configured 0 with q0=10, rate=5, dt=1 gives 15; configured 55 ms reference is 1/.055 jobs/s when caller supplies that value. | AT |
| QUE-005-AC-02 | Rate source is identified as configured; no evidence of measured capacity is implied. | AT |

### QUE-006 — Training-based capacity estimation

**Source:** QR-006, QR-007; Stage 1 §6; V6 §12  
**Requirement:** Estimate constant capacity as reciprocal of pooled arithmetic mean of valid complete positive durations in seconds, retaining designated training provenance and measured/inferred distinction.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-006-AC-01 | Durations [.04,.05,.06] estimate 20 jobs/s; repeated durations [.05,.05] estimate 20, not mean reciprocal; return count, mean and source label. | AT, analytical |
| QUE-006-AC-02 | Only declared training/calibration executions enter estimation; unrelated or duplicate run IDs, censored or invalid durations are rejected. Measured and inferred estimates are separately labeled. | AT |
| QUE-006-AC-03 | Empty, nonpositive, NaN, infinite or unrepresentable duration/estimate produces a clear failure and no estimate. | AT |

### QUE-007 — Input and numerical safety

**Source:** QR-002; Stage 1 §§5,6  
**Requirement:** Reject negative, missing, unsupported, nonfinite or shape-inconsistent inputs; fail closed on nonfinite arithmetic.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-007-AC-01 | Negative q/rate/capacity, dt<=0, NaN/Inf, boolean/string/complex numeric values and incompatible shapes raise ValueError or TypeError according to technical contract; no clipping of input. | AT, unit |
| QUE-007-AC-02 | An arithmetic overflow (e.g., rate=1e308, dt=2) raises OverflowError rather than a plausible finite forecast or nonfinite output. | AT, unit |
| QUE-007-AC-03 | Duplicate or descending timestamps, empty axis and missing rates fail; a singleton time with zero interval rates returns [q0] and no interval diagnostic rows. | AT |

### QUE-008 — Irregular time grid

**Source:** QR-003, QR-005; Stage 1 §6  
**Requirement:** Integrate each actual positive duration, including subsecond values, with no resampling.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-008-AC-01 | t=[0,1,3,3.5,5], rates=[10,25,0,18], capacity=18, q0=0 gives [0,0,14,5,5]. | AT, analytical |
| QUE-008-AC-02 | A constant-rate step of length 1 agrees with two steps of length .5 within tolerance, including a boundary-crossing case; balanced huge rates retain q0=1 for lambda=mu=1e16 at dt=1. | property, analytical |

### QUE-009 — Trajectory diagnostics

**Source:** QR-008, QR-009; Stage 1 §§6,8; V6 §§5,11,15  
**Requirement:** Evaluate aligned complete uniform-grid trajectories (including sparse comparator outputs) with explicit normalizer and diagnostics, never reinitialize or clip forecasts.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-009-AC-01 | t=[0,1,2], actual=[0,4,6], predicted=[0,2,8], scale=4 gives MAE=2, RMSE=2, NRMSE=.5, max absolute error=2, peak error=2 and peak-time error=0. | AT, analytical |
| QUE-009-AC-02 | With actual or predicted tied sampled peaks, the earliest timestamp wins; peaks include t0, errors and negative predictions exclude t0; a negative comparator forecast is scored as supplied and counted. | AT |
| QUE-009-AC-03 | Given recovery start 1 s, threshold baseline+epsilon=0, hold duration 2 s and t=[0,1,2,3,4], depths [4,1,0,0,0], recovery is at 2 s (elapsed 1 s); [4,0,1,0,0] is not demonstrated by end of horizon; no recovery configuration gives NOT_APPLICABLE. | AT |
| QUE-009-AC-04 | With frozen scale 10 and relative divergence threshold .2, first absolute error strictly above 2 at t=2 is divergence at 2 s elapsed from t0; no crossing is explicitly NOT_REACHED (not a fabricated event). | AT |

### QUE-010 — Forecast isolation

**Source:** QR-007, QR-008; Stage 1 §8; V6 §§3,6,15  
**Requirement:** Keep observed values, completions and evaluation eligibility outside forecast inputs; reject evaluation of training IDs under held-out protocol.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-010-AC-01 | Changing held-out observations/completions cannot change the fixed capacity, scale or trajectory; only metrics change; forecasts require no future state/terminal events. | AT, integration, inspection |
| QUE-010-AC-02 | A run ID or workload-realization ID shared with training is rejected for held-out evaluation; duplicate/mismatched fit cohort identities are rejected; no claim that IDs alone ensure genuine split integrity. | AT, integration |

### QUE-011 — Historical benchmark readiness

**Source:** QR-010; Stage 1 §§2,8–10; V6 §§2,15,18–20  
**Requirement:** Document synthetic mathematical verification and historical reference methodology; do not execute historical replay or claim new empirical accuracy without separate authorization, verified data and protocol.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-011-AC-01 | Verification records cite source commits, fixture status and corrected k-1 convention, list five historical comparators and distinguish observed-scale historical NRMSE from training-normalized primary results; historical numbers are not code constants or release thresholds. | manual, analytical |
| QUE-011-AC-02 | If historical reproduction is separately authorized, reconcile provenance, verify exact inputs/build and run eligibility; compare on a common grid, record per-run results/failures, and label exploratory. Until then scientific reproduction remains BLOCKED, not PASS. | conditional manual, scientific verification |

### QUE-012 — Additive compatibility

**Source:** QR-010; Stage 1 §§2,5; package README/pyproject  
**Requirement:** Import queueing as an installed public subpackage with no numerical or behavioral regressions in existing API; preserve the research package pin pending separate integration approval.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-012-AC-01 | Fresh built wheel installs outside source checkout, imports declared queueing names and performs a synthetic forecast; prior sdmodeler imports remain present; pip check passes. | integration, manual |
| QUE-012-AC-02 | Existing package tests and applicable research regressions pass or pre-existing failures are documented and submitted for disposition; no changes to existing RK4 input index, normalized_rmse, CLI or lifecycle rules. | regression, inspection |

### QUE-017 — Input and model provenance

**Source:** QR-003, QR-006, QR-007; Stage 1 §§4,8  
**Requirement:** Declare schedule semantics, units and known-input/proxy status and report frozen capacity provenance; never present known schedules as unknown-demand predictions.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-017-AC-01 | Forecast exposes time/queue units, input label (admitted schedule, configured proxy, retrospective observed admitted schedule), schedule identity, and capacity provenance; unsupported input label is rejected. | AT |
| QUE-017-AC-02 | Documentation distinguishes offered, accepted, enqueued, service started and completed events; simulation does not reconstruct, admit, reject or process individual jobs. | manual |

### QUE-018 — Training-only normalization

**Source:** QR-007–009; Stage 1 §8; V6 §§5–6  
**Requirement:** Use run-balanced population SD from designated training episodes and same frozen cohort for new primary NRMSE; undefined scale stays undefined, no arbitrary fallback.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-018-AC-01 | Training run A=[0,2], B=[4,4,4,4] yields run-balanced mean 2.5, variance 2.75 and SD sqrt(2.75); equal run weighting rather than pooled weighting; record counts, IDs, preprocessing and intervals. | AT, analytical |
| QUE-018-AC-02 | Scale <= configured tolerance (default 1e-12 jobs) yields undefined NRMSE but valid MAE/RMSE; missing or invalid scale must not fall back to observed-test SD. | AT |
| QUE-018-AC-03 | Frozen training scale is unchanged by test data; mismatched cohort provenance is rejected when evaluating the estimated-capacity model; historical normalization remains a separate, unmodified routine. | AT, integration, inspection |

### QUE-019 — Evaluation eligibility and failures

**Source:** QR-008, QR-009; Stage 1 §8; V6 §§5,7,15  
**Requirement:** Score only complete aligned, eligible fixed-grid runs; return explicit statuses/reasons for ineligible evidence, numerical failure or insufficient forecast samples.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-019-AC-01 | Missing, different or duplicate timestamps, missing/nonfinite actual values, irregular grid or explicitly ineligible clock/lifecycle data do not produce primary scores. No trimming/interpolation or invented observations. | AT |
| QUE-019-AC-02 | Prediction overflow/nonfinite/missing predictions are classified separately as prediction failure, with first known failing time and reason; do not discard attempted runs or substitute a shorter horizon. | AT |
| QUE-019-AC-03 | For t=[0] or zero forecast samples, primary scores are NOT_APPLICABLE; run failure and unassessed evidence remain distinct; genuine application failure is reported as its own category. | AT |

### QUE-020 — Verification and release documentation

**Source:** Workflow §§6–8; Stage 1 §10  
**Requirement:** Document the public contract, independent mathematical verification, evidence status, limitations and Clean Code review; release requires a requirement audit as distinct from test counts.

| Acceptance ID | Observable acceptance criterion | Verification method |
|---|---|---|
| QUE-020-AC-01 | Review confirms every in-scope acceptance criterion has actual appropriate evidence, no open findings/unapproved deviations, documented platform/test limitations, and all new/changed production and test code has passing Clean Code review. | manual, analytical |
| QUE-020-AC-02 | Readme installed-package example explicitly states fluid assumptions, units, inputs, validation caveats, version and not scientifically validated by synthetic tests; no unsupported release or production-readiness claim. | manual |


## 5. Out-of-scope scientific activities and preserved constraints

For future research use V6's fixed uniform grid, approved horizon/origin, complete independent runs, frozen configurations and training scale, known-input labels, per-run NRMSE and explicit failure/eligibility counts; actual grid observations must be independently established (right-continuous event semantics, validated ordering and clocks). Do not replace original inputs with newly generated workloads under A–C, modify archived artifacts, conflate offered with accepted arrivals, or treat historically inspected data as untouched confirmatory evidence. The core functions do not verify the provenance of caller assertions about run identities or eligibility; they enforce their internal consistency. The research layer remains responsible for validating raw evidence, manifests, immutable archives, workload grouping, instrumentation/calibration and statistical inference.

Do not claim completion of the V6 experimental assignment by shipping this library feature. Historical exploratory reference values in the Stage 1 document are not hardcoded expected metrics and must not be used as a test-data-tuned performance threshold.

## 6. Approval decisions (all proposed, not silently accepted)

| Decision | Proposal for approval |
|---|---|
| D-01 state | Fluid approximation of waiting depth, not exact discrete FIFO nor total unfinished work. |
| D-02 input | Declared known input; admit prescribed admitted schedule, configured proxy and retrospective observed-admitted schedule as distinct labels. |
| D-03 scope | Deterministic single station, no new simulation of discrete lifecycle or variable capacity. |
| D-04 estimator | Pooled reciprocal mean complete service durations, provenance labels, explicit eligibility and declared fit/calibration IDs; no pooling across test runs. |
| D-05 metrics | V6 run-balanced training population scale for new primary evaluation, historical metric separate; earliest sampled peak including t0; errors exclude t0; recovery requires observed-on-grid persistence and is not continuous verification. |
| D-06 time | N-1 interval inputs; finite increasing elapsed seconds, singleton identity; irregular forecast allowed, uniform evaluation required. |
| D-07 benchmark | Mathematical/synthetic verification now; historical reproduction remains blocked pending authorization/provenance; explicitly approve any release with that limitation. |
| D-08 performance | No numerical superiority threshold until an independent experiment is specified with meaningful effect/precision. |
| D-09 integration | Implement on isolated package branch from inspected package main 442737c (revalidate head/working tree before work), leave parent gitlink unchanged until explicit integration approval. |
| D-10 numerical policy | float64, explicit error types, scale-aware arithmetic tolerances and no runtime dependency additions; bounded deterministic pytest property sweeps, no new Hypothesis dependency unless separately agreed. |
| D-11 platform | Verify supported Python 3.13/3.14 where available, prioritize the owner's Windows workflow; any unavailable environment is a recorded release limitation requiring approval. |

## 7. Release and approval gate

No acceptance or production code may be created until the owner expressly approves this PRD, the traceability matrix, technical design and test plan. No performance claim is implied by approval. New or changed requirements require approval and traceability updates. Before release, verify all applicable software requirements through executed acceptance/unit/integration/regression/property tests, independent mathematical checks and manual review. Each Clean Code finding must be corrected and reverified or expressly approved as a deviation. Historical reproduction/confirmatory experiments remain separate; if not run, release is only a mathematically verified fluid capability and needs the explicit limitation in D-07. Do not publish a version or merge changes without the required approval.
