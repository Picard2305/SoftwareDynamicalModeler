# Collector outage test

## Test contract

Run two six-second windows with the same 24-request schedule and seeded report. Keep the API and capture backend running within each window. The control Collector stays online. In the fault window, terminate the Collector process about two seconds after dispatch begins, keep it down for about two seconds, and start a new process using the same configuration. Determine the outage bounds from the confirmed process exit and the restart request. The harness inherits the pilot's 5,000 ms evaluation lateness default. Use `--lateness-ms 2000` to reproduce the original cutoff. The request deadline, objectives, and coverage minimum follow the pilot contract.

Send logs continuously in both windows. The caller-outcome publisher retries failed sends for up to one second from observation. Admissions, server diagnostics, and the window seal have a five-second publisher retry allowance. The separate allowances keep the eligible population visible while measuring caller-outcome loss. The original synthetic publisher filter is disabled. The Collector's own export queue and retries stay disabled.

| Window | Expected evidence | Expected verdict |
| --- | --- | --- |
| Online control | 24 validated responses, all 24 caller outcomes captured | Pass |
| Real Collector outage | 24 validated responses, all admissions captured, some caller outcomes expire and some recover after restart, with new outcomes flowing again | Insufficient evidence |

Which IDs expire depends on when their results are produced relative to the actual process stop and restart. Verify them against backend receipt times, per-record publisher dispositions, and the independent client ledger. Recompute both verdicts from captured OTLP and verify replay in original, reversed, and duplicated order.

For the extended-retry rerun, allow five seconds for caller outcomes to remain pending. Keep the load, process stop and restart schedule, Collector configuration, and evaluation cutoff unchanged. Require all 24 caller outcomes in the backend strictly before the cutoff, no expired outcomes, a passing verdict, and matching replay.

For the post-cutoff restart, stop the Collector at the same point, then wait 7.5 seconds to request restart. Allow all publisher records to retry for 12 seconds. Keep the same six-second traffic window and two-second lateness allowance. Save and evaluate the live backend capture at the cutoff while the Collector is still offline. Expect every caller outcome to arrive eventually, but only the pre-outage outcomes to arrive by the cutoff. The window seal also travels through the Collector and is expected to arrive late. Require insufficient evidence at the cutoff and after restart, and verify replay separately against both saved evaluations.

## Observed run

OpenTelemetry Collector v0.167.0 exited and restarted with a new PID. The confirmed offline interval before requesting restart was 2.112 seconds, and the receiver passed its readiness probe 376 ms after the restart request. The outage publisher recorded 12 failed OTLP export attempts. In both windows the independent client validated all 24 HTTP responses within the deadline, and the backend retained every admission and server result.

| Window | Eligible | Caller outcomes captured | Coverage | Observed caller p95 | Verdict |
| --- | ---: | ---: | ---: | ---: | --- |
| Online control | 24 | 24 | 100% | 11.227 ms | Pass |
| Real Collector outage | 24 | 17 | 70.833% | 10.644 ms | Insufficient evidence |

All IDs below have the prefix `collector_outage-`.

| IDs | Evidence |
| --- | --- |
| `0000`–`0007` | Delivered before the Collector exited |
| `0008`–`0014` | Completed while the Collector was offline, then expired in the publisher after four or five attempts. No caller outcome appears in the raw backend capture. |
| `0015`–`0016` | Completed while the Collector was offline and arrived on retry after restart, 883 ms and 634 ms after client completion |
| `0017` | Completed during Collector startup and arrived on its second attempt |
| `0018`–`0023` | Completed after readiness and all arrived |

The missing outcomes lowered coverage below the 100% threshold, so the evaluator returned insufficient evidence even though all client responses were valid. Recovery came from the original publisher retrying its retained records after the new Collector started. Both captures reproduced their saved results on replay with original, reversed, and duplicated records.

The [comparison](evidence/collector-outage/comparison.json) lists the IDs for each phase. The [process timeline](evidence/collector-outage/outage/process.json), [publisher export record](evidence/collector-outage/outage/export.json), [raw OTLP capture](evidence/collector-outage/outage/otlp.jsonl), and [client validation ledger](evidence/collector-outage/outage/client-validation.jsonl) support the outage classification.

## Extended-retry rerun

With the caller-outcome retry window increased from one to five seconds, all 24 outcomes reached the backend before the evaluation cutoff. Coverage rose from 70.833% to 100% and the outage verdict returned to **pass**. The last outcome arrived 2.157 seconds before the cutoff. The independent ledger confirmed 24 valid reports, and caller p95 was 10.833 ms.

The new Collector was ready 386 ms after the restart request, following a confirmed offline interval of 2.118 seconds. The publisher retried and recovered all nine outcomes produced while the Collector was offline (`0008`–`0016`), including the seven that expired with the one-second window. The longest outcome delivery lag was 2.508 seconds. Nothing expired. The Collector configuration and the frozen evaluation contract matched the first outage run byte for byte.

Replay matched the saved extended-retry control and outage results in original order, reversed, and with duplicates. [Extended-retry comparison](evidence/collector-outage-retry/comparison.json) · [Outage results](evidence/collector-outage-retry/outage/results.json) · [Replay checks](evidence/collector-outage-retry/outage/replay.json)

## Restart after the evaluation cutoff

The Collector remained offline for 7.608 seconds, with restart requested 1.574 seconds after the cutoff. The frozen evaluation contract and Collector configuration matched the extended-retry run. The publisher retained records for 12 seconds and eventually delivered all 24 caller outcomes. The independent ledger confirmed 24 valid reports before their individual request deadlines.

| First backend receipt | Request ID suffixes | Outcomes |
| --- | --- | ---: |
| By the cutoff | `0000`–`0007` | 8 |
| 1.915 seconds after the cutoff | `0008`–`0023` | 16 |

The live cutoff snapshot returned **insufficient evidence** because the window seal had not arrived. The seal and the remaining admissions arrived late with the 16 outcomes. The full capture still returned **insufficient evidence** because the seal was late and only eight of the 24 admissions were available by the cutoff. Removing the late caller outcomes from the full capture reproduced the entire evaluation result. Both the cutoff snapshot and the full capture replayed exactly in original order, reversed, and with duplicates.

The first run received a retried export batch twice. The evaluator deduplicated those records correctly. The verification harness was updated to compare first backend receipts, then passed the rerun and the first capture with duplicates. [Post-cutoff comparison](evidence/collector-outage-late/comparison.json) · [Live cutoff evaluation](evidence/collector-outage-late/outage/at-cutoff/results.json) · [Full evaluation after restart](evidence/collector-outage-late/outage/results.json)

## Re-evaluation with a longer lateness allowance

The same byte-for-byte outage capture was evaluated separately with a five-second lateness allowance. The original two-second contract, live cutoff snapshot, and full-capture evaluation were preserved. The allowance was the only rule change.

| Lateness allowance | Caller outcomes admitted | Verdict |
| --- | ---: | --- |
| Original, 2 seconds | 8 of 24 | Insufficient evidence |
| Extended, 5 seconds | 24 of 24 | Pass |

The extended cutoff admitted the window seal, remaining admissions, and caller outcomes `collector_outage-0008` through `collector_outage-0023`. The latest backend receipt preceded the extended cutoff by 1.085 seconds. Coverage reached 100%, caller p95 was 7.523 ms, and all 24 outcomes matched the independent client ledger. Replay reproduced the original and extended results in original order, reversed, and with duplicate records.

[Side-by-side comparison](evidence/collector-outage-late/extended-cutoff/comparison.json) · [Extended evaluation](evidence/collector-outage-late/extended-cutoff/results.json) · [Extended replay](evidence/collector-outage-late/extended-cutoff/replay.json)

### Minimum passing allowance for this capture

The evaluator accepts whole milliseconds. Every valid allowance from 1,001 through 3,914 ms returned insufficient evidence. At **3,915 ms**, the verdict passed with all 24 outcomes and 100% coverage. The final required batch, containing the window seal, 16 admissions, and 16 caller outcomes, arrived 3,914.9777 ms after window close. It missed the 3,914 ms cutoff by 0.9777 ms and preceded the 3,915 ms cutoff by 0.0223 ms.

Both boundary evaluations replayed in original order, reversed, and with duplicates. The original and five-second evaluation artifacts were preserved byte for byte. [Threshold comparison](evidence/collector-outage-late/lateness-threshold/comparison.json) · [3,914 ms evaluation](evidence/collector-outage-late/lateness-threshold/below/results.json) · [3,915 ms evaluation](evidence/collector-outage-late/lateness-threshold/threshold/results.json)

### Stability across five repetitions

Five sequential repetitions used the same Collector configuration, six-second traffic window, 7.5-second configured outage, and 12-second publisher retry windows. Every run eventually delivered all 24 caller outcomes. For each full capture, the evaluator checked every valid whole-millisecond allowance up to its first pass and saved the evaluations one millisecond below and at that threshold.

| Run | One millisecond below | Minimum passing allowance | Verdict at 3,915 ms |
| --- | ---: | ---: | --- |
| 1 | 4,019 ms | 4,020 ms | Insufficient evidence |
| 2 | 3,931 ms | 3,932 ms | Insufficient evidence |
| 3 | 4,090 ms | 4,091 ms | Insufficient evidence |
| 4 | 3,890 ms | 3,891 ms | Pass |
| 5 | 3,932 ms | 3,933 ms | Insufficient evidence |

The observed minimums spanned 200 ms with a median of 3,933 ms. Each below-threshold evaluation admitted 8 of 24 outcomes and returned insufficient evidence. Each minimum admitted 24 of 24 and passed. All ten boundary evaluations replayed exactly with original, reversed, and duplicated records. Checksums verified that all 92 pre-existing capture files were preserved. [Five-run comparison and per-run replay checks](evidence/collector-outage-stability/comparison.json)

### Fixed 5,000 ms allowance across the five repetitions

Re-evaluating the same five byte-identical captures at 5,000 ms admitted 24 of 24 caller outcomes in every run, yielding 100% coverage and five passes. All five results matched replay in original order, reversed, and with duplicates.

| Run | Margin from last required backend receipt to cutoff |
| --- | ---: |
| 1 | 980.049 ms |
| 2 | 1,068.803 ms |
| 3 | 909.258 ms |
| 4 | 1,109.204 ms |
| 5 | 1,067.678 ms |

Run 3 had the smallest margin at **909.258 ms**. The latest raw receipt and the latest required receipt had the same timestamp in each capture. Checksums verified that all 248 pre-existing capture and evaluation files were preserved. [Fixed-allowance results and replay checks](evidence/collector-outage-stability/fixed-5000-ms/comparison.json)

### Live rerun with the inherited default and historical override

Both runs used the same six-second traffic window, 7.5-second configured outage, and 12-second publisher retry windows. The independent client validated all 24 reports in each run and the backend eventually received all 24 outcomes.

| Harness setting | Outcomes received by cutoff | Verdict |
| --- | ---: | --- |
| Inherited pilot default, 5,000 ms | 24 of 24 (100%) | Pass |
| Explicit `--lateness-ms 2000` | 8 of 24 (33.333% of the independently verified cohort) | Insufficient evidence |

At 5,000 ms the last caller outcome arrived 945.639 ms before cutoff. At 2,000 ms the remaining 16 outcomes and the window seal arrived 2,016.343 ms after cutoff. Both outage results, both online controls, and the historical cutoff snapshot reproduced their saved results when replayed in original order, reversed, and with duplicates. Checksums verified that all 284 previous capture and evaluation files were preserved. [Default and override comparison](evidence/collector-outage-lateness-default/comparison.json)

### Restart after the 5,000 ms default cutoff

The run used an 11-second configured outage and 18-second publisher retry windows. The Collector was confirmed offline for 11.124 seconds. Restart was requested 2.099 seconds after cutoff. The independent client validated all 24 reports, and the backend eventually received all 24 outcomes.

| First receipt | Request ID suffixes | Outcomes |
| --- | --- | ---: |
| By the cutoff | `0000`–`0007` | 8 |
| 2.619 seconds after cutoff | `0008`–`0023` | 16 |

The live cutoff snapshot had eight admissions and outcomes but no window seal, so the verdict was **insufficient evidence**. The remaining admissions, outcomes, and seal arrived together after restart. The verdict stayed **insufficient evidence**, and removing the 16 late outcomes left the full evaluation unchanged. No publisher records expired. Replay reproduced both the cutoff snapshot and the full evaluation in original order, reversed, and with duplicates. Checksums confirmed preservation of all 325 existing capture and evaluation files. [Verification](../../captures/collector-outage-post-5000ms/verification.json) · [Per-ID receipt timing](../../captures/collector-outage-post-5000ms/comparison.json)

## Rerun

From the workspace root, use a native `otelcol.exe` v0.167.0 and choose a fresh capture directory. The harness starts and stops its own Collector processes on port 4318 and runs its own backend on port 14319.

```powershell
$collectorBinary = Join-Path $env:TEMP 'report-pilot-otelcol-0.167.0-20261227\otelcol.exe'
python -B -m pilot.collector_outage --collector $collectorBinary --lateness-ms 2000 --out captures/collector-outage-rerun
python -B -m pilot.evaluate replay captures/collector-outage-rerun/control
python -B -m pilot.evaluate replay captures/collector-outage-rerun/outage
```

For the extended-retry variant, use the same Collector and set the publisher retention and expected result explicitly.

```powershell
python -B -m pilot.collector_outage --collector $collectorBinary --lateness-ms 2000 --outcome-retention-ms 5000 --expect-full-recovery --out captures/collector-outage-retry-rerun
python -B -m pilot.evaluate replay captures/collector-outage-retry-rerun/outage
```

For a post-cutoff restart, extend the offline interval and both publisher retry windows.

```powershell
python -B -m pilot.collector_outage --collector $collectorBinary --lateness-ms 2000 --offline-ms 7500 --outcome-retention-ms 12000 --other-retention-ms 12000 --expect-late-recovery --out captures/collector-outage-late-rerun
python -B -m pilot.evaluate replay captures/collector-outage-late-rerun/outage/at-cutoff
python -B -m pilot.evaluate replay captures/collector-outage-late-rerun/outage
```

To exercise the same long outage with the inherited pilot default, use the same offline interval and retry windows and require full recovery by the later cutoff.

```powershell
python -B -m pilot.collector_outage --collector $collectorBinary --offline-ms 7500 --outcome-retention-ms 12000 --other-retention-ms 12000 --expect-full-recovery --out captures/collector-outage-default-rerun
python -B -m pilot.evaluate replay captures/collector-outage-default-rerun/outage
```

To keep the Collector offline past the inherited 5,000 ms cutoff, use the longer offline and retry windows.

```powershell
python -B -m pilot.collector_outage --collector $collectorBinary --offline-ms 11000 --outcome-retention-ms 18000 --other-retention-ms 18000 --expect-late-recovery --out captures/collector-outage-post-5000ms-rerun
python -B -m pilot.evaluate replay captures/collector-outage-post-5000ms-rerun/outage/at-cutoff
python -B -m pilot.evaluate replay captures/collector-outage-post-5000ms-rerun/outage
```
