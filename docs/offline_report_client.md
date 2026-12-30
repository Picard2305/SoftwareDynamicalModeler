# Offline report client

Install the companion package with Python 3.14 or later. From the Python project checkout, build the wheel with `python -m pip wheel --no-deps --wheel-dir dist .`. In the application’s environment, install it with `python -m pip install dist/software_dynamical_modeler_offline-0.1.0-py3-none-any.whl`. The package has no runtime dependencies outside the Python standard library. Applications that only use the `sdmodeler` modeling package can keep their existing imports and installation.

## Record work locally and sync later

```python
from sdmodeler_offline import HttpSyncTransport, OfflineReportClient

client = OfflineReportClient(
    journal_path="device-journal.sqlite",
    device_id="device-01",
    report_db_path="local-sales.sqlite",
)
operation = client.record_report(operation_id="report-001")
print(operation.operation_id, operation.evidence.outcome, operation.status)

# Call explicitly when the configured receiver is reachable.
transport = HttpSyncTransport(endpoint=sync_url, authorization=authorization_header)
result = client.sync(transport=transport, limit=100)
print(result.attempted, result.synced, result.remaining, result.rejected, result.error)
```

The report database must contain a `sales` table with `region` and `cents` columns. The client opens it read-only. Keep each device’s writable journal separate from the source database. Reuse the journal after a restart, and use a stable, opaque operation ID for retries. Reusing the ID with the same source returns the original record and its current receipt. A report calculation failure is recorded with the `report_unavailable` code. A journal write failure raises `JournalError`.

The client records on-device start and finish, monotonic elapsed time, logical operation ID, device-local sequence, outcome, and the report’s SHA-256 digest when available. Sync sends that operation evidence and keeps receipts locally for replay. Report bodies and credentials stay out of the journal and sync payload. Supply the authorization header from the application’s credential store.

A sync sends the oldest pending operations, up to a limit of 100 per call. Valid acknowledgments are committed together. Missing or rejected operations remain pending, and the result reports bounded rejection codes. Inspect persistent rejections, since they can occupy slots in later batches. Retry `transport_unavailable` with application-controlled backoff. A malformed or mismatched response raises `ProtocolError` and leaves the batch pending. An empty batch makes no request.

## Receiver contract

The supplied transport sends HTTPS POST requests with JSON, a configurable timeout, and a 256 KiB request and response limit. A disposable test receiver can use literal loopback addresses with `allow_loopback_http=True`. A custom transport can implement `SyncTransport.send` and return the same validated receipt and rejection types.

- The request contains `version: 1` and an `operations` array of `OperationEvidence` fields.
- HTTP 200 returns a JSON object with `version: 1`, `receipts`, and `rejected`. Each receipt includes `device_id`, `operation_id`, `sequence`, `digest`, `receipt_id`, and `receipt_ns`. Each rejection includes `operation_id` and a bounded lowercase `code`.
- The receiver durably stores a unique receipt before responding. Its idempotency key is the pair of device and operation IDs. The same evidence must return the original receipt. Changed evidence under an existing key must be rejected.
- The optional `clock` object contains `observed_ns`, `verified_from_ns`, `verified_until_ns`, and `skew_ns`. The verified interval uses the device clock, and positive skew means the device clock is ahead of the receiver’s clock. Supply it only when the receiver can substantiate the interval. An upload can be acknowledged even when its clock evidence cannot establish an on-time result.

The project acceptance tests use a disposable loopback receiver and an independent SQLite receipt ledger. A deployed receiver needs its own approved endpoint, identity and retention policy. The client runs no background task and does not change evaluator delivery policy.
