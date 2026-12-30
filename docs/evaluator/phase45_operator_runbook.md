# Operate the evaluator in shadow mode

## Start and review

Activate the supplied shadow configuration on a separate shadow database and source tree. A test destination is opt-in. To exercise it, activate a new configuration version using a copy with `delivery` set to `test`, configure test routes with the assigned owners, and pass a separate local `--test-inbox` to `serve`. The application only implements a local test destination.

```powershell
New-Item -ItemType Directory -Path .evaluator-runs -Force | Out-Null
python -B -m evaluator --db .evaluator-runs/shadow.sqlite config activate shadow-v1 --file docs/evaluator/examples/phase45_shadow.json --operator local-ops
python -B -m evaluator --db .evaluator-runs/shadow.sqlite status
python -B -m evaluator --db .evaluator-runs/shadow.sqlite audit-history
```

Use an explicit `--access-policy <path>` before the command to serve governed reads. Policy JSON has `actors` and `sources`. Each actor declares `permissions` using `summary`, `evidence`, `operations`, or `administrator`, a list of exact scopes or `"*"` for an explicitly deployment-wide grant, and `secret_env` naming an injected credential. Each source declares a managed filesystem `root` and an exact `scope`. Put no secrets in the file. Operations metrics represent the local deployment and require an explicit global operations grant. Governed CLI maintenance uses a deployment-wide administrator credential delivered through `EVALUATOR_MAINTENANCE_AUTHORIZATION` as a Basic authorization value. Restrict direct database, directory and service access using the deployment's dedicated OS identities and ACLs. Use a distinct instance, credential set, tree and database for each tenant that requires process and storage isolation.

| Symptom | Operator response |
| --- | --- |
| Due backlog or stale finals | Inspect `status`, then `inspect` the oldest due window. Compare final frontier, publication delay and source generation completeness. Verify scheduler progress and disk headroom. |
| Query failures | Verify the descriptor generation, approved path, backend availability and receipt frontier. Recover the input source before using `retry` on an exhausted slot. |
| Rule failures | Review the pinned rule and evaluator build. Validate the capture schema and replay a retained revision. Stage and preview a correction before activation. |
| Rejected or dropped telemetry | Compare producer-reported drops and freshness with managed ingress rejects and outcome inventory. Check scope and version mapping. An unknown drop count has no measured value. |
| Insufficient evidence | Follow authorized references, inventory and coverage reasons. Prioritize restoring evidence before making a workload diagnosis. |
| Failed objective with verified coverage | Follow the workload route. For mixed workflows inspect API acknowledgement, durable acceptance, joined/accepted, required children, and the original deadline. |
| Delivery failure | Inspect `alerts`, check destination health, and retry the existing transition. Verify the independent inbox receipt by transition ID. |

## Recovery and rollback

- Back up the evaluator database with `backup <destination> --operator <actor>`. Restore to an unused path with `restore <backup> <destination> --operator <actor>`, using the current database for deletion reconciliation and identity verification. Retain the current deletion state separately in the operator's backup plan and verify it before recovering from a lost current database. Replay a retained result and inspect audit and delivery state before switching service instances. Back up and test restoration of the selected test inbox and pending source generations independently during a quiesced service window.
- Use `purge --before-ns <UTC nanoseconds> --operator <actor> --dry-run` to review eligible run deletion. `maintain` uses the active age policy. Supply `--managed-root`, `--backup-root` and `--test-inbox` only for the matching managed service directories and inbox. Keep backup and source storage protected and inventory all downstream copies. An expired evidence link returns unavailable. Coordinate storage deletion and old backups with the data owner.
- Use `stage` and `preview` to compare thresholds. Activate rules at a future registered window boundary. To roll back, activate the reviewed previous rule version at the next applicable boundary. Restore operating settings with `config rollback <version> --operator <actor>`. If necessary, remove the test destination and switch to a configuration with disabled delivery.

## Threshold review and production gates

For each profile and review period record workload and operator owners, source, time range, known good and labeled incidents, sample counts, coverage, baseline and candidate thresholds, disagreement cases, false passes and failures, insufficient evidence, verdict delay and recovery. Review sample sizes and link independent evidence, record the tuning decision, and collect sign-off. Use the [rollout gates](phase45_rollout_gates.md) for measured results and named accountability. Live paging remains disabled pending every gate and explicit user authorization.

## Capacity and cost worksheet

Run `python -B -m pilot.profile_demo --mode steady --windows 30 --rules 4 --out <unused-directory>`. Repeat with `--mode burst` and a separate output. Use `--mode backfill --profile microservices --windows 300 --rules 1` for the bulk case. The harness records local ingest counts/bytes, allowed label values, retained bytes, measured processing and verdict delay, query counts, and backlog samples. Compare the identical workload and query mix on representative target resources.

For each metric, enter the accountable operator, target environment, budget, measured p95 and maximum where appropriate, test duration, and evidence link. Include volume, labels, retained bytes, query rate and fan-out, evaluation rate and lag, backlog drain/recovery, and time to verdict. Estimate cost using observed daily volume, retention days, retained billed bytes, queries, compute hours and usage-based platform charges. Apply the operator-provided unit prices and reconcile against billing observations. Record the budget decision and billable time period in RG-03.
