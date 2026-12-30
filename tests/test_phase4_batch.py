import pytest

from phase4_fixtures import change_last, outcomes
from test_phase4_api_queue import END, MS, START, evaluate


@pytest.mark.parametrize(('case', 'verdict'), [
    ('healthy', 'pass'), ('skipped', 'fail'), ('invalid', 'fail'), ('missing', 'insufficient_evidence'),
])
def test_scheduled_partition_requires_verified_manifest(tmp_path, case, verdict):
    _, records = outcomes('manifest', valid=True)
    due = START + 1000 * MS
    records = [(receipt, {**row, 'due_ns': due} if row['kind'] == 'admission' else row)
               for receipt, row in records]
    if case == 'skipped':
        change_last(records, outcome='pending', event_ns=due, observed_ns=due)
        records[-1] = (due, records[-1][1])
    if case == 'invalid':
        change_last(records, valid=False)
    if case == 'missing':
        records.pop()
    assert evaluate(tmp_path, 'batch', records)['verdict'] == verdict
