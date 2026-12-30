# sdmodeler 0.2.0 — Technical specification, architecture and test plan

**Revision:** proposed 1.0 · 2026-12-30  
**Status:** Design proposal only; implementation and tests explicitly held pending approval.  
**Inputs:** [PRD](queueing_prd.md), [Stage 1](queueing_behavior_specification.md), [requirements traceability](requirements_traceability.md#queueing-module-020--proposed-requirements-and-traceability), V6, existing package conventions.

## 1. Architectural aim and repository boundary

Choose the smallest architecture that protects the known mathematical structure. The queueing module is a side-effect-free numerical component, separate from sparse identification, data acquisition, experiment orchestration and evaluator/notification systems. It makes no network calls and reads/writes no files. Scientific provenance is represented in explicit values, not inferred from a global context. A caller remains responsible for proving identity, clock integrity and eligibility of real runs.

Inspected package repository: [Picard2305/sdmodeler at 442737c708f45a3cfffa20dde4ac1b8e9c538d10](https://github.com/Picard2305/sdmodeler/tree/442737c708f45a3cfffa20dde4ac1b8e9c538d10). It maps source root "." to package "sdmodeler", explicitly lists sdmodeler, sdmodeler.data and sdmodeler.identification in setuptools, and uses pytest tests/ discovery. Research parent contains a gitlink pinned at 852cd714dc342ba2476ae1064c791573c3b29cb3. This design proposes the inspected *package main* revision as implementation base, not the parent gitlink. Before starting, confirm actual repository head and ownership, record revision and dirty status, preserve user changes, rerun existing baseline tests, and ask approval if a rebase, divergent checkout, or parent pin change is required. Do not change the research pin under this proposal. No package release/tag/upload or main merge is preauthorized.

Proposed package repository layout (actual source root, not an extra nested sdmodeler directory):

```text
sdmodeler repository/
  __init__.py                       # existing general public API unchanged
  validation.py                     # existing sparse validation unchanged
  pyproject.toml                    # add sdmodeler.queueing to explicit packages
  README.md                         # new example, assumptions and API
  CHANGELOG.md                      # changelog entry only; no publication
  queueing/
    __init__.py                     # exports only declared queue API
    reflected.py                    # steps, trajectory, schedule and fluid accounting
    capacity.py                     # capacity and duration provenance
    validation.py                   # normalization, fixed-grid scorer, conservation
    _inputs.py                      # small shared scalar/vector validation helpers
  tests/
    acceptance/
      test_queueing_reflected.py
      test_queueing_capacity.py
      test_queueing_validation.py
    unit/
      test_queueing_reflected_unit.py
      test_queueing_capacity_unit.py
      test_queueing_validation_unit.py
      test_queueing_inputs_unit.py
    property/
      test_queueing_invariants.py
    integration/
      test_queueing_workflow.py
      test_queueing_installation.py
      test_queueing_compatibility.py
```

The planning docs and eventually queueing_verification_report.md live in research-parent docs/. No copies of benchmark output or historical raw data in the package. Use existing NumPy and Python standard library (dataclasses, enum, math) and existing pytest dev dependency; CPU only. No new general abstraction, optimizer, scipy integrator or BDD framework. Property checks implemented with deterministic parameterized and seeded tests (consider Hypothesis only with explicit dependency approval). Python 3.13+ as current package declares; verify 3.13 and 3.14 on available platforms and document actual results. Windows PowerShell commands are provided below; Linux CI is complementary, not a substitute for Windows verification.

## 2. Dependency and responsibility diagram

```mermaid
flowchart LR
    C[Configured capacity] --> F[Reflected forecast]
    T[Training service durations] --> E[Capacity estimator]
    E --> F
    S[Known interval schedule and initial q] --> F
    T2[Training queue observations] --> N[Frozen normalization]
    N --> V[Fixed-grid evaluation]
    F --> V
    O[Held-out observation and eligibility] --> V
    F --> A[Fluid conservation audit]
    V --> R[Caller-owned report]
    A --> R
```

Dependency direction: capacity and shared input validation do not import forecasting; reflected uses capacity and validation helpers; validation consumes numeric trajectory/flow records and capacity provenance without modifying them; __init__ exports stable symbols. Existing general validation.py is not imported to implement new scoring (its scale and control semantics differ). No held-out inputs in fit/prediction methods.

## 3. Proposed public interface and data contract

These are declarations and design decisions, not implemented functions. A type name below denotes a small immutable value record (frozen dataclass; array payloads defensively copied and made read-only, no dangling mutable references). Numeric input accepts plain list/tuple or 1-D NumPy real arrays of supported scalar numbers; no strings, complex, bools, generators, object arrays or 2-D arrays. Units are explicit in names and docs; no automatic time-unit conversion. Canonical arrays are float64. Returned record fields and numeric array lengths are part of the proposed contract; no dependency on pandas.

| Record or enum | Fields and contract |
|---|---|
| RunIdentity | Nonempty run_id, workload_realization_id strings; IDs unique per fit cohort. Caller asserts provenance; identity is not proof of independence. |
| ServiceDurationRun | RunIdentity, durations_seconds vector, source_kind = MEASURED or FIFO_INFERRED, complete flag, eligible flag, source_reference nonempty. Caller extracts valid intervals separately; library rejects incomplete/ineligible supplied runs. A selected set cannot mix measured and inferred durations. |
| Capacity | rate_jobs_per_second; kind CONFIGURED, TRAINING_MEASURED, TRAINING_FIFO_INFERRED, CALIBRATION_MEASURED or CALIBRATION_FIFO_INFERRED; source_reference; run identities, count and mean_service_seconds (None for configured). Identity of source executions included, not raw events. |
| StepResult | queue_depth, arrivals, available_capacity, effective_removal, unused_capacity (all job-equivalents). |
| ForecastResult | time_seconds (N), queue_depth (N), interval_arrivals, interval_capacity, interval_removal, interval_unused (N-1); arrival_rates (N-1); ArrivalKind, schedule_id, Capacity. No observed values or mutable model fields. |
| ArrivalKind | ADMITTED_SCHEDULE (prescribed admitted flow); CONFIGURED_PROXY (planned rate, not evidence of admission); RETROSPECTIVE_ADMITTED (observed admitted schedule supplied known/oracle input). All are known-input scenarios; no unknown-demand forecast. |
| TrainingSeries | RunIdentity, time_seconds, queue_depth, preprocessing_id, source_reference, eligible flag; full designated preprocessing window with at least one finite observation. Queue nonnegative. |
| TrainingScale | mean_jobs, population_sd_jobs, tolerance_jobs, identities, per-run counts and first/last time, preprocessing_id, source references, schema version; defined flag = SD > tolerance. Immutable. |
| EvaluationPlan | t0_seconds, dt_seconds, forecast_steps (integer K >= 0), scale (TrainingScale), expected known-input kind and schedule_id, forecast origin and protocol_id, optional recovery specification; relative divergence threshold default .2 (nonnegative finite). K=0 is diagnostic-only, not V6 primary. |
| RecoverySpec | transition_end_seconds, baseline_jobs, tolerance_jobs, stabilization_seconds (all finite; baseline, tolerance, stabilization nonnegative). Transition end inside plan interval. |
| Trajectory | run identity, time_seconds, queue_depth, model_id, known-input kind and schedule_id for predictions; actual observation has state label waiting-depth fluid comparison and its independent evidence reference. Actual may contain malformed/missing data so scoring can classify the failure. |
| Eligibility | supplied eligible flag, reason code(s), evidence_reference; explicit unknown or not-assessed flag distinguished from true; application, workload delivery, telemetry/clock, invalid lifecycle, incomplete horizon categories, optional failing timestamp. |
| EvaluationResult | run identity, status (SCORED, INELIGIBLE, PREDICTION_FAILED, NOT_APPLICABLE), reason codes (can preserve multiple), failing time if known, scale and plan identity, metrics optional; negative count, sampled peaks/recovery/divergence for scored trajectories; per-run only. |
| ConservationAudit | pass flag and per-interval balance, capacity, work-conserving-removal and unused-service residuals/violations; first violating interval and tolerance policy. This audits fluid arithmetic only. |

Public function signatures (keyword-only provenance and options):

```python
# capacity.py
def configured_capacity(rate_jobs_per_second: float, *, source_reference: str = "caller-configured") -> Capacity: ...
def estimate_service_capacity(
    runs: Sequence[ServiceDurationRun], *,
    fit_cohort: Sequence[RunIdentity],
    role: Literal["training", "calibration"],
    source_reference: str,
) -> Capacity: ...

# reflected.py
def reflected_queue_step(
    queue_depth: float, arrival_rate: float,
    service_capacity: float, dt: float,
) -> StepResult: ...
def simulate_reflected_queue(
    time: ArrayLike, arrival_rates: ArrayLike, service_capacity: Capacity | float,
    initial_queue: float = 0.0, *,
    arrival_kind: ArrivalKind, schedule_id: str,
) -> ForecastResult: ...

# validation.py
def fit_training_scale(
    runs: Sequence[TrainingSeries], *,
    fit_cohort: Sequence[RunIdentity],
    tolerance_jobs: float = 1e-12,
) -> TrainingScale: ...
def evaluate_queue_trajectory(
    plan: EvaluationPlan, observed: Trajectory,
    predicted: Trajectory | None, *,
    eligibility: Eligibility,
    model_capacity: Capacity | None = None,
    model_training_cohort: Sequence[RunIdentity],
    prediction_failure: PredictionFailure | None = None,
) -> EvaluationResult: ...
def audit_fluid_conservation(
    time: ArrayLike, arrival_rates: ArrayLike, service_capacity: float,
    queue_depth: ArrayLike, removals: ArrayLike, unused_capacity: ArrayLike,
) -> ConservationAudit: ...
```

PredictionFailure is a value record with cause, first known failing elapsed time (None if unknown) and detail; orchestration catches simulation overflow and records the outcome; no synthetic partial forecast is returned on overflow. A numeric simulate capacity is shorthand for configured_capacity with caller-configured provenance. An externally supplied sparse comparator has no model_capacity but still declares its fixed training cohort, model ID, input label and schedule identity. An empty training cohort is allowed for configured or fixed empty baselines only; the evaluation still uses the shared nonempty training-scale cohort. For a training-estimated capacity, model_capacity's run identities must equal model_training_cohort and the plan's scale cohort. Independent calibration may have distinct run IDs; check their disjointness from held-out identity/realization and training-scale cohort if claimed independent. For other fitted models, require model_training_cohort = scale cohort. Evaluation may not fetch data or fit/recalibrate.

Export the six functions above plus configured_capacity (seven functions total including audit), and the named public value records/enums (including PredictionFailure and reason/status enums) from queueing/__init__.py. The six functions are estimate_service_capacity, reflected_queue_step, simulate_reflected_queue, fit_training_scale, evaluate_queue_trajectory and audit_fluid_conservation; configured_capacity is the seventh. ArrayLike is a type alias for the supported public sequences/arrays; no top-level sdmodeler re-exports are required. Distinguish input eligibility codes from prediction failure codes; result metrics are optional for non-scored results. Status flags retain whether a failure occurred even if observation ineligibility takes priority. No generic user-defined callback or model plugin is introduced.

User-facing synthetic example to be placed in README after verification:

```python
from sdmodeler.queueing import ArrivalKind, configured_capacity, simulate_reflected_queue

capacity = configured_capacity(18.0)
result = simulate_reflected_queue(
    time=[0, 1, 3, 3.5, 5],
    arrival_rates=[10, 25, 0, 18],
    service_capacity=capacity,
    initial_queue=0,
    arrival_kind=ArrivalKind.ADMITTED_SCHEDULE,
    schedule_id="synthetic-irregular-001",
)
# Expected queue_depth: [0, 0, 14, 5, 5], in jobs.
```

## 4. Algorithms, numerical and failure policies

### 4.1 Reflection and accounting (QUE-001–005, 007–008)

For valid interval k: dt=t_(k+1)-t_k > 0; A=lambda_k dt; C=mu dt; W=q_k+A; D=min(W,C); U=C-D. Exact real-arithmetic endpoint q_(k+1)=max(0,q_k+dt(lambda_k-mu)). Compute the endpoint from net rate before adding q (rather than subtracting nearly equal gross flows) to preserve small backlog at balanced high rates. Compute D and U via gross accounting. Reject unrepresentable finite-domain intermediates, including A,C,W,dt,net,endpoint, or nonfinite diagnostics; do not allow overflow then clipping to zero. Subnormal values and normal floating-point rounding are allowed; underflow to zero in a noncritical flow calculation is representational rounding, not a physical guarantee; detect and reject a zero duration or positive mean that is unrepresentable. No negative-zero output ambiguity (canonical +0 at boundary). One input rate per half-open interval; iterate from k=0 through N-2. Include q0; N=1 requires zero rates and yields empty interval arrays. N=0 invalid. O(N) time and O(N) result memory. No interpolation, adaptive ODE solver, stochastic events or implicit rounding. If a rate changes within an interval the caller must split it at the transition or explicitly treat a coarser interval as approximation.

In exact arithmetic, projection ensures nonnegativity. Monotonicity follows from monotonic max and signs of lambda, mu and q0. Semigroup property for constant net rate follows from linear accumulation for nonnegative net; for negative net, once empty, subsequent constant-rate intervals stay empty. Independent accounting law q_next-q=A-D and D<=min(W,C); unused capacity is not carried. Stability of a discrete FIFO system or accurate physical waiting times does not follow from these identities.

Conservation audit takes supplied states, removals and unused capacity, independently calculates A,C and W, checks q>=0, D>=0, D<=W and D<=C, D= min(W,C), U>=0, U=C-D, balance residual (q_next-q)-(A-D); report each residual, flags and interval index. For floating-point comparison use absolute tolerance 1e-12 jobs plus relative 1e-12 times the maximum magnitudes of the terms in each identity; use absolute/relative tolerance only for numerical equality and inequality roundoff, not to waive finite nonnegative input constraints. When independently supplied removal/unused arrays include negative values, surface violations, do not clamp. Validate their structure/finite values first. For bounded synthetic cases prove against high-precision Decimal from exact float inputs rather than repeating the production expression. Check adversarial perturbations well outside tolerance. A diagnostic that only reconstitutes departures from the forecast is not independent validation of real telemetry.

### 4.2 Capacity estimate (QUE-005–006, 017)

Accept declared nonempty cohort of complete eligible ServiceDurationRun records. Require exactly the declared unique run IDs with matching workload IDs (multiple runs may share one training realization), equally labeled measured/inferred provenance, positive finite durations and nonempty vectors. Pool all service durations with equal per-duration weight (historical capacity estimator); this is deliberately different from run-balanced normalization. Mean = sum(s)/n, capacity = 1/mean; use stable scaled arithmetic mean to avoid summation overflow and check positive finite mean and reciprocal. If true positive mean underflows to 0, or reciprocal overflows, raise OverflowError and return no record. Independent calibration role is not a measurement campaign; caller provides independently acquired durations. Record cohort, counts, mean and source label. No censored/dropped intervals silently substituted. Configured capacity uses the supplied finite nonnegative rate unchanged.

### 4.3 Training normalization (QUE-018, 010)

Only complete, eligible declared training series are accepted; verify exact cohort identity, nonempty source/preprocessing IDs, same preprocessing ID, aligned finite nonnegative arrays and strictly increasing times. Record run IDs, realization IDs, observation counts and time interval endpoints. Each run receives equal total weight. With R runs and n_r samples:
- overall mean m = (1/R) sum_r ((1/n_r) sum_i q_ri);
- variance v = (1/R) sum_r ((1/n_r) sum_i (q_ri-m)^2);
- population SD = sqrt(v).

Use scaled arithmetic (normalize depths by maximum observed nonnegative magnitude; all zero gives zero mean/SD; compute normalized moments, rescale the SD), check finite output, do not compute variance with unstable difference-of-squares. TrainingScale is immutable; tolerance finite nonnegative jobs, default 1e-12. If SD<=tolerance, normalized score is undefined, with reason; absolute scores still available. Never recompute using held-out observations. V6 scientific campaigns must freeze and checksum external manifest/normalization artifact before accessing confirmatory results; the library alone cannot establish that access chronology.

### 4.4 Fixed-grid evaluation (QUE-009, 010, 018–019)

Build expected grid explicitly from t0+dt*k for integer K, dt>0, K>=0. Detect unrepresentable/nonincreasing grid or overflow at plan creation. K must be positive and horizon K dt for a primary V6 run. Caller must canonicalize independently established observation times; require exact equality with the plan-generated float64 grid (no nearest matching, interpolation or sorting). Different representations must be standardized outside evaluation with recorded grid provenance, never repaired by the scorer. Reject irregular grid for primary metric. Use actual q>=0; allow finite negative comparator q for diagnostic counts. Observed time/shape/nonfinite/negative values or supplied bad or unassessed eligibility make result INELIGIBLE, with no ordinary scores. If application failed, preserve distinct application-failure category even when ineligible for ordinary metric. Prediction malformed time/shape/nonfinite or explicit numerical failure yields PREDICTION_FAILED with first known failing time/reason, no score. If both observation ineligible and prediction failed, retain both reasons and failure flag; primary status INELIGIBLE (observation eligibility determined independently of score). If identities/known-input semantics do not match, training/test overlap, or cohort mismatches, treat run INELIGIBLE with provenance reason. If K=0 and run otherwise valid, NOT_APPLICABLE. A valid fully aligned K>0 run is SCORED even when NRMSE/recovery/divergence are individually undefined. Eligibility is not inferred from a good fit. No automated baseline comparison, filtering by predictive performance, aggregation or confidence interval in the library. Caller records all run attempts, counts and profile aggregation under approved research protocol.

Error diagnostics for samples k=1..K:
- residual e_k=predicted-actual; MAE=mean(abs(e)); RMSE=sqrt(mean(e^2)); max absolute error=max(abs(e)); NRMSE=RMSE/frozen SD only if defined. Use stable scaled norm and mean to avoid avoidable overflow; if a required metric cannot be represented (including NRMSE overflow), classify prediction/scoring numerical failure with reason, not a finite substitute. Never treat scale <= tolerance as 1.
- negative count counts predicted q<0 after t0; no clamping. Peaks over full sampled grid incl t0; first argmax on tie, magnitude error=abs(predicted peak - observed peak), time error=abs(predicted peak time - observed peak time), report both values/times and errors.
- divergence: on K samples, first abs(e)>threshold*SD (compute comparison with safe scaling); report elapsed seconds from origin, otherwise NOT_REACHED; scale undefined yields NOT_APPLICABLE.
- sampled recovery: independently for actual and predicted, earliest grid timestamp >= transition_end with q<=baseline+tolerance and all samples through first sampled timestamp >= candidate+stabilization_seconds also <= threshold. No interpolation or assurance between sample points. Hold=0 permits immediate sample. If no confirmed candidate before endpoint, NOT_DEMONSTRATED (distinguish no below-threshold sample from insufficient stabilization coverage when applicable); no configuration -> NOT_APPLICABLE. Report elapsed time from transition end; recovery error only if both confirmed. Use finite threshold and duration arithmetic; fail if unrepresentable configuration. For V6 event-level recovery or historical first sample <=0.5 jobs, use separately labeled research logic; do not substitute this sampled diagnostic for independently observed continuous/event-level behavior. Use the same recovery rule for both trajectories if provided.
- Step/forecast contract exceptions: TypeError for unsupported value/container types, ValueError for shape/range/invalid enum, duplicate/inconsistent cohort and nonfinite inputs, OverflowError for unrepresentable arithmetic/conversions. None, missing or invalid evaluation data is classified, not silently omitted. Constructor misuse or invalid plan parameters raises TypeError/ValueError/OverflowError; scientific run eligibility/prediction/metric failure returns structured status. Never catch programmer errors broadly. Verify no writes to inputs.

### 4.5 Provenance boundary and known limitations

Raw event integrity, cohort assignment, exclusion rules, clock alignment and immutable artifacts belong to the research layer. The core checks declared identity consistency, not whether a label is truthful. Preserve separate historical NRMSE (existing normalized_rmse using actual forecast-window SD), known-input correction (historical analysis shifts the input before legacy RK4), original source observations and result artifacts. Parent gitlink, existing general API and code, experiments, evaluator, CLI and research traceability entries must not change except the new QUE planning/evidence section. No fresh research run, instrumentation calibration, likelihood fit, service measurement, or model selection authorized by this specification.

## 5. Verification/test design

Each acceptance criterion has a named future verification reference below; no file or test is claimed present. AT=executable pytest public interface; property tests also exercise observable invariants. Reviews are not executable test placeholders. Use existing pytest; no implementation until explicit approval. Analytic expectations are independent of production implementation: algebraic proofs, hand-derived fixtures and a Decimal/rational bounded-flow oracle. Fixed seed 42, 1000 generated admissible bounded combinations (time 0.001–100 s, rates 0–1000 jobs/s, q 0–10000 jobs), plus exact zero/boundary/huge balance and overflow cases. Compare analytic/numeric results to 1e-12 abs+relative where applicable; use exact assertion for structural/identity/state/zero expectations. For independent conservation perturb each reported term and test diagnostic fail, including insufficient departures with otherwise self-consistent balance. Tests of invalid input use parameterized cases. Determinism is tested across identical calls, not a stochastic claim.

Component tests (planned): test_queueing_inputs_unit.py checks scalar/vector normalization, copied and read-only payloads, numeric rejection and finite overflow; test_queueing_reflected_unit.py tests arithmetic, indexing, closure and edge cases; test_queueing_capacity_unit.py tests pooled mean, order independence, provenance and all invalid duration cases; test_queueing_validation_unit.py tests fixed grid, scale, diagnostics and failure precedence. Public acceptance scenarios must assert outputs, not internal helpers. Integration tests use public subpackage imports with synthetic training/held-out runs and check provenance isolation, unchanged input buffers, installed example and compatibility. Use independently supplied flow terms in audit tests and explicitly distinguish model balance from real conservation. Package installation test runs a subprocess outside the source tree; tag/metadata not released.

- **QUE-001-AC-01** — `tests/acceptance/test_queueing_reflected.py::test_overload_step` — AT, analytical.
- **QUE-001-AC-02** — `tests/acceptance/test_queueing_reflected.py::test_balanced_and_idle_step` — AT.
- **QUE-001-AC-03** — `tests/acceptance/test_queueing_reflected.py::test_deterministic_fractional_forecast` — AT, property.
- **QUE-002-AC-01** — `tests/acceptance/test_queueing_reflected.py::test_empty_boundary` — AT.
- **QUE-002-AC-02** — `tests/property/test_queueing_invariants.py::test_reflection_invariants` — property, analytical.
- **QUE-002-AC-03** — `tests/acceptance/test_queueing_reflected.py::test_unused_capacity_not_banked` — AT.
- **QUE-003-AC-01** — `tests/acceptance/test_queueing_reflected.py::test_left_interval_control` — AT.
- **QUE-003-AC-02** — `tests/acceptance/test_queueing_reflected.py::test_overload_recovery_schedule` — AT, analytical.
- **QUE-003-AC-03** — `tests/acceptance/test_queueing_reflected.py::test_rate_count_and_transition` — AT.
- **QUE-004-AC-01** — `tests/acceptance/test_queueing_reflected.py::test_fluid_accounting` — AT, analytical.
- **QUE-004-AC-02** — `tests/acceptance/test_queueing_validation.py::test_independent_conservation_audit` — AT, property, analytical.
- **QUE-004-AC-03** — `docs/queueing_verification_report.md#REV-004-03 (planned review record)` — manual, analytical.
- **QUE-005-AC-01** — `tests/acceptance/test_queueing_capacity.py::test_configured_capacity_and_outage` — AT.
- **QUE-005-AC-02** — `tests/acceptance/test_queueing_capacity.py::test_configured_capacity_provenance` — AT.
- **QUE-006-AC-01** — `tests/acceptance/test_queueing_capacity.py::test_inverse_mean_capacity` — AT, analytical.
- **QUE-006-AC-02** — `tests/acceptance/test_queueing_capacity.py::test_capacity_training_provenance` — AT.
- **QUE-006-AC-03** — `tests/acceptance/test_queueing_capacity.py::test_invalid_service_durations` — AT.
- **QUE-007-AC-01** — `tests/acceptance/test_queueing_reflected.py::test_invalid_numeric_inputs` — AT, unit.
- **QUE-007-AC-02** — `tests/acceptance/test_queueing_reflected.py::test_overflow_fails_closed` — AT, unit.
- **QUE-007-AC-03** — `tests/acceptance/test_queueing_reflected.py::test_grid_input_boundaries` — AT.
- **QUE-008-AC-01** — `tests/acceptance/test_queueing_reflected.py::test_irregular_intervals` — AT, analytical.
- **QUE-008-AC-02** — `tests/property/test_queueing_invariants.py::test_subdivision_and_cancellation` — property, analytical.
- **QUE-009-AC-01** — `tests/acceptance/test_queueing_validation.py::test_metrics_reference` — AT, analytical.
- **QUE-009-AC-02** — `tests/acceptance/test_queueing_validation.py::test_peak_ties_and_negative_diagnostics` — AT.
- **QUE-009-AC-03** — `tests/acceptance/test_queueing_validation.py::test_sampled_recovery` — AT.
- **QUE-009-AC-04** — `tests/acceptance/test_queueing_validation.py::test_divergence_diagnostic` — AT.
- **QUE-010-AC-01** — `tests/integration/test_queueing_workflow.py::test_forecast_observation_isolation` — AT, integration, inspection.
- **QUE-010-AC-02** — `tests/integration/test_queueing_workflow.py::test_holdout_overlap_rejected` — AT, integration.
- **QUE-011-AC-01** — `docs/queueing_verification_report.md#REV-011-01 (planned review record)` — manual, analytical.
- **QUE-011-AC-02** — `docs/queueing_verification_report.md#REV-011-02 (planned review record)` — conditional manual, scientific verification.
- **QUE-012-AC-01** — `docs/queueing_verification_report.md#REV-012-01 (planned review record)` — integration, manual.
- **QUE-012-AC-02** — `tests/integration/test_queueing_compatibility.py::test_existing_api_compatibility + existing suites` — regression, inspection.
- **QUE-017-AC-01** — `tests/acceptance/test_queueing_reflected.py::test_forecast_provenance` — AT.
- **QUE-017-AC-02** — `docs/queueing_verification_report.md#REV-017-02 (planned review record)` — manual.
- **QUE-018-AC-01** — `tests/acceptance/test_queueing_validation.py::test_run_balanced_population_scale` — AT, analytical.
- **QUE-018-AC-02** — `tests/acceptance/test_queueing_validation.py::test_undefined_normalization` — AT.
- **QUE-018-AC-03** — `tests/integration/test_queueing_workflow.py::test_frozen_normalization` — AT, integration, inspection.
- **QUE-019-AC-01** — `tests/acceptance/test_queueing_validation.py::test_ineligible_evaluation_grid` — AT.
- **QUE-019-AC-02** — `tests/acceptance/test_queueing_validation.py::test_prediction_failure_report` — AT.
- **QUE-019-AC-03** — `tests/acceptance/test_queueing_validation.py::test_evaluation_statuses` — AT.
- **QUE-020-AC-01** — `docs/queueing_verification_report.md#REV-020-01 (planned review record)` — manual, analytical.
- **QUE-020-AC-02** — `docs/queueing_verification_report.md#REV-020-02 (planned review record)` — manual.

### 5.1 Baseline, RED/GREEN and integration gates

After approval, record source revision and clean/dirty status, preserve all previous changes, create isolated branch/worktree; inspect applicable repository instructions and baseline tests, run existing suite before editing. Record pre-existing failures, dependencies and Python/OS versions. Do not invent successful baselines. Each milestone: write public acceptance tests first; run and observe RED for intended missing/wrong behavior (not setup/import breakage unrelated to behavior); add unit/property/integration tests, implement minimum change, GREEN, refactor under Clean Code, rerun precise tests, update canonical traceability with actual commands, exit codes and observed output, then full integrated regression. Tests that require the absent module can establish RED by intended missing feature import when specifically targeted; distinguish from unrelated environment issues.

Illustrative PowerShell commands (not run):

```powershell
python -m pytest -q
python -m pytest tests/acceptance/test_queueing_reflected.py -q
python -m pytest tests/unit/test_queueing_reflected_unit.py tests/property/test_queueing_invariants.py -q
python -m pytest tests/acceptance/test_queueing_capacity.py -q
python -m pytest tests/acceptance/test_queueing_validation.py -q
python -m pytest tests/integration -q
python -m pytest -q
python -m build --wheel
# In a fresh venv outside the checkout, install the exact built wheel path:
python -m pip install <absolute-wheel-path>
python -m pip check
python -c "from sdmodeler.queueing import simulate_reflected_queue; print(simulate_reflected_queue.__module__)"
```

Use the package's existing build/test tools and actual wheel name, record installation provenance. Run applicable research-parent regression against a separately approved integration checkout with the new submodule pin; until approval, verify the parent stays unchanged and do not claim integration. Windows and Linux results recorded separately (if unavailable, mark blocked); do not silently weaken release checks. Historical reproduction requires separate authorization, data integrity and protocol; no automatic execution by unit or integration tests.

## 6. Implementation sequence and dependencies

| Milestone | Work after approval | Dependencies, acceptance refs |
|---|---|---|
| M0 | Confirm package revision, repository state, baseline tests; agree numerical and provenance contract, record actual evidence. | Owner approval of PRD/design/test plan and target working tree. |
| M1 | Scalar step, accounting, validation helper and configured capacity value; test-first for boundaries, numeric safety and fluid invariants. | QUE-001,002,004,005,007; partial QR mapping. |
| M2 | Trajectory simulation, schedule provenance and interval/time conventions. | M1; QUE-001,002,003,007,008,017. |
| M3 | Duration-based capacity with declared cohort provenance, training/calibration labels and immutable estimate. | M1; QUE-005,006,007,010,017. |
| M4 | Training normalization, fixed-grid metrics, eligibility, recovery/divergence, independent conservation audit. | M1–M3; QUE-004,007,009,010,018,019. |
| M5 | Public exports, packaging, synthetic end-to-end leakage and installed compatibility checks, regression. | M1–M4; QUE-007,010,012,017,018. |
| M6 | Report and audit, docs, verify complete suites and analytical evidence; historical readiness review only. | M0–M5; QUE-011,012,020; separate decision on research integration, historical campaign and release. |

Single owner: primary coding agent after approval. No subagents or parallel edits authorized here. Each milestone can be handed off using changed files, requirement IDs, commands/results and blockers. Any later authorized parallel work requires isolated worktrees, agreed interfaces, single ownership and serialized integration.

## 7. Code quality, documentation and release audit

Review scope: all new/materially changed production and test code including helper/metadata and package changes. Use existing configured lint/static checks if present; do not add tools without approval. Complete review record in docs/queueing_verification_report.md with reviewer/date, revision, changed files, automated evidence and this checklist; each item currently Pending (no code yet):

| Check | Assessment now | Required evidence |
|---|---|---|
| Intent-revealing names, domain vocabulary and units | Pending | Public signatures, records, tests; no misleading completion/departure terminology. |
| Clear responsibilities and consistent abstraction levels | Pending | Inspect module boundaries, pure math vs metrics vs provenance; no speculative abstraction. |
| Readable control flow, errors and side effects | Pending | Inspect fail-closed validation, no hidden I/O, no clipping of invalid data, explicit failure types. |
| Shared domain knowledge not accidentally duplicated | Pending | Inspect helper validation and algorithm ownership; independent test oracle must not call implementation. |
| Comments explain rationale and constraints | Pending | Inspect indexing, reflection, numeric cancellation, normalization and model limitations. |
| Tests read as observable behavior and expected outcome | Pending | Inspect acceptance and generated properties; correct independent fixture values and actual RED/GREEN evidence. |

Findings table: ID, code location, principle, finding, status (Open/Corrected/Approved deviation), verification or owner approval. No findings assessed, no deviations approved. Gate is NOT ASSESSED at design stage; at implementation completion it must be Pass or Fail, and Pass requires all applicable checks reviewed and all findings corrected/reverified or expressly approved. Do not call a skipped check Pass. Independent requirement audit lists each acceptance ID, actual test/analytical/manual evidence, status and any blockers. Distinguish software verification from scientific validity. Publish only with explicit owner release approval; QUE-011-AC-02 remains BLOCKED absent separately authorized replay, and QUE-012 research integration and platform limitations must be dispositioned without claiming unrun evidence.

## 8. Decisions and final implementation authorization

The design adopts D-01 through D-11 as proposals, not as decisions already made by the owner. The owner may amend state semantics, schedule/provenance, estimator, normalization, grid/recovery, dependency choices, numerical tolerances, target branch/platform, benchmark scope and release limitations. Review all three documents together. Approval must explicitly cover functional requirements, architecture, test plan and assumptions. If any material changes are requested, revise the associated criteria/matrix before implementation. No experiments, test execution, package edits, merge, tag or publication during this planning stage.
