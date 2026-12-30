# Telemetry evaluator

Run from the Python project root with the pinned Python version and initialized `sdmodeler` submodule. To install both applications and their test dependencies:

```powershell
python -m pip install -r requirements-test.txt -r requirements-evaluator.txt
python -m pip check
python -B -m sdmodeler run --help
python -B -m evaluator --help
```

Choose a fresh path for each run. Both demos run on loopback and keep paging disabled. Their output directories are separate from the research inputs.

```powershell
python -B -m pilot.profile_demo --out .evaluator-runs/profile-demo
python -B -m evaluator --db .evaluator-runs/profile-demo/runs.sqlite profile-audit .evaluator-runs/profile-demo/oracle.json
python -B -m pilot.native_queue_demo --out .evaluator-runs/native-smoke
python -B -m evaluator --db .evaluator-runs/native-smoke/evaluation/runs.sqlite inspect
```

The six-profile demo includes the test inbox. The native smoke submits two synthetic jobs using the existing queue app and records the actual client HTTP responses. Both receive HTTP 202. One worker execution succeeds and the fixture makes the other fail. The output shows acceptance pass and observed completion fail, with the source and derived files in different directories.

## Import a closed queue-demo run

Produce a closed queue run with `run_metadata.json`, `jobs.csv` and `lifecycle-events.jsonl`. Save an independent caller ledger with schema `1`, matching `run_id`, integer `window_start_ns` and `window_ms`, and an `attempts` array. Each entry contains `job_id`, `attempt`, UTC nanoseconds `offered_ns` and `observed_ns`, monotonic nanoseconds `offered_monotonic_ns` and `observed_monotonic_ns` from one client clock domain, and `http_status` or null for a recorded timeout. The earliest offer for each logical job defines its cohort. The generated smoke includes a valid ledger. A k6 aggregate summary alone leaves per-job acknowledgments unverified.

```powershell
$import = python -B -m pilot.native_queue --run-dir .evaluator-runs/native-smoke/queue-app --attempts .evaluator-runs/native-smoke/caller.json --out .evaluator-runs/native-import | ConvertFrom-Json
$db = '.evaluator-runs/native-import/runs.sqlite'
$run = @(python -B -m evaluator --db $db register $import.manifest | ConvertFrom-Json)[0]
python -B -m evaluator --db $db tick --now-ns $import.complete_through_ns
python -B -m evaluator --db $db replay $run final
```

For the evaluator, import promptly within the selected evidence allowance. If retrying the commands on an older run, increase the explicit `--lateness-ms` only when it reflects the evaluation policy for that run. The derived OTLP capture records when the importer actually received the data, and does not infer historical receipt time. The manifest represents a sealed finite input. Re-registering the same manifest is idempotent. Replaying a stored revision uses its pinned data. Import into a fresh directory to produce a distinct capture generation observation.

The native profile labels the completion basis `observed_worker_completion`. It classifies deadline outcomes using enqueue-to-terminal elapsed bounds in the app’s native clock domain. It preserves input digests, source event IDs and clock-domain provenance. Missing, contradictory, or ambiguous records yield insufficient evidence. The existing SQLite-backed pilot separately verifies durable completion. The native adapter does not write into research artifact directories or export model inputs.

## Verification and release

- Run the evaluator acceptance and regression checks with `python -B -m pytest -ra tests -k "phase3 or phase4 or phase5 or evaluator_integration or native_queue_adapter or queue_rule or queue_pilot or queue_worker"`. With a verified Collector v0.167.0, validate `pilot/otel-collector.yaml` and set `QUEUE_PILOT_COLLECTOR` to its executable for the Collector recovery case. Reserve loopback ports 4318 and 14319 for the Collector test.
- The frozen imported fixtures live in `captures/`. Runtime outputs belong in `.evaluator-runs/` or another fresh directory. The imported verification reports describe standalone evaluator runs. [Import provenance](import-provenance.json) · [Standalone acceptance results](rollout_acceptance_results.md)
- The [operator runbook](phase45_operator_runbook.md) covers governed access, shadow configuration, and rollback. [Rollout gates](phase45_rollout_gates.md) still require target evidence and separate live paging authorization.
- The [integration audit](integration_results.md) records the clean install, synthetic smoke, archived-analysis regression and rollback rehearsal.
