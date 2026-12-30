# Rollout acceptance execution record

The user approved the [acceptance plan](rollout_acceptance_test_plan.md), directed that execution start with the local baseline, and kept live paging disabled. This record separates local execution evidence from the [rollout gate register](phase45_rollout_gates.md).

## Execution scope

- Runner — Codex in the Windows repository workspace using Python 3.14.2, pytest 9.0.2 and local OpenTelemetry Collector v0.167.0. The Collector archive matched the checksum previously recorded in the Phase 4/5 test plan. Its repository configuration was validated before the baseline.
- Scope — Existing pilot and Phase 3–5 acceptance regressions, local governed operator access, recovery and test notification delivery, live Collector parity through loopback, and reproducible local capacity sampling. Local fixtures use repository settings and disposable stores.
- Available targets — Local repository fixtures and captures. No authorized staging endpoint, named target operator or workload owner, production shadow feed, target credentials, or signed budgets were supplied. Test destinations are local inboxes.

## Local execution

- **RG-AC-02A, regression baseline** — With `QUEUE_PILOT_COLLECTOR` set to the verified local binary, `python -B -m pytest -ra -q -p no:cacheprovider --basetemp captures/.rollout-acceptance-baseline tests --tb=short` passed **108 tests in 313.17 s**. The run included both pilot contracts, Phase 3 scheduling and notification acceptance, and the real Collector recovery scenarios. Baseline output (archived as `baseline-pytest.txt` outside the repository)
- **RG-AC-04A and RG-AC-05B, acceptance additions** — Wrote two public-interface checks to cover scoped pagination and comparison totals, and an acknowledged test receipt across evaluator backup and restore. Both passed on the first run against existing production code, **2 tests in 14.34 s**. The suite exercised implicit scope filtering before pagination and aggregation and checked the restored notification against the exact original receipt and stable transition ID. The restore setup terminates the local dispatch fixture after receipt persistence and before evaluator acknowledgment. No missing product behavior was observed in these tests. Initial test output (archived as `additional-pytest.txt` outside the repository)
- **RG-AC-04A through RG-AC-07A, focused regression** — After making the count and database integrity assertions explicit, `python -B -m pytest -ra -q -p no:cacheprovider --basetemp captures/.rollout-acceptance-recheck tests/test_phase5_access.py tests/test_phase5_lifecycle.py tests/test_phase5_shadow.py --tb=short` passed **12 tests in 54.51 s**. This covers the two additions plus the related access, lifecycle, configuration and shadow regressions. Recheck output (archived as `recheck-pytest.txt` outside the repository)
- **RG-AC-02A and RG-AC-06A/B, local collection and shadow rehearsal** — Ran `python -B -m pilot.profile_demo --out <direct>` and the same demo with `--collector-endpoint http://127.0.0.1:4318/v1/logs` against the local Collector. Each path accepted 189 records and matched **18/18** expected verdicts across six profiles. Each had zero baseline false passes, zero false failures, six expected insufficient-evidence outcomes, and 12 durable test inbox receipts. The deliberately loose 75% shadow candidate passed a case where the baseline failed. That candidate remains on hold for the real operator review. [Direct report](evidence/rollout-acceptance-local/direct/summary.json) · [Collector report](evidence/rollout-acceptance-local/collector/summary.json)
- **RG-AC-02A, independent replay and parity check** — Ran the public `profile-audit` command against the frozen oracle for each transport. Both passed. Replayed every persisted provisional and final result twice in each store, for **144 exact replay checks**. The 18 corresponding direct and Collector cases matched on verdict, quality, eligible/observed/covered counts, coverage and finality. SQLite integrity and foreign-key checks passed on 14 evaluator and test-inbox databases. [Direct CLI audit](evidence/rollout-acceptance-local/direct/public-audit.json) · [Collector CLI audit](evidence/rollout-acceptance-local/collector/public-audit.json) · [Replay, SQLite checks and source fingerprints](evidence/rollout-acceptance-local/evidence-verification.json)
- **RG-AC-05A, local receiver recovery** — `python -B -m pilot.profile_demo --mode recovery --profile microservices --out <receiver-recovery>` induced one failed export. The receiver resumed transport after **0.297 s**. The first usable recovered result appeared after **5.204 s**. The run reconciled 3/3 expected results with one expected insufficient outcome. The baseline separately covered actual Collector interruption and post-cutoff recovery. [Receiver recovery report](evidence/rollout-acceptance-local/receiver-recovery/summary.json)
- **RG-AC-07A, paging hold checks** — The baseline rejected a local `delivery=live` configuration and verified that the disabled configuration sent no receipts. Explicit test mode delivered to a disposable local inbox. Release review held promotion because the gate register has no target sign-offs or separate authorization.

### RG-AC-07A release checklist walkthrough

| Prerequisite left open | Decision and evidence |
| --- | --- |
| One or more of RG-01 through RG-06 | Hold. All six gates currently have outstanding target evidence in the register. |
| Separate explicit user authorization | Hold even with an otherwise complete package. The approval in this session is for acceptance testing and directs that paging remain disabled. |
| Reviewed live destination and configuration | Hold even with closed gates and user authorization. The current application was exercised with a local test inbox and rejected live delivery configuration. A live destination and change record were not supplied. |

### RG-AC-03A local capacity probes

Each case ran `python -B -m pilot.profile_demo` on Windows build 19045 with eight logical CPUs, Python 3.14.2, SQLite 3.50.4 and protobuf 6.33.5. The steady and burst cases used the real local publication clock and synthetic event times. The backfill uses the historical evaluation frontier. Delay includes usable finals only. Insufficient results remain in agreement counts. Sampled WAL bytes were zero between evaluation batches. Peak storage inside a transaction was outside that sampling.

| Local case | Rules / finals | Records / wire bytes | Ingest elapsed | Capture / SQLite bytes | Evaluation drain | Usable-verdict p95 | Operator queries |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [Single-profile steady](evidence/rollout-acceptance-local/steady-one/summary.json) | 1 / 30 | 260 / 48,707 | 0.152 s | 78,981 / 483,328 | 2.797 s | 8.648 s, 20 usable | 3 |
| [Six-profile steady](evidence/rollout-acceptance-local/steady-six/summary.json) | 24 / 720 | 1,890 / 385,306 | 0.820 s | 607,860 / 7,323,648 | 97.262 s | 100.025 s, 480 usable | 25 |
| [Six-profile burst](evidence/rollout-acceptance-local/burst-six/summary.json) | 24 / 720 | 1,890 / 385,306 | 0.526 s | 607,860 / 7,286,784 | 97.073 s | 99.003 s, 480 usable | 25 |
| [Single-profile backfill](evidence/rollout-acceptance-local/backfill-300/summary.json) | 1 / 300 | 2,600 / 489,066 | 0.389 s | 790,756 / 3,309,568 | 140.789 s | 137.983 s, 200 usable | 11 |

The runner used `--mode steady --profile microservices --windows 30 --rules 1`, `--mode steady --windows 30 --rules 4`, `--mode burst --windows 30 --rules 4` and `--mode backfill --profile microservices --windows 300 --rules 1`. Steady and burst inter-batch pauses were 50 ms and 10 ms. The local labels comprised a single environment and one or six profile values. The four probes matched **1,770/1,770** expected results with zero false passes or failures and 590 expected insufficient-evidence outcomes. The figures are local fixture measurements. RG-AC-03B still requires target usage, pricing and operator budgets. [Probe exit statuses](evidence/rollout-acceptance-local/probe-results.tsv)

## Clean Code review record

- Change reviewed — Two additional local rollout acceptance checks in `tests/test_phase5_access.py` and `tests/test_phase5_lifecycle.py`.
- Reviewer and scope — Codex, 2026-12-29 UTC. Reviewed the two changed test modules and their use of existing fixtures and public commands. Production code was not changed.
- Automated checks — Both changed files compiled without writing bytecode. The initial two checks and 12 related tests passed.

| Check | Result | Evidence |
| --- | --- | --- |
| Names communicate the relevant behavior | Pass | Test names identify scope before aggregation and receipt reconciliation after restore. |
| Responsibilities and abstraction are clear | Pass | Fixtures arrange known inputs. HTTP and CLI actions exercise real public entry points. Assertions check scoped data and durable results. |
| Control flow, errors and side effects are clear | Pass | Dispatch is terminated in a `finally` block after a durable local marker. Tests use disposable databases and the test inbox. |
| Shared rules and setup are reused | Pass | Uses existing alert-window, scoped server, and outbox fault fixtures. Expected totals come from the fixture population. |
| Comments explain rationale | N/A | Names and synchronization calls make the test steps explicit. The execution record explains why receipt persistence precedes interrupted acknowledgment. |
| Tests make expected results explicit | Pass | Checks result IDs, page termination, exact counts and traffic classes, receipt equality, delivered state, replay equality and SQLite integrity. |

Findings — None. Gate decision — Pass for the two added local acceptance checks. No deviations were proposed or approved.

## Criteria and target blockers

| Acceptance IDs | Required sign-off and exact outstanding dependency |
| --- | --- |
| RG-AC-01A | Blocked. Need each profile’s named owner, native source and independent inventory sample, signed unit/deadline/coverage definitions, sample minimums, agreement and delay/recovery targets. |
| RG-AC-02A | Local baseline passed. This criterion supplies the regression and replay portion of RG-02. |
| RG-AC-02B | Staging blocked. Maintainer and owners must qualify the native target adapters and scope. Need staging source endpoints, isolated fault fixtures and permission to run them. |
| RG-AC-02C | Production pilot blocked. Need independently captured workload and evidence-availability ledgers, IDs that match source outcomes to evaluator runs, and permission to reconcile them with the target evaluator. |
| RG-AC-03A | Target measurement blocked. Operator and platform capacity owner must approve host/source equivalence, rule/query/workload mix, retention, soak interval and per-metric budgets. Need authorized staging load access. |
| RG-AC-03B | Blocked. Need signed budget, billable rate and usage records, an attribution method and approved comparison period. |
| RG-AC-04A | Local checks passed. Target verification blocked on target tenants, test principals and grants, approved roots, and deployment service identity, IAM, TLS and ACL evidence. |
| RG-AC-04B | Local checks passed. Target verification blocked on an inventory of target persistence and redaction boundaries, signed retention/deletion policy and access to approved canary and lifecycle paths. |
| RG-AC-05A | Local recovery passed. Target verification blocked on authorized disruption windows, service and test-inbox access, approved status/alert routes and recovery objectives. |
| RG-AC-05B | Local component restore checks passed. Target drill blocked on backup and isolated restore rights, trusted current deletion records, source generations and test-inbox access, and approved recovery limits. |
| RG-AC-05C | Local rule/config rollback regressions passed. Target exercise blocked on an approved change window, target rule boundary and configuration versions, and operator review. |
| RG-AC-06A | Local shadow rehearsal ran. Target comparison blocked on the designated feed, independently labeled healthy/incident samples, observation interval and named reviewers. The local candidate intentionally remains on hold. |
| RG-AC-06B | Local test-inbox delivery and rollback passed. Need target test destination, operator walkthrough and signed threshold and acceptance decisions with workload owners. |
| RG-AC-07A | Local safe-shadow tests and release checklist completed. The decision is hold and paging is disabled. |
| RG-AC-07B | Blocked. RG-01 through RG-06 await target evidence, and no reviewed live destination/configuration or separate explicit user authorization for paging was supplied. |
