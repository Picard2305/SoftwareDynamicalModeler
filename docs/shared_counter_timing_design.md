# Shared-counter timing design investigation

## Status and objective

The Windows-only design was approved and implemented as an opt-in path. A pinned k6 build, short integration tests and one fresh 90-second smoke verified native origin and lifecycle capture. The smoke had 90 unambiguous scored positions and passed the queue gate. The controlled overhead experiment remains separately authorized work. The existing timing path remains available.

The fresh `original` smoke in `runs/smoke-20261221-v6-boundary-01` recorded 90 scored positions. The final derived report found 76 ambiguous positions. Its median sample interval width was 7.6668 ms and its maximum was 92.16 ms. The existing calibration covered the horizon, and 93 app anchors passed validation. See `runs/derived-20261221-v6-boundary-02/` for evidence.

## Findings

- The recorded k6 version was 2.2.0 on Windows/amd64. The app recorded `QueryPerformanceCounter()` as its clock source. The k6 script converts scenario start from Unix milliseconds and estimates the app offset from HTTP exchanges. Both contribute uncertainty.
- Microsoft documents QPC as generally consistent across processes on the same machine. Comparisons across threads within one tick have ambiguous ordering. Frequency is fixed for the system boot. This supports a local Windows design, subject to validation on the actual host. [Microsoft timing guidance](https://learn.microsoft.com/en-us/windows/win32/sysinfo/acquiring-high-resolution-time-stamps)
- Python documents a QPC-based Windows monotonic clock and a clock shared across processes in supported versions. A raw QPC reading avoids depending on Python's conversion or an assumed epoch. [Python time documentation](https://docs.python.org/3/library/time.html)
- k6 exposes `scenario.startTime` to JavaScript in Unix milliseconds. Its Go scenario state exposes a `time.Time` start value. Go time values may retain a monotonic reading, but serialization removes it. The exact construction and preservation of that value in the pinned k6 version require source verification. [k6 execution API](https://grafana.com/docs/k6/latest/javascript-api/k6-execution/) · [k6 Go library](https://pkg.go.dev/go.k6.io/k6/v2/lib#ScenarioState) · [Go time documentation](https://pkg.go.dev/time)
- k6 supports Go extensions with access to VU context. An extension can investigate the scenario state, but it cannot be assumed to observe the scheduler's activation instant. A pinned custom k6 build may be necessary. [k6 extension documentation](https://grafana.com/docs/k6/latest/extensions/create/javascript-extensions/)
- The current worker captures a lower bound before a potentially blocking queue read. This can widen the service-start interval. The enqueue and service-start definitions need explicit linearization points before instrumentation is changed.

## Proposed design

1. Limit the first implementation to one Windows host, one k6 process and one app process. Record the host/session identity, QPC frequency, counter source, build versions, and raw integer ticks. Reject mismatched or unsupported clock domains. Keep UTC for provenance.
2. Establish `t0` from the same k6 scenario start used by the existing workload. Prefer capturing QPC immediately around the operation that assigns that start in a pinned k6 build. Record the scenario name, run ID, schedule hash, QPC bounds, and original k6 start timestamp. Preserve the configured phase offsets. Do not substitute first iteration or first request.
3. Investigate an extension-only alternative using the native scenario start and a bracketed elapsed-time reading. Use it only if the pinned implementation retains a monotonic reading and its relation to QPC is independently bounded. Any loss of monotonic provenance blocks this path. Avoid conversion through Unix milliseconds.
4. Read QPC at app lifecycle transitions. Preserve lower and upper ticks, causal IDs, sequence numbers and the existing event semantics. Narrow the service-start bracket around the actual dispatch transition, excluding time spent waiting in a blocking read. Inspect queue locking before selecting a capture point. Keep event serialization outside the measured operation.
5. Reconstruct at `t0 + k × frequency` ticks for `k=1…90`, retaining the initial condition at `k=0`. Carry origin and event bounds through comparison. Include the documented cross-thread tick uncertainty. Preserve integer arithmetic through storage and conversion. Store large integers as decimal strings at JavaScript boundaries if needed.
6. Withhold a state whenever the possible order changes its value. Keep event completeness, clock mapping, queue eligibility and prediction eligibility independent. Continue to block primary scoring when any required state is ambiguous.

## Alternatives and limitations

An extension-only approach has a smaller maintenance burden if it can prove the same start semantics. A scheduler hook gives a more direct observation but requires maintaining a version-pinned k6 build. The existing HTTP calibration remains a fallback and retains its uncertainty. Interval-valued queue analysis or a shifted grid would require a separate scientific protocol decision.

QPC resolution alone cannot resolve scheduling delays, clock capture brackets, or genuinely simultaneous transitions. A shared counter cannot guarantee 90 unambiguous states. The actual queue transition semantics, especially dispatch versus processor entry, must be agreed before implementation. Measurement overhead and virtualization effects require evidence.

## Verification plan for approval

- Given a delayed first request, the origin stays tied to the scenario start. Verify the native start capture against an independently bracketed observation and check that a missing or invalid native start blocks mapping.
- Given matching and mismatched process clocks, verify QPC frequency, host identity, integer conversion, cross-process bounds, and failure handling. Include counter tick boundaries and long elapsed times.
- Given enqueue, dispatch and completion events before, across and after a grid point, verify right-continuous queue states and conservative ambiguity. Include idle-worker wakeups, concurrent producers, missing events and sequence gaps.
- Compare the new dispatch capture with the documented lifecycle definition. Verify FIFO order, single-worker occupancy, conservation and unchanged workload schedule. Test that no additional jobs or calibration traffic are introduced by the shared-counter path.
- Measure capture overhead and uncertainty in a separately approved investigation. Prespecify tolerances and any comparison conditions before collecting evidence. Keep the V6 controlled overhead experiment distinct.
- After unit and integration tests pass, request authorization for a fresh 90-second smoke. Audit all 90 positions, raw hashes and separate eligibility decisions. Preserve the blocked result if any required position remains ambiguous.

## Decisions required

The user approved Windows-only support, dispatch as FIFO removal, the pinned k6 build and the verification plan. Cross-platform support and changes to the ambiguity gate require separate review. The approved full-duration smoke passed the queue gate. The controlled overhead investigation remains separately authorized work.

## Implementation and operation

- `tools/build_shared_counter_k6.py` builds an overlay against k6 commit `00a9a1b7f552d6bb4337278b10ae25aac0f4e666` using Go 1.25.12. The overlay brackets the constant-arrival executor's `time.Now()` assignment with QPC reads. It leaves the source checkout unchanged. The build emits a SHA-256 manifest beside the binary.
- The k6 JavaScript API exposed the start only in milliseconds. The source inspection confirmed that the executor stores the `time.Now()` value as its scenario start. The overlay exposes the corresponding native counter bounds as decimal strings.
- The app's opt-in queue brackets removal under the queue mutex. That removal is the approved service-start dispatch point. The existing processor runs afterward. Enqueue and completion also record QPC bounds. The existing monotonic fields remain available for provenance and fallback.
- The verifier checks the build identity, session domain, counter frequency, origin bounds, event bounds and recording horizon. It treats cross-thread readings within one tick as unordered. Missing evidence blocks mapping. Any overlapping state remains ambiguous.
- The shared path disables the HTTP calibration probes. Its schedule and one-second scoring grid remain unchanged. The runner waits briefly after k6 exits to cover the final grid position. The verifier independently checks that coverage.

Build from a clean checkout of the pinned k6 commit with a Windows Go 1.25.12 toolchain. The build output and manifest must be new files.

```powershell
python tools/build_shared_counter_k6.py --source <clean-k6-checkout> --go <go.exe> --output tools/bin/k6-shared-counter.exe
```

For a separately authorized smoke, supply `--shared-counter-k6 tools/bin/k6-shared-counter.exe` to the profile runner. The binary checksum is verified before execution. The default runner continues to use the existing HTTP calibration path.

For the short native integration test, set `SDMODELER_TEST_SHARED_K6` to the absolute path of the built executable. Without that variable the native integration test is skipped.
