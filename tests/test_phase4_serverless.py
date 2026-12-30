import pytest

from phase4_fixtures import change_last, outcomes
from test_phase4_api_queue import END, MS, START, evaluate, event


@pytest.mark.parametrize(('case', 'verdict'), [
    ('healthy', 'pass'), ('throttled', 'fail'), ('unknown', 'insufficient_evidence'),
])
def test_serverless_uses_triggers_and_separate_invocations(tmp_path, case, verdict):
    ids, records = outcomes('trigger_result')
    records.insert(1, (END, event('platform_inventory', END, ids=ids)))
    records.insert(2, (END, event('diagnostic', END, operation_id=ids[-1], category='cold_start', attempt=1)))
    if case == 'throttled':
        late = START + 1001 * MS
        change_last(records, event_ns=late, observed_ns=late)
        records[-1] = (late, records[-1][1])
    if case == 'unknown':
        records.pop(1)
    result = evaluate(tmp_path, 'serverless', records)
    assert result['verdict'] == verdict
    assert result['measurements']['diagnostics']['cold_start'] == 1
