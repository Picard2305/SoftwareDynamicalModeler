from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys
import time


def create_store(tmp_path):
    from pilot.api import seed_database
    from pilot.queue_worker import QueueStore

    database = tmp_path / "queue.sqlite"
    seed_database(database)
    return QueueStore(database)


def test_duplicate_submission_and_concurrent_claim(tmp_path):
    store = create_store(tmp_path)
    start = time.time_ns()
    assert store.accept("report-0000", start) == (start, True)
    assert store.accept("report-0000", start + 1) == (start, False)
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(lambda _: store.claim(1_000_000_000), range(4)))
    assert sum(claim is not None for claim in claims) == 1


def test_crash_after_commit_before_ack(tmp_path):
    store = create_store(tmp_path)
    store.accept("report-0000", time.time_ns())
    crashed = subprocess.run(
        [sys.executable, "-B", "-m", "pilot.queue_worker", str(store.path), "--crash-after-commit"],
        capture_output=True,
        text=True,
    )
    assert crashed.returncode == 77, crashed.stderr
    before = store.snapshot()
    assert len(before["reports"]) == 1
    assert before["operations"][0]["state"] == "leased"
    assert before["transitions"][0]["outcome"] == "success"
    time.sleep(0.2)
    assert store.process_one(1_000_000_000)["diagnostic"] == "recovered_committed_report"
    after = store.snapshot()
    assert after["operations"][0]["state"] == "done"
    assert after["reports"] == before["reports"]
    assert after["transitions"] == before["transitions"]


def test_stale_lease_cannot_commit(tmp_path):
    store = create_store(tmp_path)
    store.accept("report-0000", time.time_ns())
    first = store.claim(1)
    replacement = store.claim(1_000_000_000)
    assert first.token != replacement.token
    assert not store.complete(first, "{}")
    assert not store.acknowledge(first)
    assert store.complete(replacement, "{}")
    assert store.acknowledge(replacement)


def test_dead_letter_redrive_preserves_deadline(tmp_path):
    store = create_store(tmp_path)
    accepted = time.time_ns()
    store.accept("report-0000", accepted)
    first = store.claim(1_000_000_000)
    assert store.fail(first, max_attempts=1) == "dead_letter"
    assert store.redrive("report-0000")
    assert store.process_one(1_000_000_000)["diagnostic"] == "report_committed"
    snapshot = store.snapshot()
    assert snapshot["operations"][0]["accepted_ns"] == accepted
    assert [row["outcome"] for row in snapshot["transitions"]] == ["dead_letter", "success"]
