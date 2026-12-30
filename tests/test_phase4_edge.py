import pytest

from phase4_fixtures import change_last, outcomes
from test_phase4_api_queue import END, MS, START, evaluate, event


@pytest.mark.parametrize(('case', 'verdict'), [
    ('buffered', 'pass'), ('skew', 'insufficient_evidence'),
    ('late', 'insufficient_evidence'), ('unenrolled', 'insufficient_evidence'),
])
def test_edge_uses_work_time_and_verified_upload_coverage(tmp_path, case, verdict):
    ids, records = outcomes('upload', clock_skew_ns=0)
    records = [(END + 400 * MS, {**row, 'observed_ns': END + 400 * MS})
               if row['kind'] == 'upload' else (receipt, row) for receipt, row in records]
    records.insert(1, (END, event('sync_inventory', END, ids=ids)))
    if case == 'skew':
        change_last(records, clock_skew_ns=-900 * MS)
    if case == 'late':
        records[-1] = (START + 1500 * MS + 1, records[-1][1])
    if case == 'unenrolled':
        records.pop(1)
    result = evaluate(tmp_path, 'edge', records)
    assert result['verdict'] == verdict
    assert result['measurements']['upload_delay_ns'] == 400 * MS
