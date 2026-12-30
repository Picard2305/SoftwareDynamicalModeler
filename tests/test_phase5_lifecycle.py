import sqlite3
from contextlib import closing

from test_phase3_notifications import BASE, SECOND, alert_windows, await_dispatch, blocked_dispatch, route
from test_phase3_schedule import HORIZON, PILOTS, command, fixture_manifest, write


def populated(tmp_path):
    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    manifest['windows'] = manifest['windows'][:2]
    path = tmp_path / 'runs.sqlite'
    first, second = command(path, 'register', write(tmp_path / 'schedule.json', manifest))
    command(path, 'tick', '--now-ns', HORIZON)
    return path, first, second, manifest['windows'][0]['end_ns']


def test_restore_reconciles_retention_and_preserves_surviving_replay(tmp_path):
    path, first, second, cutoff = populated(tmp_path)
    backup = tmp_path / 'backup.sqlite'
    command(path, 'backup', backup, '--operator', 'test-ops')
    preview = command(path, 'purge', '--before-ns', cutoff + 1, '--operator', 'test-ops', '--dry-run')
    assert preview['runs'] == [first]
    assert command(path, 'replay', first, 'final')['finality'] == 'final'
    assert command(path, 'purge', '--before-ns', cutoff + 1, '--operator', 'test-ops')['runs'] == [first]
    expired = command(path, 'replay', first, 'final', check=False)
    assert expired.returncode == 1 and 'retention' in expired.stderr
    restored = tmp_path / 'restored.sqlite'
    command(path, 'restore', backup, restored, '--operator', 'test-ops')
    assert command(restored, 'replay', first, 'final', check=False).returncode == 1
    assert command(restored, 'replay', second, 'final') == command(path, 'replay', second, 'final')
    assert command(restored, 'tick', '--now-ns', HORIZON)['published'] == 0
    with closing(sqlite3.connect(restored)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        assert db.execute('SELECT COUNT(*) FROM jobs WHERE run_id=?', (first,)).fetchone() == (0,)


def test_restore_reconciles_an_acknowledged_test_receipt_with_the_evaluator_outbox(tmp_path):
    path, inbox = tmp_path / 'runs.sqlite', tmp_path / 'inbox.sqlite'
    backup, restored = tmp_path / 'backup.sqlite', tmp_path / 'restored.sqlite'
    restored_inbox = tmp_path / 'restored-inbox.sqlite'
    manifest = alert_windows(tmp_path, ['api_error_burst'])
    [run_id] = command(path, 'register', write(tmp_path / 'schedule.json', manifest))
    route(path, 'workload')
    before = BASE + 100 * SECOND
    command(path, 'tick', '--now-ns', before)
    ready, release = tmp_path / 'receipt-written', tmp_path / 'release-dispatch'
    worker = blocked_dispatch(path, inbox, before, ready, release)
    try:
        await_dispatch(worker, ready)
        command(path, 'backup', backup, '--operator', 'test-ops')
        original_receipts = command(path, 'receipts', '--inbox', inbox)
        assert len(original_receipts) == 1
        with closing(sqlite3.connect(inbox)) as source, closing(sqlite3.connect(restored_inbox)) as target:
            source.backup(target)
    finally:
        if worker.poll() is None:
            worker.kill()
        worker.wait(timeout=10)

    command(path, 'restore', backup, restored, '--operator', 'test-ops')
    now = before + 60 * SECOND
    assert command(restored, 'dispatch', '--inbox', restored_inbox, '--now-ns', now)['delivered'] == 1
    assert command(restored, 'receipts', '--inbox', restored_inbox) == original_receipts
    [transition] = command(restored, 'alerts')['transitions']
    assert transition['transition_id'] == original_receipts[0]['transition_id']
    assert transition['delivery_state'] == 'delivered'
    assert command(restored, 'replay', run_id, 'final') == command(path, 'replay', run_id, 'final')
    with closing(sqlite3.connect(restored_inbox)) as destination:
        assert destination.execute('PRAGMA integrity_check').fetchone() == ('ok',)


def test_reactivation_restores_previous_configuration_and_paging_cannot_be_set(tmp_path):
    db = tmp_path / 'config.sqlite'
    def activate(version, retention, *, live=False, check=True):
        policy = write(tmp_path / 'config.json', {'retention_days': retention,
                       'delivery': 'live' if live else 'disabled'})
        return command(db, 'config', 'activate', version, '--operator', 'test-ops', '--file', policy, check=check)
    activate('previous', 30)
    activate('candidate', 14)
    assert activate('unsafe', 14, live=True, check=False).returncode == 1
    command(db, 'config', 'rollback', 'previous', '--operator', 'test-ops')
    current = command(db, 'config', 'show')
    assert current['version'] == 'previous' and current['policy']['retention_days'] == 30
    history = command(db, 'audit-history')
    assert [row['action'] for row in history] == ['config_activate', 'config_activate', 'config_rollback']


def test_retention_hold_protects_unfinished_work(tmp_path):
    from evaluator.lifecycle import Lifecycle
    from evaluator.store import RunStore

    path, _, _, _ = populated(tmp_path)
    store = RunStore(path)
    with store.transaction() as db:
        held = db.execute('SELECT run_id FROM runs ORDER BY end_ns LIMIT 1').fetchone()[0]
        db.execute("UPDATE jobs SET state='leased' WHERE run_id=? AND slot='final'", (held,))
    assert held not in Lifecycle(store).purge(HORIZON, 'test-ops', dry_run=True)['runs']


def test_managed_capture_is_removed_only_after_its_last_window_expires(tmp_path):
    from evaluator.lifecycle import Lifecycle
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    manifest['windows'] = manifest['windows'][:2]
    descriptor = tmp_path / 'http.json'
    import json
    from pathlib import Path
    from shutil import copyfile

    capture = tmp_path / 'managed.jsonl'
    copyfile(Path(json.loads(descriptor.read_text(encoding='utf-8'))['capture']), capture)
    write(descriptor, {'capture': capture.name, 'complete_through_ns': HORIZON})
    path = tmp_path / 'runs.sqlite'
    command(path, 'register', write(tmp_path / 'schedule.json', manifest))
    command(path, 'tick', '--now-ns', HORIZON)
    lifecycle = Lifecycle(RunStore(path))
    lifecycle.purge(manifest['windows'][0]['end_ns'] + 1, 'test-ops', managed_root=tmp_path)
    assert capture.exists() and descriptor.exists()
    lifecycle.purge(HORIZON, 'test-ops', managed_root=tmp_path)
    assert not capture.exists() and not descriptor.exists()
