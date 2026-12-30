import pytest
from http.client import IncompleteRead
from urllib.request import urlopen

from phase4_fixtures import change_last, outcomes
from test_phase4_api_queue import END, evaluate, event


@pytest.mark.parametrize(('case', 'verdict'), [
    ('healthy', 'pass'), ('timeout', 'fail'), ('partial', 'fail'), ('missing', 'insufficient_evidence'),
])
def test_boundary_beats_dependency_diagnostics(tmp_path, case, verdict):
    ids, records = outcomes('response')
    if case == 'timeout':
        change_last(records, outcome='timeout')
        records.append((END, event('diagnostic', END, operation_id=ids[-1], category='dependency_success')))
    if case == 'partial':
        change_last(records, outcome='failure')
    if case == 'missing':
        records.pop()
    assert evaluate(tmp_path, 'microservices', records)['verdict'] == verdict


def test_loopback_entry_requires_both_dependency_outputs():
    from pilot.service_probe import report_services

    with report_services(omit_second=False) as endpoint:
        with urlopen(endpoint, timeout=5) as response:
            assert response.read() == b'{"detail":2,"summary":1}'
    with report_services(omit_second=True) as endpoint:
        with urlopen(endpoint, timeout=5) as response:
            with pytest.raises(IncompleteRead):
                response.read()
