# RG-01 verification and RG-02 correctness audit

**RG-01 is verified for the six designated staging workloads. RG-02 is in progress. Live paging is disabled.** The user is the workload owner for all six profiles, approved the v1 objectives and targets, and confirmed the SQLite offline report client with evidence-only sync as the final workload designation. A change to the designated workload or its authoritative sources requires another scope reconciliation.

## RG-AC-01A · Approved source and sample reconciliation

| Workload | Independent source and outcome evidence | Verified finals |
| --- | --- | --- |
| API-backed queue · `POST /reports` and durable worker | Caller submissions and acknowledgments, SQLite required-child plans and committed output. Joined 120/120 in each case. The retry reused its logical ID. | Normal 120/120 timely completions, pass. Boundary 118/120, fail, despite 120/120 timely acknowledgments. |
| Synchronous · `GET /report` | Caller admission and response/timeout ledger. Joined all 120 callers in each case. | Normal 120/120 within two seconds, pass. Boundary 120 caller timeouts despite later server responses, fail. |
| Batch · queue-analysis reproduction | Explicit UTC schedule, roster and independently validated artifacts. | One valid partition passed. A separate successful job with an invalid manifest failed. |
| Streaming · Redis Streams to SQLite | Broker offsets, two-partition inventory and durable sink checkpoints. | 24/24 commits passed. 23/24 failed. Withholding one checkpoint returned insufficient evidence despite all 24 durable commits. |
| Serverless · local Lambda emulation | Logical trigger inventory, invocation links and independently validated SQLite outcomes. | 120/120 timely triggered outcomes passed. 118/120 failed, with 121 invocations for 120 triggers. |
| Offline/edge · SQLite client with evidence-only sync | Enrollment manifest, device journal and independent receipt ledger. Joined 32/32 operations across two devices in each case. | Buffered work passed at 32/32. The skew boundary measured 150.475 ms on one device, leaving 16/32 verified and an insufficient-evidence verdict. |

The staging source reconciliation checked 13 finals against the recorded normal and boundary outcomes. All 13 replayed exactly. The two expected insufficient-evidence cases were streaming and offline/edge. The measured two-device edge rehearsal uses the staging receiver; the installed companion also passed the managed Collector and replay checks on the candidate branch. [Sample reconciliation and source hashes](evidence/rg01-rg02/rg01-sample-reconciliation.json) · [Offline client audit](../offline_report_client_audit.md)

## RG-02 · Profile correctness

| Acceptance criterion | Evidence and status |
| --- | --- |
| **RG-AC-02A** · Local contracts and replay | Passed. A fresh Windows run on `ef64d87` passed 80 tests across all six profiles, the shared adapter and reliability checks, Phase 3 scheduling and replay, the offline client, and the direct and Collector queue pilot. The candidate full Windows integration suite previously passed 347 tests. The approved historical local gate run recorded 144 exact replays. |
| **RG-AC-02B** · Native staging faults | Partial. The 13 designated sample finals matched their expected verdicts, with zero false passes or false failures. A fresh, isolated two-vCPU Linux run matched 18/18 fixture verdicts through the Collector and 18/18 through direct OTLP, with zero false passes or failures and six expected insufficient results on each path. All 37 approved objective boundaries matched and replayed exactly with zero false passes. A dedicated two-vCPU queue rerun passed all five direct and Collector pilot tests. Both high-rate cases met 120/120 deadlines, the slowdown case had 16 timely and eight late, and the direct pilot matched all eight expected verdicts. Earlier staging timing failures remain recorded. Remaining native cases and representative target qualification are open. |
| **RG-AC-02C** · Independently labeled pilot | Pending. Supply scoped access or sanitized exports for the intended real-workload feeds and their independent ledgers. Each profile needs at least 30 preregistered windows, including at least 10 healthy and five independently confirmed fault or deadline-boundary windows. The maintainer reconciles counts, coverage, agreement, false-pass/failure rates, insufficient evidence, delay and recovery. The workload owner reviews the resulting scorecard. |

Both governed staging services returned HTTP 200 with delivery disabled. The fresh tests used disposable loopback-only Linux containers with 2 vCPUs and 1 GiB of memory. The queue probe used a non-root identity and native Linux storage. [Verification results and source hashes](evidence/rg01-rg02/rg02-checks.json)

## Evidence still needed

| Profile | Examples of remaining native staging cases and evidence |
| --- | --- |
| Queue | Confirmed worker stall, missing correlation and partial required fan-out at a representative topology. Preserve caller acknowledgments, original logical IDs, required-child plans and durable output. |
| Synchronous | Caller disconnect, truncated response and partial dependency spans. Preserve caller-side validation separately from server claims. |
| Batch | Missed run, late retries and an applicable schedule clock transition. Preserve scheduled eligibility, due times and independent artifact validation. |
| Streaming | Delayed event, overloaded partition and reprocessing. Preserve the broker offsets, checkpoint roster and sink rows, including both lag clocks. |
| Serverless | Burst after idle, provider throttling, timeout and unlinked trigger. Supply deployed or representative provider inventory, invocation links and independent outcome access. |
| Offline/edge | Late upload and missing enrollment through the intended staging receiver, plus sampled device errors. Supply the receiver endpoint, scoped identity, retention policy and cohort records when moving beyond the local receiver. |

Freeze the comparator labels and evidence-availability cutoffs before running these cases. Confirm intended pilot environments, read-only source and outcome access, and authorized target fault windows. Review six per-profile pilot scorecards with the workload owner. [Approved fault matrix and acceptance plan](rollout_acceptance_test_plan.md)
