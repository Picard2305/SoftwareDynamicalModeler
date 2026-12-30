# Queueing 0.2.0 development increment — verification and handoff

**Date:** 2026-12-30  
**Status:** Implementation verified on Linux and Windows for Python 3.13/3.14; package feature merged into package main independently of this verification; **alpha release preparation verified; publication awaiting PyPI Trusted Publisher configuration**. Research integration and historical replay remain BLOCKED. No PyPI publication, research submodule update, historical replay or new empirical study.

## Approved scope and identity

Owner explicitly approved the functional specification, traceability, technical design and test plan in chat: “I approve this plan. Proceed with the implementation.” This authorizes the software implementation only; original experiment restrictions and separate release approval remain. D-01–D-11 are approved as design choices subject to their stated release limitations.

- Package baseline and parent commit: 442737c708f45a3cfffa20dde4ac1b8e9c538d10, fresh clone, clean tracked status before work, isolated branch `feature/queueing-0.2.0`.
- [Verified package revision 185722b](https://github.com/Picard2305/sdmodeler/tree/185722b0051dd54307e43faf056bda752785b800); tree SHA 48cca47f67bc5576b0f5d7d325d18118e223bcf6. GitHub tree SHA exactly matched the locally staged and tested tree; branch head verified after update. Package main stayed at 442737c; parent main and gitlink not changed. Three existing package documents/configuration files changed, five queueing Python files added, eleven test files added. No raw research artifacts changed.
- Unreleased development version 0.2.0.dev0 (rather than an apparent released 0.2.0). No new runtime dependencies. Package source-layout mapping extended only to add sdmodeler.queueing. The original general API, sparse integrator (ending-index control convention), legacy normalization, telemetry, CLI and evaluator logic were untouched.
- Research specification: [approved design](queueing_technical_specification.md), [PRD](queueing_prd.md), and canonical [traceability](requirements_traceability.md#queueing-module-020--proposed-requirements-and-traceability).
- Final wheel: sdmodeler-0.2.0.dev0-py3-none-any.whl, SHA-256 3a5bf6431f6ce794b65ea12a07381cc7725008008cdee8cd1e7058b66bca3b28. Built locally; not uploaded to package registry. Exact wheel installed into both independent environments; no full research parent integration performed.

## Implementation

Seven public functions: configured_capacity, estimate_service_capacity, reflected_queue_step, simulate_reflected_queue, fit_training_scale, evaluate_queue_trajectory, audit_fluid_conservation. Explicit immutable record and enum APIs are exported from sdmodeler.queueing. Schedule input is identified as admitted schedule, configured proxy, or retrospectively observed admitted input. Capacity distinguishes configured, training and calibration estimates with measured/inferred durations. Input arrays copied and frozen; no future observations in forecast signatures.

Simulation uses left-interval rates, net-rate arithmetic before reflection, actual interval durations and explicit effective/unused service. The audit independently checks available work, capacity bounds, work conservation, state balance and unused service; it validates only the fluid accounting law. Fixed-grid scoring rejects ineligible or malformed evidence, reports prediction failures separately, retains negative comparator results, excludes initialization from errors and uses training-only run-balanced population SD. Recovery and peak diagnostics are sampled, not assertions of continuous lifecycle observations.

## Environment and execution record

Linux x86_64; CPython 3.13.5 and 3.14.11 (separate wheel environments). Both used NumPy 2.6.0, pandas 3.1.2, PySINDy 2.1.0, scikit-learn 1.10.0, SciPy 1.18.1, Pydantic 2.14.4, pytest 9.2.0. Existing dependency bounds were retained. Package baseline installed editable using the same Python 3.13 dependency set. Built wheel using setuptools 84.2.1, build 1.6.1 and wheel 0.48.0. No Windows environment available for this task. No baseline or regression claims for the research-parent Python project.

| Stage | Actual test or check | Observed outcome |
|---|---|---|
| M0 | Python 3.13 package editable install, `python -m pytest -q` before source edits | 2 passed, 4 upstream warnings; baseline exit 0. |
| M1 RED | pytest targeted reflected/capacity acceptance files | exit 2; intended ModuleNotFoundError for absent sdmodeler.queueing (2 collection errors). |
| M1 GREEN | targeted acceptance, unit and property files | 26 passed, exit 0. 1,000 seed-42 bounded Decimal-reference cases, nonnegativity, monotonicity and accounting checks. |
| M2 RED | reflected public acceptance file after adding trajectory criteria | 13 failed, 19 passed; missing simulation/provenance exports, exit 1. |
| M2 GREEN | acceptance, unit, property | 40 passed, exit 0. |
| M3 RED | capacity acceptance file after adding estimator criteria | 3 failed, 2 passed, missing duration estimator/record exports, exit 1. |
| M3 GREEN | acceptance, unit, property | 44 passed, exit 0. |
| M4 RED | validation acceptance file | 15 failed, missing normalization/evaluation/audit APIs, exit 1. |
| M4 GREEN | acceptance, unit, property | 61 passed, exit 0. |
| M5 RED | build wheel before changing explicit package inventory; inspect ZIP entries | Wheel built but assertion failed because queueing omitted, exit 1. |
| M5 integration | synthetic leakage and legacy API tests added before packaging changes | 4 passed, exit 0; component functions already implemented, so these integration tests were green on first run (not falsely claimed RED). |
| Review RED | additional validation unit/acceptance cases | 4 failed, 17 passed, exit 1 — four genuine review findings below. |
| Review GREEN | focused acceptance, unit, property and workflow/compatibility integration | 69 passed, exit 0. |
| Initial installed-wheel suites | original wheel on 3.13 & 3.14 | Each 71 passed/1 failed: harness invocation dereferenced venv Python to system interpreter with realpath. Fixed by passing absolute venv interpreter path without resolving symlink. No production change for harness issue. Both reruns 72 passed. |
| Final audit strengthening | additional Decimal independent supplied-flow audit (1,000 seed-42 cases) and public export cleanup; pytest property | 3 passed; independent oracle accepted, then rebuilt exact final wheel. |
| Final M6 | both separate installed final-wheel environments; full pytest suites with installation subprocess | **73 passed, 0 failed, 0 skipped, 4 warnings** on each interpreter, exits 0. 18.26 s (3.13), 19.37 s (3.14). |
| Final packaging | Both `python -m pip check`; wheel contains five queueing source files; outside-checkout subprocess imports installed package and returns [0,0,14,5,5] | Both dependency checks clean; actual installed smoke passed on both. |
| Final integrity | `git diff --cached --check`, local tree SHA, remote tree compare | No whitespace errors; exact tested tree uploaded, no existing code changes outside listed scope. |

Upstream warnings: PySINDy references deprecated NumPy NBitBase (4 per run, already present at baseline). They are not queueing failures. The test count includes 2 legacy tests and 71 new parameterized/test cases; test count is not a claim that all scientific requirements pass.

To rerun on Windows after obtaining the branch (separate release verification):
```powershell
git clone --branch feature/queueing-0.2.0 https://github.com/Picard2305/sdmodeler.git
cd sdmodeler
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m build --wheel
# Create a second, separate venv outside the source tree and install the exact wheel there.
# Set SDMODELER_WHEEL_PYTHON to that venv's python.exe (not a resolved base interpreter).
.\.venv\Scripts\python.exe -m pytest -q
```
The installation-specific test intentionally skips when SDMODELER_WHEEL_PYTHON is not set; in the two final suites it was set and ran. Run pip check in the installed-wheel environment. Keep platform/version results separate. No benchmark commands are included or authorized by this handoff.

## Independent mathematical verification

For nonnegative q, rate and capacity and dt>0, A=rate*dt, C=capacity*dt, W=q+A, D=min(W,C), U=C-D; q'=W-D=max(0,q+dt(rate-capacity)) in real arithmetic. D in [0,min(W,C)] and U>=0; q'>=0; monotonic in q and arrival rate, antitone in capacity. Constant-rate subdivision is consistent because overload accumulates linearly and underload stops at zero. The implementation calculates the endpoint with the net rate first, so q=1, rate=capacity=1e16 retains a small backlog. It fails on unrepresentable gross terms even if an algebraic simplification could yield a finite endpoint. This is conservative fail-closed float64 behavior.

Reference tests: q0=3, rate=10, capacity=18, dt=1 -> q1=0, A=10, C=18, D=13, U=5; recovery time 3/8 seconds analytically, not an observed timestamp. Irregular inputs [0,1,3,3.5,5], rates [10,25,0,18], capacity 18 -> [0,0,14,5,5]. Decimal oracle independently calculates W-D (not the production net-rate expression) and D/U; two seeded 1,000-case checks compare endpoints and audit independent flows. Scope of property sweeps is bounded, not a proof over all floating-point inputs; analytical invariants apply in exact real arithmetic.

Training normalization fixture: equal-weight run means for [0,2] and [4,4,4,4] -> 2.5, variance 2.75, SD sqrt(2.75). Test trajectory actual [0,4,6], forecast [0,2,8], scale 4 -> MAE/RMSE/max absolute=2, NRMSE=.5; t0 excluded. All these reference values are synthetic and verified through actual tests, not measurements of queueing software.

## Criterion audit

Each executable reference was checked against actual source test function names, and collected in the passing final suites. The canonical traceability matrix contains per-criterion references; the current status audit counts 40 PASS and 2 BLOCKED. No requirement is silently dropped. For QUE-012-AC-02 only the package portion is verified; conditional research parent integration is blocked. QUE-020-AC-01 is PASS following explicit alpha release disposition and release-distribution verification (supplement). There is no fully verified empirical reproduction.

| Acceptance criterion | Audit outcome |
|---|---|
| QUE-001-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; checked against the independent reference calculations in the PRD. |
| QUE-001-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-001-AC-03 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-002-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-002-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; checked against the independent reference calculations in the PRD. |
| QUE-002-AC-03 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-003-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-003-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; checked against the independent reference calculations in the PRD. |
| QUE-003-AC-03 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-004-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; checked against the independent reference calculations in the PRD. |
| QUE-004-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; checked against the independent reference calculations in the PRD. |
| QUE-004-AC-03 | PASS — inspected README and Stage 1 distinction: fluid removal is not physical completion; exact waiting-state departures are service starts. |
| QUE-005-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-005-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-006-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; checked against the independent reference calculations in the PRD. |
| QUE-006-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-006-AC-03 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-007-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-007-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-007-AC-03 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-008-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; checked against the independent reference calculations in the PRD. |
| QUE-008-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; checked against the independent reference calculations in the PRD. |
| QUE-009-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; checked against the independent reference calculations in the PRD. |
| QUE-009-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-009-AC-03 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-009-AC-04 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-010-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-010-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-011-AC-01 | PASS — retained Stage 1 five-comparator historical inventory, k-1 convention, legacy NRMSE and archived provenance limitations; no replay or historical numeric targets in new code. |
| QUE-011-AC-02 | BLOCKED — historical replay separately authorized; raw-run/fidelity verification not done. |
| QUE-012-AC-01 | PASS — exact final wheel installed in independent Python 3.13/3.14 venvs; pip check and outside-checkout installation smoke passed. |
| QUE-012-AC-02 | BLOCKED — package regressions and legacy API check passed; parent integration/pin change and its applicable regressions not authorized. |
| QUE-017-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-017-AC-02 | PASS — README describes admitted vs proxy vs retrospective input and lifecycle boundaries. |
| QUE-018-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; checked against the independent reference calculations in the PRD. |
| QUE-018-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-018-AC-03 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-019-AC-01 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-019-AC-02 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-019-AC-03 | PASS — named executable verification reference collected and passed in both final installed-wheel full suites; see command and evidence records below. |
| QUE-020-AC-01 | PASS — software audit and Clean Code complete; final release distributions verified; owner approved alpha with scientific and research integration limitations. |
| QUE-020-AC-02 | PASS — inspected README development version, verified example, limitations and no scientific accuracy assertion. |

### REV-004-03
PASS. README and queueing docstrings distinguish fluid effective removal from physical waiting-state service starts and explicitly omit individual jobs. Analytical derivation above is a fluid identity only. Existing discrete FIFO lifecycle and telemetry code remain unchanged.

### REV-011-01
PASS. Stage 1 document preserves historical five comparators (empty baseline, configured reflected, training-estimated reflected, projected sparse and unconstrained sparse), corrected interval k-1 convention, 55 ms nominal workload and historical observed-scale NRMSE versus V6 training-only primary outcome. Historical numbers are not hardcoded into new implementation or test targets. Stage 1 reports source/artifact discrepancy; no raw-run integrity or independent accuracy claim.

### REV-011-02
BLOCKED. Separate research authorization, historic source/data integrity, raw lifecycle/clock eligibility, frozen evaluation and independent runs are required. No replay, fresh data collection, service calibration campaign, overhead evaluation or confirmatory analysis conducted. Historical result remains exploratory.

### REV-012-01
PASS on Linux 3.13 and 3.14; see `tests/integration/test_queueing_installation.py::test_installed_queueing_api`, exact wheel hash and pip check results. Windows installed-wheel verification also passed; see the supplement below.

### REV-017-02
PASS. README distinguishes offered, accepted/enqueued, service-started, completed and fluid model outflow; all three known-input labels are explicit; no individual job processing or unknown-arrival forecast is represented.

### REV-020-01
PASS for alpha release audit. All 42 criteria accounted for; software verification and Clean Code gate pass. Historical replay and parent integration remain blocked and the owner explicitly approved release with those limitations. Publication is a separate operational action awaiting PyPI Trusted Publisher setup. Do not describe this as a scientifically validated queueing model.

### REV-020-02
PASS. README documents model assumptions, installed example (actually tested), units, provenance, legacy behavior, 0.2.0.dev0 version and no scientific validation claim.

## Clean Code review record

- Change reviewed — exact tested package tree 48cca47f67bc5576b0f5d7d325d18118e223bcf6, commit 185722b0051dd54307e43faf056bda752785b800.
- Reviewer/date — primary coding agent, 2026-12-30 (self-review, not independent peer review).
- Scope — all five new production files, all eleven new test files, pyproject, README and changelog. Reviewed names, module boundaries, public records, numerical code, error handling, fixtures, independent oracle, test harness. No existing production module modified. No configured project lint/static analysis command; git diff --cached --check clean; full suites and dependency checks actually executed.
- Automated evidence — final two 73-passing suites; four baseline-equivalent upstream warnings per run; final property checks and wheel subprocess. No unapproved code quality deviation.

| Check | Result | Evidence/rationale |
|---|---|---|
| Intent-revealing names and units | Pass | rate_jobs_per_second, time_seconds, queue_depth, StepResult, Capacity and training cohort names; README distinguishes actual starts/completions and fluid removal. |
| Clear responsibilities and abstraction level | Pass | _inputs boundary helpers, capacity estimator/provenance, reflected step/trajectory, validation records/normalizer/scorer and separate audit. Private diagnostic helpers separate calculations from status handling. |
| Clear control flow, errors and side effects | Pass | immutable records, finite validation, no I/O/network in API, explicit failure statuses; CC-001–CC-004 fixed and retested. |
| Shared rules centralized where practical | Pass | vector/number/time helpers and validated_cohort reused; independent Decimal oracle deliberately separate from production expressions; legacy routines not rewritten. |
| Comments explain rationale | Pass | net rate avoids cancellation; scaled centered moments avoid overflow/cancellation; known-input and sampled recovery constraints; explicit package boundaries. |
| Tests express behavior and expected outcomes | Pass | parameterized hand-derived fixtures, two independent 1,000-case oracles, deliberate perturbation, leakage/overlap test and installed subprocess; no mock pass or unexecuted test labeled passing. |

### Findings and resolution

| ID | Code location / principle | Finding | Resolution | Evidence |
|---|---|---|---|---|
| CC-001 | EvaluationPlan numerical policy | Uniform-grid check rejected an ordinarily representable nonzero-origin subsecond grid. | Corrected: tolerate normal ULP rounding bounded by 1e-6 of interval, retain strict increase and reject severe distortion. | test_representable_subsecond_fixed_grid_at_nonzero_origin; RED then GREEN and final both suites. |
| CC-002 | _metrics failure diagnosis | Known overflow sample timestamp was lost. | Corrected: typed metric overflow carries sample timestamp; classify as numerical failure. | test_scoring_arithmetic_overflow_reports_known_sample; RED/GREEN both. |
| CC-003 | Trajectory input capture | Nonfinite predictions lacked explicit numerical-failure reason. | Corrected: distinguish nonfinite/overflow capture and preserve reason/timestamp. | test_nonfinite_prediction_has_numerical_failure_reason; RED/GREEN both. |
| CC-004 | audit_fluid_conservation | Gross backlog scale could hide a capacity-bound diagnostic. | Corrected: calculate tolerances separately for capacity and available-work constraints. | test_capacity_bound_not_hidden_by_gross_backlog; RED/GREEN both. |

Harness issue (not production defect): initial both wheel suite invocations resolved the virtualenv executable symlink to the base interpreter; explicitly corrected path and reran. Final 73/73 per environment.

**Clean Code gate decision: Pass for the reviewed implementation tree.** All six checks assessed; four findings corrected and verified. No unresolved code quality finding or deviation. This is not a release approval or scientific accuracy judgment.

## Final disposition

- 16 requirements identified; 14 PASS, 2 BLOCKED for historical reproduction and parent integration. 40 of 42 acceptance criteria PASS. Owner explicitly approved alpha release with those two limitations; no requirement marked verified based on test count alone.
- Version is development-only 0.2.0.dev0. Package main now contains the exact tested implementation (PR #4); no release tag, publication or parent gitlink change. Linux and Windows tested. Actual lifecycle validation, empirical error distribution, stochastic timing and independent scientific predictive performance remain unverified.
- Next decision: decide whether to authorize parent integration and separately approve the release limitations. If desired, specify historical reproduction/independent confirmatory protocol with verified inputs before conducting any scientific exercise.

## Windows verification supplement — 2026-12-30

Package [PR #4](https://github.com/Picard2305/sdmodeler/pull/4) had already merged before this verification. Package main at e2145359886dec01a4674f8a1f67df72819d14e2 was one merge commit ahead of the tested implementation 185722b0051dd54307e43faf056bda752785b800 with zero changed files. The verification branch `verification/queueing-windows` added only a CI workflow at 9c3d0b396cd78f3af5346f4ce8c2a5ff6b6cf701; no implementation changes were made. Workflow [run 52734880043](https://github.com/Picard2305/sdmodeler/actions/runs/52734880043) completed successfully on Windows runners. Both jobs built a wheel, installed it in a separate venv, ran pip check, and ran the full installed-wheel suite including the installation subprocess; a JUnit guard required at least 73 tests and zero skips.

| Interpreter | Passed | Failed | Skipped | Warnings | pip check | Wheel SHA-256 |
|---|---:|---:|---:|---:|---|---|
| CPython 3.13.17 | 73 | 0 | 0 | 4 | Clean | D1E43383E26A77D62F179C3033EEDC9F155E6E895987BE154E8E064C9C6D8BFA |
| CPython 3.14.11 | 73 | 0 | 0 | 4 | Clean | F436892E91A08FDC2E37F1550DF642626510014AF348FB9E001AD5B9B42BB27E |

Windows logs: [3.13 job](https://github.com/Picard2305/sdmodeler/actions/runs/52734880043/job/163213337691), [3.14 job](https://github.com/Picard2305/sdmodeler/actions/runs/52734880043/job/163213338353). D-11 platform verification is fulfilled for these tested environments. Existing 39 PASS and 3 BLOCKED criterion outcomes remain unchanged: QUE-011-AC-02 (historical replay), QUE-012-AC-02 (parent integration/regression), QUE-020-AC-01 (release disposition). No assertion of scientific validity, no research run, no parent gitlink change, no release or PyPI upload. The verification workflow is on its separate branch, not main.

## Alpha release preparation supplement — 2026-12-30

The maintainer explicitly answered “Yes, release the software-verified alpha now” to the question specifying that historical replay and research-project integration remain unverified, with limitations documented. The maintainer selected GitHub Actions Trusted Publishing. This satisfies the release disposition required by D-07 and D-09 without marking either blocked scientific/integration criterion PASS. No empirical experiment was authorized.

[Release PR #6](https://github.com/Picard2305/sdmodeler/pull/6) was verified at 4e344db0a0497725d8599c63935c6fb000d490f5, then merged to package main at fa08e49897155818d6c1674a6d10e76d665fd3d0; comparison showed zero file differences. Changed only pyproject, README, changelog, CITATION.cff and release workflow; no production or test Python code modified. Reviewed CI separation of build/test/publish, explicit main-only manual publishing, same verified artifact transfer, limited OIDC privileges and tag/release creation only after upload. GitHub runner warns about Node 20 action deprecation; no failed checks. Existing Clean Code review stands.

[Release candidate run 52735977811](https://github.com/Picard2305/sdmodeler/actions/runs/52735977811) built source and wheel once, passed strict Twine checks on both, CFF 1.2.0 validation and archive inventory checks. Wheel SHA-256: 81eb588a29e1d1ca037eb3826110c1a451c7af70b6f3b1c24241ed2e72005d74; sdist SHA-256: 9b6546683020aff31a8d7c850b99aa8bcd973ec8ec94f4aae0f5a76d3fecdcad. Each environment installed the same wheel, ran all 73 tests, zero skipped/failed, four existing warnings, clean pip check, then installed the sdist and passed version, queue smoke, CLI and dependency checks. Python versions: Linux 3.13.18/3.14.11; Windows 3.13.17/3.14.11. Publishing and GitHub release jobs intentionally skipped on branch push. A manual main dispatch will build and verify its own distributions before publishing; hashes above identify the candidate run only.

Disposition: QUE-020-AC-01 PASS for alpha release audit (owner-approved limitations recorded); 40 PASS/2 BLOCKED. Historical replay and parent integration unverified. PyPI upload and version tag not yet performed; awaiting maintainer's one-time Trusted Publisher setup. No change to research gitlink or experiments.
