import pytest

from test_phase3_schedule import HORIZON, PILOTS, fixture_manifest


def test_rule_activation_rejects_split_pinned_and_conflicting_boundaries(tmp_path):
    from evaluator.rules import Rollouts
    from evaluator.scheduler import Scheduler
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    store = RunStore(tmp_path / 'runs.sqlite')
    store.register(manifest)
    rollouts = Rollouts(store)
    definition = manifest['rules'][0]['definition']
    first, second = manifest['windows'][:2]
    rollouts.stage('http', 'v2', {**definition, 'p95_ms': 1})
    with pytest.raises(ValueError, match='different definition'):
        rollouts.stage('http', 'v2', {**definition, 'p95_ms': 2})
    with pytest.raises(ValueError, match='boundary'):
        rollouts.activate('http', 'v2', first['scope'], first['start_ns'] + 1, 1, 'test')
    rollouts.activate('http', 'v2', first['scope'], second['start_ns'], 1, 'test')
    with pytest.raises(ValueError, match='already'):
        rollouts.activate('http', 'v1', first['scope'], second['start_ns'], 1, 'test')
    Scheduler(store, clock=lambda: HORIZON).tick()
    with pytest.raises(ValueError, match='pinned'):
        rollouts.activate('http', 'v2', first['scope'], first['start_ns'], 1, 'test')


def test_keyset_history_and_evidence_have_explicit_bounds(tmp_path):
    from evaluator.operator_queries import OperatorQueries
    from evaluator.scheduler import Scheduler
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    store = RunStore(tmp_path / 'runs.sqlite')
    store.register(manifest)
    Scheduler(store, clock=lambda: HORIZON).tick()
    queries = OperatorQueries(store)
    first = queries.list_runs({'limit': '2'})
    second = queries.list_runs({'limit': '2', 'after': first['next']})
    assert len(first['items']) == len(second['items']) == 2
    assert {r['run_id'] for r in first['items']}.isdisjoint(r['run_id'] for r in second['items'])
    run_id = first['items'][0]['run_id']
    with pytest.raises(LookupError):
        queries.evidence(run_id, 'final', -1)
    with pytest.raises(LookupError):
        queries.evidence(run_id, 'final', 100_000)


def test_comparison_surfaces_missing_and_incompatible_exposure(tmp_path):
    from evaluator.operator_queries import OperatorQueries
    from evaluator.scheduler import Scheduler
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path)
    first, last = manifest['windows'][0], manifest['windows'][-1]
    manifest['windows'] = [{**first, 'deployment': 'old'}, {**last, 'deployment': 'new'}]
    store = RunStore(tmp_path / 'runs.sqlite')
    store.register(manifest)
    queries = OperatorQueries(store)
    filters = {'baseline': 'old', 'candidate': 'new', 'start_ns': '1', 'end_ns': str(HORIZON)}
    missing = queries.comparison(filters)
    assert missing['baseline']['missing_windows'] == 1
    assert missing['baseline']['eligible'] is None
    assert 'missing final results' in missing['issues']
    Scheduler(store, clock=lambda: HORIZON).tick()
    completed = queries.comparison(filters)
    assert 'incompatible workload units' in completed['issues']


def test_new_window_cannot_straddle_an_existing_rollout(tmp_path):
    from evaluator.rules import Rollouts
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    first, second = manifest['windows'][:2]
    store = RunStore(tmp_path / 'runs.sqlite')
    store.register(manifest)
    rollouts = Rollouts(store)
    rollouts.stage('http', 'v2', {**manifest['rules'][0]['definition'], 'p95_ms': 1})
    rollouts.activate('http', 'v2', first['scope'], second['start_ns'], 1, 'test')
    width = first['end_ns'] - first['start_ns']
    illegal = {**first, 'source': str(tmp_path / 'different.json'), 'start_ns': second['start_ns'] - 1,
               'end_ns': second['start_ns'] + width - 1}
    with pytest.raises(ValueError, match='activation'):
        store.register({'rules': [], 'windows': [illegal]})


def test_deployment_periods_can_differ(tmp_path):
    from evaluator.operator_queries import OperatorQueries
    from evaluator.scheduler import Scheduler
    from evaluator.store import RunStore

    manifest, _ = fixture_manifest(tmp_path, PILOTS[:1])
    first, second, third = manifest['windows'][:3]
    manifest['windows'] = [{**first, 'deployment': 'old'}, {**second, 'deployment': 'old'},
                           {**third, 'deployment': 'new'}]
    store = RunStore(tmp_path / 'runs.sqlite')
    store.register(manifest)
    Scheduler(store, clock=lambda: HORIZON).tick()
    results = OperatorQueries(store).comparison({'baseline': 'old', 'candidate': 'new',
                                                 'baseline_start_ns': str(first['start_ns']),
                                                 'baseline_end_ns': str(first['end_ns']),
                                                 'candidate_start_ns': str(third['start_ns']),
                                                 'candidate_end_ns': str(third['end_ns'])})
    assert results['baseline']['eligible'] == results['candidate']['eligible'] == 24
