from contextlib import closing
import json
from pathlib import Path
import sqlite3

import pytest

from test_phase3_schedule import HORIZON, PILOTS, fixture_manifest, read, write


def test_registration_identity_and_transactional_validation(tmp_path):
    from evaluator.store import RunStore

    manifest, expected = fixture_manifest(tmp_path, PILOTS[:1])
    store = RunStore(tmp_path / 'runs.sqlite')
    assert set(store.register(manifest)) == set(expected)
    assert set(store.register(manifest)) == set(expected)
    bad = {**manifest['windows'][0], 'end_ns': manifest['windows'][0]['start_ns']}
    with pytest.raises(ValueError, match='window'):
        store.register({**manifest, 'windows': [bad]})
    assert len(store.inspect()) == len(expected)


def test_fences_pin_and_publish_and_retains_input_across_takeover(tmp_path):
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    manifest['windows'] = manifest['windows'][:1]
    db = tmp_path / 'runs.sqlite'
    store = RunStore(db)
    [run_id] = store.register(manifest)
    earlier = store.claim(HORIZON, lease_ns=10)
    assert earlier['slot'] == 'provisional'
    assert not store.publish(earlier, HORIZON, {'verdict': 'fail'})
    assert store.pin(earlier, HORIZON, {'records': ['original']})
    assert not store.pin(earlier, HORIZON, {'records': ['conflicting']})
    successor = RunStore(db).claim(HORIZON + 10, lease_ns=10)
    assert successor['token'] == earlier['token'] + 1
    assert successor['snapshot'] == {'records': ['original']}
    assert not store.pin(earlier, HORIZON + 10, {'records': ['stale']})
    assert not store.publish(earlier, HORIZON + 10, {'verdict': 'fail'})
    assert not store.publish(successor, HORIZON + 20, {'verdict': 'fail'})
    assert store.publish(successor, HORIZON + 19, {'verdict': 'pass'})
    assert not store.publish(successor, HORIZON + 19, {'verdict': 'fail'})
    assert store.inspect(run_id)['results'] == {'provisional': {'verdict': 'pass'}}


def test_capture_frontier_and_readable_empty_are_distinct(tmp_path):
    from evaluator.inputs import read_snapshot

    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    window = manifest['windows'][0]
    query = {**window, 'as_of_ns': window['end_ns']}
    source = read(Path(window['source']))
    descriptor = tmp_path / 'source.json'
    with pytest.raises(ValueError, match='frontier'):
        read_snapshot({**query, 'source': str(write(descriptor, {**source, 'complete_through_ns': 0}))})
    empty = tmp_path / 'empty.jsonl'
    empty.touch()
    write(descriptor, {'capture': str(empty), 'complete_through_ns': HORIZON})
    assert read_snapshot({**query, 'source': str(descriptor)})['records'] == []
    empty.write_text('{broken', encoding='utf-8')
    with pytest.raises(ValueError):
        read_snapshot({**query, 'source': str(descriptor)})


def test_snapshot_tampering_is_detected_on_replay(tmp_path):
    from evaluator.scheduler import Scheduler
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    manifest['windows'] = manifest['windows'][:1]
    db = tmp_path / 'runs.sqlite'
    store = RunStore(db)
    [run_id] = store.register(manifest)
    scheduler = Scheduler(store, clock=lambda: HORIZON)
    scheduler.tick()
    with closing(sqlite3.connect(db)) as connection, connection:
        value, = connection.execute('SELECT snapshot FROM jobs WHERE slot = ?', ('final',)).fetchone()
        changed = json.loads(value)
        changed['records'].pop()
        connection.execute('UPDATE jobs SET snapshot = ? WHERE slot = ?', (json.dumps(changed), 'final'))
    with pytest.raises(ValueError, match='digest'):
        scheduler.replay(run_id, 'final')


def test_replay_reports_an_unavailable_evaluator_build(tmp_path):
    from evaluator.scheduler import Scheduler
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    manifest['windows'] = manifest['windows'][:1]
    db = tmp_path / 'runs.sqlite'
    store = RunStore(db)
    [run_id] = store.register(manifest)
    scheduler = Scheduler(store, clock=lambda: HORIZON)
    scheduler.tick()
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.execute("UPDATE jobs SET evaluator_build='unavailable' WHERE slot='final'")
    with pytest.raises(ValueError, match='Unavailable evaluator build'):
        scheduler.replay(run_id, 'final')


@pytest.mark.parametrize('pilot_name', PILOTS)
def test_cutoff_receipt_equality_and_missing_seal(tmp_path, pilot_name):
    from evaluator.inputs import evaluate_snapshot, read_snapshot
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path, [pilot_name])
    manifest['windows'] = manifest['windows'][:1]
    store = RunStore(tmp_path / 'runs.sqlite')
    [run_id] = store.register(manifest)
    store.claim(HORIZON, lease_ns=10)
    job = store.revision(run_id, 'final')
    snapshot = read_snapshot(job)
    final = evaluate_snapshot(job, snapshot)
    assert final['verdict'] == 'pass'
    queue = pilot_name == PILOTS[1]
    outcome = 'queue_coverage' if queue else 'client_result'
    records = [dict(row) for row in snapshot['records']]
    record = next(row for row in records if row['kind'] == outcome)
    record['received_ns'] = final['cutoff_ns']
    assert evaluate_snapshot(job, {**snapshot, 'records': records})['verdict'] == 'pass'
    record['received_ns'] += 1
    assert evaluate_snapshot(job, {**snapshot, 'records': records})['verdict'] == 'insufficient_evidence'
    missing = evaluate_snapshot(job, {**snapshot, 'records': []})
    assert missing['finality'] == 'final'
    assert missing['cutoff_basis'] == 'scheduled_fallback'
    assert missing['eligible'] is None
