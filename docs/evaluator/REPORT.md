# Synchronous API telemetry experiment

All six expected verdicts matched and there were zero false passes. The evaluator reconciled 240 eligible requests with 232 collected caller outcomes. Every collected caller outcome agreed by request ID with the independent client record, including its status, duration, and classification. The eight missing outcomes were exactly the planned interruption.

## Expected versus observed

The [pilot contract](PILOT.md) required at least 95% timely valid reports, caller p95 at most 250 ms, and 100% caller outcome coverage. The caller deadline was 1,000 ms except in the 150 ms timeout scenario. Throughput counts admitted requests over each two-second window. Terminal latency includes errors and timeouts. Counts and percentiles reflect the telemetry available to the evaluator.

| Scenario | Eligible | Successes | Errors | Timeouts | Requests/s | p95 / p99 (ms) | Coverage | Expected | Observed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| Baseline | 24 | 24 | 0 | 0 | 12 | 6.535 / 7.180 | 24/24 (100%) | Pass | Pass |
| Higher rate | 120 | 120 | 0 | 0 | 60 | 7.012 / 7.566 | 120/120 (100%) | Pass | Pass |
| Slowed dependency | 24 | 24 | 0 | 0 | 12 | 435.767 / 436.968 | 24/24 (100%) | Fail | Fail |
| API error burst | 24 | 16 | 8 | 0 | 12 | 6.796 / 6.861 | 24/24 (100%) | Fail | Fail |
| Client timeouts | 24 | 0 | 0 | 24 | 12 | 167.437 / 170.224 | 24/24 (100%) | Fail | Fail |
| Telemetry interruption | 24 | 16 | 0 | 0 | 12 | 7.694 / 7.694 | 16/24 (66.667%) | Insufficient evidence | Insufficient evidence |

- At 60 requests/s, all 120 reports arrived valid by the deadline. This was a two-second, single-host window.
- Adding 425 ms inside the SQLite dependency raised dependency p95 from 2.339 ms to 431.883 ms. All 24 reports still met the 1,000 ms deadline, while caller p95 exceeded the 250 ms objective. The HTTP 503 burst instead failed on the success ratio, with eight matching caller and server errors.
- In the timeout scenario, all 24 client expirations remained deadline misses after the server generated all 24 reports. The server recorded 24 disconnected writes. The measured timeout p95 was 167.437 ms because the duration records when the local client resumed and observed expiration. The success predicate still used the configured 150 ms deadline.
- During the publisher interruption, admission records and server results continued for all 24 requests. The validation record independently confirmed 24 valid reports. The evaluator saw 16 caller outcomes and correctly withheld a workload verdict. Zero observed errors and timeouts in the table describe those 16 visible outcomes.

## Review and verification

**Code review verdict · APPROVE for the synchronous local pilot.** The first run captured traffic but failed during Windows fixture cleanup because the seed database connection remained open. Review also found that the client needed to honor the declared response length, and the lateness check needed backend receipt timestamps. The revised implementation closes the database, rejects truncated responses even when the available bytes match the report, and measures collection lateness at backend receipt. Two complete runs after the fixes passed the scenario and independent reconciliation checks.

Replay matched the saved results for the original, reversed, and duplicated inputs. Additional checks moved a caller outcome beyond the cutoff and introduced conflicting caller outcomes. Both cases returned insufficient evidence. A late duplicate preserved the original on-time result. A standalone endpoint check returned the expected seeded report. The final captured run had no unexplained discrepancies.

## OpenTelemetry Collector verification

The original run sent OTLP/HTTP directly to the local capture backend. The follow-up ran the same frozen contract through **publisher → Collector on port 4318 → local OTLP backend on port 14319 → evaluator**. It used the checksum-verified Windows x64 core Collector v0.167.0. The first Collector run exposed a deprecated exporter alias. The final run used `otlp_http` and passed all six scenarios. [OpenTelemetry Collector release and published checksum](https://github.com/open-telemetry/opentelemetry-collector-releases/expanded_assets/v0.167.0)

| Scenario | Direct verdict | Collector verdict | Caller coverage in each capture |
| --- | --- | --- | --- |
| Baseline | Pass | Pass | 24/24 (100%) |
| Higher rate | Pass | Pass | 120/120 (100%) |
| Slowed dependency | Fail | Fail | 24/24 (100%) |
| API error burst | Fail | Fail | 24/24 (100%) |
| Client timeouts | Fail | Fail | 24/24 (100%) |
| Telemetry interruption | Insufficient evidence | Insufficient evidence | 16/24 (66.667%) |

Both paths captured the same event inventory by scenario, event type, and request ID. Each had 6 window seals, 240 admissions, 232 caller results, and 240 server results. Both had zero false passes, the same eight missing caller IDs, and the same 24 timeouts with late server successes. The original, reversed, and duplicated replay inputs all reproduced each capture's own saved results. Caller latency varied between the two live runs while verdicts and coverage agreed.

The interruption in the six-scenario suite was injected in the caller-outcome publisher while the Collector stayed online and the service continued handling requests. [Comparison](evidence/pilot-collector/comparison.json), Collector startup log (archived as `collector.log` outside the repository), and [Collector run results](evidence/pilot-collector/results.json).

A [separate real process-outage test](OUTAGE.md) terminated and restarted the Collector during live traffic. Coverage fell from 100% to 70.833% and the verdict changed from pass to insufficient evidence. Seven publisher outcomes expired, two produced while the Collector was offline were recovered on retry, and both captures replayed exactly.

## Six-scenario rerun with the 5,000 ms default

The default evaluation lateness allowance is now **5,000 ms after window close**. The full suite ran through Collector v0.167.0 using the default configuration. The frozen contract differed from the earlier Collector run only in its lateness allowance.

| Scenario | Admitted caller outcomes | Coverage | Verdict |
| --- | ---: | ---: | --- |
| Baseline | 24/24 | 100% | Pass |
| Higher rate | 120/120 | 100% | Pass |
| Slowed dependency | 24/24 | 100% | Fail |
| API error burst | 24/24 | 100% | Fail |
| Client timeouts | 24/24 | 100% | Fail |
| Telemetry interruption | 16/24 | 66.667% | Insufficient evidence |

All verdicts and coverage figures matched both earlier six-scenario captures. The audit matched 232 collected outcomes to the independent client ledger, and all 24 client timeouts remained misses after the server generated the reports. The publisher interruption left the same eight outcome IDs missing. Replay matched in original order, reversed, and with duplicates. Checksums confirmed that all 274 earlier capture and evaluation files were preserved. [New comparison](../../captures/pilot-collector-5000ms/comparison.json) · [Frozen contract](../../captures/pilot-collector-5000ms/contract.json) · [Replay checks](../../captures/pilot-collector-5000ms/replay.json)

## Rerun on Windows

Run from the workspace root with Python 3.14.2. Install the pinned packages if they are absent. Choose a fresh output directory for each run.

```powershell
python -m pip install -r pilot/requirements.txt
python -B -m pilot.run --out captures/pilot-rerun
python -B -m pilot.evaluate validate captures/pilot-rerun
python -B -m pilot.evaluate evaluate captures/pilot-rerun
python -B -m pilot.evaluate audit captures/pilot-rerun
python -B -m pilot.evaluate replay captures/pilot-rerun
```

Use `--config path/to/scenarios.json` to supply a modified copy of [the scenario definitions](../../pilot/scenarios.json), including matching expected outcomes for the audit. For a standalone API smoke check, run `python -B -m pilot.api --port 8080` in one terminal and run the request below in another.

```powershell
curl.exe -fsS -H "X-Pilot-Request-ID: demo-0000" http://127.0.0.1:8080/report
```

With native OpenTelemetry Collector v0.167.0 available, run `otelcol validate --config=pilot/otel-collector.yaml`, then start `otelcol --config=pilot/otel-collector.yaml` in one terminal. Run the experiment below in another. The runner starts the local OTLP backend on port 14319 and sends to the Collector on port 4318.

```powershell
python -B -m pilot.run --collector --out captures/pilot-collector-rerun
python -B -m pilot.evaluate audit captures/pilot-collector-rerun
python -B -m pilot.evaluate replay captures/pilot-collector-rerun
```

The retained run is in [captures/pilot-v1](evidence/pilot-v1). It contains the [frozen contract](evidence/pilot-v1/contract.json), [OTLP capture](evidence/pilot-v1/otlp.jsonl), [client validation ledger](evidence/pilot-v1/client-validation.jsonl), [scenario results](evidence/pilot-v1/results.json), [audit](evidence/pilot-v1/audit.json), and [replay checks](evidence/pilot-v1/replay.json).
