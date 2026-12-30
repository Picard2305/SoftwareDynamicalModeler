# Onboard a workload profile

Use the [profile contracts](phase45_design.md#profile-inventory-and-conclusions) to choose the unit of work and inventory source. Name the workload owner and agree on the eligibility window, successful outcome, deadline, minimum sample size, receipt allowance and target coverage. Record required environments and approved source permissions in the [rollout register](phase45_rollout_gates.md).

## Try the local demo

From the workspace root, with Python 3.14 and `pilot/requirements.txt` installed, choose an unused output directory.

```powershell
python -B -m pilot.profile_demo --out .evaluator-runs/local-profile-demo
python -B -m evaluator --db .evaluator-runs/local-profile-demo/runs.sqlite profile-audit .evaluator-runs/local-profile-demo/oracle.json
python -B -m evaluator --db .evaluator-runs/local-profile-demo/runs.sqlite receipts --inbox .evaluator-runs/local-profile-demo/test-inbox.sqlite
python -B -m evaluator --db .evaluator-runs/local-profile-demo/runs.sqlite status
```

The demo sends versioned OTLP logs over loopback and stores independent workload facts before exporting telemetry. Open `summary.json` for a baseline and candidate threshold comparison and the test receipt count. Open `workload-ledger.json` for fault assignments and `schedule.json` for the exact rules and windows. To run through the local Collector, start it with `pilot/otel-collector.yaml` and pass `--collector-endpoint http://127.0.0.1:4318/v1/logs`. The demo then binds its receiver on port 14319.

## Define the capture and rule

1. Use the [sample rule definitions](examples/phase45_rules.json). The rule's `profile` selects the calculation and expected OTLP resource identity. Scope includes the environment and workload name. Give each capture cohort a distinct scenario selector.
2. Publish OTLP log events under instrumentation scope `workload-evaluator` version `1`. Set `service.name` to the profile key and `deployment.environment.name` to the registered environment. The normalized log body includes the event kind, scenario and integer event and observation nanoseconds from the same log record. The receiver records receipt time. Use opaque logical IDs. Keep user content, raw tokens and personal identifiers out of supported fields.
3. Publish `inventory` with half-open UTC bounds and the authoritative expected IDs. Publish `admission` for each eligible ID. Intake evidence qualifies through window close plus the receipt allowance. Completion evidence uses the profile deadline and receipt allowance. Keep proof of a missed deadline distinct from telemetry loss.
4. Emit the applicable signal for every authoritative unit. Keep business-outcome records in a validation ledger independently of the publisher so the scorecard can reconcile inventory, verdicts and evidence gaps.

| Profile key | Additional supporting records |
| --- | --- |
| `api_queue` | `api_result` keyed by attempt. Durable `accepted_inventory` and per-operation `accepted` with required child IDs. `child_result` per correlated child, including explicit pending observations at or after deadline. |
| `microservices` | `response` for the validated caller boundary, including timeout or partial-response failure. Downstream diagnostics are optional. |
| `batch` | `admission.due_ns` from the schedule and `manifest` with outcome and validation flag. A missed run needs a scheduler observation at or after due time. |
| `streaming` | `watermark` per roster partition with expected and delivered counts, the watermark and input/output timestamps. |
| `serverless` | `platform_inventory` and `trigger_result` at the logical trigger boundary. Invocation facts contribute diagnostics. |
| `edge` | `sync_inventory` and `upload` with validated work time and signed clock-skew estimate. Observation time records upload. |

5. Atomically publish a descriptor with `capture`, `generation`, and `complete_through_ns`. The generation must represent receipts through the declared frontier even if its cohort is empty. Register the window with `evaluator register`. For imported data use `tick`, `inspect`, `replay`, and `profile-audit`. For a supervised local service use `serve`. See the [runbook](phase45_operator_runbook.md).
6. Run healthy, sparse, coverage-loss and workload-fault cases. Compare to the independent ledger and review unsupported diagnoses. Use the actual provider, broker, scheduler or device fleet for target sign-off.
