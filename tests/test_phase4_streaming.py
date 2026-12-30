import pytest

from phase4_fixtures import change_last, outcomes
from test_phase4_api_queue import END, MS, START, evaluate


@pytest.mark.parametrize(('case', 'verdict'), [
    ('healthy', 'pass'), ('overloaded', 'fail'), ('sink_gap', 'fail'), ('lost', 'insufficient_evidence'),
])
def test_streaming_checks_each_expected_partition(tmp_path, case, verdict):
    _, records = outcomes('watermark', watermark_ns=END - MS, expected_count=10, delivered_count=10,
                          latest_input_ns=START, latest_output_ns=END)
    if case == 'overloaded':
        change_last(records, watermark_ns=START - 1100 * MS)
    if case == 'sink_gap':
        change_last(records, delivered_count=9)
    if case == 'lost':
        records.pop()
    result = evaluate(tmp_path, 'streaming', records)
    assert result['verdict'] == verdict
    assert result['measurements']['processing_lag_ns'] == 100 * MS
