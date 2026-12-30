from pathlib import Path

import pytest

from test_phase3_notifications import BASE, SCOPE, SECOND, alert_windows
from test_phase3_schedule import HORIZON


def test_inbox_is_durable_and_rejects_conflicting_idempotency_payload(tmp_path):
    from evaluator.notifications import TestInbox

    path = tmp_path / 'inbox.sqlite'
    payload = {'transition_id': 'transition-1', 'group': 'report', 'state': 'open'}
    accepted = TestInbox(path).accept(payload, BASE)
    assert TestInbox(path).accept(payload, BASE + SECOND) == accepted
    with pytest.raises(ValueError, match='conflicting'):
        TestInbox(path).accept({**payload, 'state': 'resolved'}, BASE)
    assert TestInbox(path).receipts() == [accepted]


def test_suppression_reconciles_open_state_once_and_guards_alert_backfill(tmp_path):
    from evaluator.notifications import Notifications, TestInbox
    from evaluator.scheduler import Scheduler
    from evaluator.store import RunStore

    manifest = alert_windows(tmp_path, ['api_error_burst', 'telemetry_interruption'])
    earlier, later = manifest['windows']
    store = RunStore(tmp_path / 'runs.sqlite')
    store.register({**manifest, 'windows': [later]})
    clock = BASE + 30 * SECOND
    notifications = Notifications(store, clock=lambda: clock)
    notifications.route('http', SCOPE, 'quality', 'q-ops', 'report', 'test', BASE, BASE + 60 * SECOND)
    scheduler = Scheduler(store, clock=lambda: HORIZON)
    scheduler.tick()
    destination = TestInbox(tmp_path / 'inbox.sqlite')
    notifications.dispatch(destination)
    assert destination.receipts() == []
    with pytest.raises(ValueError, match='alert cursor'):
        store.register({**manifest, 'windows': [earlier]})
    store.register({**manifest, 'windows': [{**earlier, 'alerting': False}]})
    clock = BASE + 60 * SECOND
    notifications.dispatch(destination)
    notifications.dispatch(destination)
    [receipt] = destination.receipts()
    assert receipt['state'] == 'open'
    assert receipt['transition_id'] == notifications.history()['transitions'][0]['transition_id']


def test_earlier_unfinished_final_blocks_later_alert_consumption(tmp_path):
    from evaluator.notifications import Notifications, TestInbox
    from evaluator.scheduler import Scheduler
    from evaluator.store import RunStore

    manifest = alert_windows(tmp_path, ['baseline', 'api_error_burst'])
    first, _ = manifest['windows']
    original = Path(first['source'])
    contents = original.read_text(encoding='utf-8')
    original.unlink()
    store = RunStore(tmp_path / 'runs.sqlite')
    first_id, second_id = store.register(manifest)
    clock = BASE + 100 * SECOND
    scheduler = Scheduler(store, clock=lambda: clock)
    notifications = Notifications(store, clock=lambda: clock)
    notifications.route('http', SCOPE, 'workload', 'ops', 'report', 'test')
    inbox = TestInbox(tmp_path / 'inbox.sqlite')
    scheduler.tick()
    assert store.inspect(second_id)['results']['final']['verdict'] == 'fail'
    notifications.dispatch(inbox)
    assert inbox.receipts() == []
    assert notifications.history()['blocked'][0]['run_id'] == first_id
    original.write_text(contents, encoding='utf-8')
    clock += 10 * SECOND
    scheduler.tick()
    notifications.dispatch(inbox)
    assert len(inbox.receipts()) == 1


def test_delivery_exhaustion_and_explicit_retry_preserve_transition_identity(tmp_path):
    from evaluator.notifications import Notifications, TestInbox
    from evaluator.scheduler import Scheduler
    from evaluator.store import RunStore

    class UnavailableInbox:
        def accept(self, payload, now):
            raise OSError('Test inbox is temporarily unavailable')

    store = RunStore(tmp_path / 'runs.sqlite')
    store.register(alert_windows(tmp_path, ['api_error_burst']))
    Scheduler(store, clock=lambda: HORIZON).tick()
    current = BASE + 10 * SECOND
    notifications = Notifications(store, clock=lambda: current)
    notifications.route('http', SCOPE, 'workload', 'ops', 'report', 'test')
    for advance in (0, 1, 2, 10):
        current += advance * SECOND
        notifications.dispatch(UnavailableInbox())
    [exhausted] = notifications.history()['transitions']
    assert exhausted['delivery_state'] == 'exhausted'
    assert [attempt['outcome'] for attempt in exhausted['attempts']] == ['failed'] * 3
    notifications.retry(exhausted['transition_id'])
    inbox = TestInbox(tmp_path / 'inbox.sqlite')
    notifications.dispatch(inbox)
    [receipt] = inbox.receipts()
    assert receipt['transition_id'] == exhausted['transition_id']
    [finished] = notifications.history()['transitions']
    assert finished['delivery_state'] == 'delivered'
    assert finished['retries'] == [current]
