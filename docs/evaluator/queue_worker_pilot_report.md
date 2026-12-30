# Queue worker pilot verification report

The local SQLite-backed pilot evaluated the same seeded report as the synchronous pilot. All eight workload scenarios agreed across the direct and Collector paths on counts, coverage, quality, verdict, and finality. All three Collector interruption-suite cases matched their expected outcomes. The independent audit found zero false passes and zero false failures.

| Workload scenario | Eligible | Timely | Other observed evidence | Verdict |
| --- | ---: | ---: | --- | --- |
| Healthy | 24 | 24 | Full coverage | Pass |
| Higher rate, one worker | 120 | 120 | Full coverage | Pass |
| Higher rate, four workers | 120 | 120 | Full coverage | Pass |
| Slowdown with retries | 24 | 16 | Eight late completions, backlog grew and drained | Fail |
| Crash and redelivery | 24 | 24 | First durable report survived the crash and was acknowledged on redelivery | Pass |
| Retry exhaustion and redrive | 24 | 16 | Eight dead letters followed by late successes | Fail |
| Confirmed pending | 24 | 16 | Eight missing completions with verified full coverage | Fail |
| Lost outcomes | 24 | 16 | Eight known terminal transitions missing from OTLP, 66.7% coverage | Insufficient evidence |

| Collector scenario | Independent timely outcomes | Timely outcomes visible by cutoff | Verdict |
| --- | ---: | ---: | --- |
| Control | 24 | 24 | Pass |
| Recovery before cutoff | 24 | 24 | Pass |
| Recovery after cutoff | 24 | 0 | Final insufficient evidence |

The recovery runs restored delivery 3.24 seconds and 7.25 seconds after confirmed Collector shutdown, respectively. The late-recovery result was identical in the capture taken at cutoff and the capture containing the subsequently delivered records. The default job deadline is one second. The higher-rate comparison uses 2.5 seconds, and the matched Collector suite uses 3.5 seconds so the consumers can start after the window seal and the Collector can be stopped first. The telemetry allowance is five seconds throughout.

## Verification

- Executed the full pytest suite with Collector v0.167.0 enabled. All 20 tests passed. This included real process termination and restart, audit tampering, deadline and coverage boundaries, stale leases, and the shared CLI. The fresh synchronous pilot passed all six scenarios, and the fresh and retained synchronous captures replayed successfully.
- Inspected the fault diagnostics and their correlated durable histories. The slowdown showed an eight-job backlog and subsequent drain. The redrive preserved both terminal transitions. The crash case preserved the first report timestamp and a single durable output. The late Collector run preserved workload success in the independent audit while withholding the telemetry verdict.
- Reviewed deadline arithmetic and claim recovery. Eligibility uses a half-open UTC interval, and integer comparisons include exact deadline and receipt equality. Receipt filtering runs before authoritative evidence can contribute to a verdict. A reclaimed lease increments its token, and stale writes cannot overwrite the owner or the preserved report.
- Reviewed all eight acceptance criteria against the frozen evidence and the [traceability matrix](requirements_traceability.md). There are no outstanding implementation requirements for the local pilot. The run measures batch verdict delay and cutoff delay separately. The backlog and recovery figures apply to this local experiment. Production workload objectives and broker-specific failure semantics require their own verification.

The [direct audit](../../captures/queue-pilot-v1/audit.json), [Collector parity audit](evidence/queue-pilot-collector-v1/audit.json), and [Collector outage audit](../../captures/queue-pilot-outage-v1/audit.json) contain the scorecards and per-scenario counts. The outage run also retains the [process and transport timestamps](../../captures/queue-pilot-outage-v1/run.json) and the [cutoff-only result](../../captures/queue-pilot-outage-v1/at-cutoff/results.json).

## Reproduce locally

```powershell
python -B -m pilot.queue_run --out captures/queue-rerun
python -B -m pilot.evaluate validate captures/queue-rerun
python -B -m pilot.evaluate evaluate captures/queue-rerun
python -B -m pilot.evaluate replay captures/queue-rerun
python -B -m pilot.evaluate audit captures/queue-rerun
```

With a local Collector binary, use the same runner for the outage suite. Omit `--collection-suite` to run the eight workload scenarios through the Collector.

```powershell
$env:QUEUE_PILOT_COLLECTOR = 'C:/path/to/otelcol.exe'
python -B -m pilot.queue_run --out captures/queue-outage-rerun --collector $env:QUEUE_PILOT_COLLECTOR --collection-suite
python -B -m pytest -q -p no:cacheprovider --basetemp captures/.queue-tests tests
```
