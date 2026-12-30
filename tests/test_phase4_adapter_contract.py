import pytest
from datetime import datetime

from test_phase4_api_queue import END, MS, START, event


def test_receipt_filter_deduplicates_at_cutoff_and_reports_conflicts():
    from evaluator.profiles import reconcile

    row = event('admission', START, operation_id='job')
    early = {**row, 'received_ns': END - MS}
    later = {**row, 'received_ns': END}
    conflicting = {**later, 'event_ns': START + 1}
    excluded = {**conflicting, 'received_ns': END + 1}
    key = ('operation_id',)
    assert reconcile([excluded, later, early], 'admission', key, END) == ({('job',): early}, False)
    assert reconcile([conflicting, early], 'admission', key, END) == ({}, True)


@pytest.mark.parametrize(('good', 'total', 'verified', 'expected'), [
    (19, 20, True, 'pass'), (18, 20, True, 'fail'), (19, 20, False, 'insufficient_evidence'),
    (1, 1, True, 'insufficient_evidence'), (0, 0, True, 'no_eligible_work'),
])
def test_objective_uses_exact_ratio_and_distinct_empty_and_sparse(good, total, verified, expected):
    from evaluator.profiles import objective

    rule = {'min_samples': 4, 'success_percent': 95}
    assert objective(rule, good, total, [] if verified else ['coverage gap'])['verdict'] == expected


def test_batch_expands_wall_times_without_inventing_skipped_instances():
    from evaluator.profiles import utc_instances

    assert utc_instances(datetime(2024, 3, 10, 2, 30), 'America/New_York') == []
    first, second = utc_instances(datetime(2024, 11, 3, 1, 30), 'America/New_York')
    assert second - first == 3600 * 1_000_000_000


def test_sink_counters_cannot_overstate_verified_delivery():
    from evaluator.profiles import partition_result

    rule = {'deadline_ms': 1000}
    row = {'expected_count': 10, 'delivered_count': 11, 'watermark_ns': END,
           'latest_input_ns': START, 'latest_output_ns': END}
    assert partition_result(rule, row, END) is None
