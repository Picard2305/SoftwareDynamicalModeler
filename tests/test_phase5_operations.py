from test_phase3_schedule import HORIZON, PILOTS, command, fixture_manifest, write


def test_status_reports_overdue_results_and_source_errors(tmp_path):
    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    manifest['windows'] = manifest['windows'][:1]
    manifest['windows'][0]['source'] = 'missing-source.json'
    db = tmp_path / 'runs.sqlite'
    command(db, 'register', write(tmp_path / 'schedule.json', manifest))
    before = command(db, 'status', '--now-ns', HORIZON, '--stale-after-ms', 0)
    assert before['stale_finals'] == 1 and before['oldest_final_lag_ns'] > 0
    assert before['telemetry']['reported_dropped'] is None
    command(db, 'tick', '--now-ns', HORIZON)
    after = command(db, 'status', '--now-ns', HORIZON)
    assert after['failures']['query'] == 2
    assert after['failures']['rule'] == 0
    assert after['stale_finals'] == 1


def test_ingress_counts_survive_restart_and_distinguish_drop_age(tmp_path):
    from evaluator.operations import Operations
    from evaluator.store import RunStore

    db = tmp_path / 'ops.sqlite'
    operations = Operations(RunStore(db))
    operations.ingress(accepted=3, rejected=2, now=100)
    assert operations.status(110, stale_ns=20)['telemetry']['reported_dropped'] is None
    operations.report_drops(4, now=105)
    restarted = Operations(RunStore(db))
    telemetry = restarted.status(110, stale_ns=20)['telemetry']
    assert (telemetry['accepted'], telemetry['rejected'], telemetry['reported_dropped']) == (3, 2, 4)
    assert telemetry['drop_state'] == 'fresh'
    assert restarted.status(130, stale_ns=20)['telemetry']['drop_state'] == 'stale'
