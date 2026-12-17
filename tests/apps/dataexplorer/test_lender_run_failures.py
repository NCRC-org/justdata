"""A failed data query stops the Lender Report run instead of producing a partial report.

Before, a failed peer query was swallowed: the report came back with no peers while
metadata still counted the selected peers. Now a failed subject, peer, all metros or
volume query ends the run with a safe message and a reference id, and the progress
tracker ends in a failed state. The real error goes to the server log only.
"""
import random

import pytest

from justdata.apps.dataexplorer import lender_report_builder  # noqa: F401  (imported by core)
from justdata.apps.dataexplorer.lender_analysis import core, pushdown

SECRET = 'boom-secret-table-name-xyz'
GEOIDS = ['01001', '01003']
WIZARD = {
    'lender': {'name': 'Subject Bank', 'lei': 'SUBJECT'},
    'geography_scope': 'custom',
    'lenderAnalysis': {'customCounties': GEOIDS},
    'comparison_group': 'peers',
    'years': [2023, 2024, 2025],
    'filters': {},
}


class Tracker:
    def __init__(self):
        self.updates, self.done = [], None

    def update_progress(self, step, pct=None, msg=None):
        self.updates.append((step, pct, msg))

    def complete(self, success=True, error=None):
        self.done = (success, error)


def _subject_rows():
    rng = random.Random(1)
    rows = []
    for year in (2023, 2024, 2025):
        for geo in GEOIDS:
            n = rng.randint(5, 30)
            rows.append({'year': year, 'loan_purpose': '1', 'geoid5': geo, 'tract_minority_population_percent': 35.0,
                         'total_originations': n, 'total_loan_amount': n * 200000, 'mmct_originations': 1,
                         'hispanic_originations': 1, 'loans_with_demographic_data': n,
                         'avg_loan_amount': 200000.0, 'avg_property_value': 300000.0, 'avg_interest_rate': 6.5,
                         'avg_total_loan_costs': 5000.0, 'avg_origination_charges': 1000.0})
    return rows


def _peer_rows():
    rows = [dict(r) for r in _subject_rows()]
    for r in rows:
        r.pop('geoid5')
    return rows


VOLUMES = [{'lei': 'SUBJECT', 'purpose_name': 'purchase', 'total_volume': 1000.0, 'loans': 10, 'type_name': 'Bank'},
           {'lei': 'PEER1', 'purpose_name': 'purchase', 'total_volume': 1100.0, 'loans': 10, 'type_name': 'Bank'},
           {'lei': 'PEER2', 'purpose_name': 'purchase', 'total_volume': 900.0, 'loans': 10, 'type_name': 'Bank'}]


@pytest.fixture
def run(monkeypatch):
    """run_lender_analysis with BigQuery replaced. fail=<label> makes that query raise."""
    import justdata.apps.dataexplorer.data_utils as du
    import justdata.apps.dataexplorer.lender_background as lb

    def go(fail=None, peers_rows=None):
        class Client:
            def query(self, *a, **k):
                raise RuntimeError('not available in this test')
        monkeypatch.setattr(core, 'get_bigquery_client', lambda *a, **k: Client())
        monkeypatch.setattr(core, 'execute_query',
                            lambda client, sql, *a, **k: [{'geoid5': g, 'county_state': f'County {g}'} for g in GEOIDS])
        monkeypatch.setattr(du, 'get_lender_details_by_lei', lambda *a, **k: None)
        monkeypatch.setattr(du, 'get_gleif_data_by_lei', lambda *a, **k: None)
        monkeypatch.setattr(lb, 'build_lender_background', lambda *a, **k: {})
        monkeypatch.setattr(core, '_generate_peer_data_sheet_for_excel', lambda *a, **k: [])
        monkeypatch.setattr(core, '_format_all_metros_for_excel', lambda *a, **k: [])


        def fake_run_query(client, sql, params, label='query', timeout=0):
            if label == fail:
                raise pushdown.QueryFailed(label, RuntimeError(SECRET))
            rows = {'peer selection volumes': [dict(r, year=y) for r in VOLUMES for y in (2021, 2022, 2023, 2024, 2025)],
                    'all metros': [{'geoid5': g, 'year': y, 'loan_purpose': '1', 'total_originations': 10}
                                   for g in GEOIDS for y in (2023, 2024, 2025)],
                    'subject lender': _subject_rows(),
                    'peers': _peer_rows() if peers_rows is None else peers_rows}[label]
            return rows, {'label': label}
        monkeypatch.setattr(core.pushdown, 'run_query', fake_run_query)
        tracker = Tracker()
        return core.run_lender_analysis(dict(WIZARD), None, tracker), tracker
    return go


def test_the_happy_path_with_the_fakes_succeeds_and_counts_the_peers_used(run):
    result, tracker = run()
    assert result['success'] is True and tracker.done == (True, None)
    assert result['metadata']['peer_count'] == 2
    assert result['report_data']['section2']['by_purpose']['purchase']['loans_by_race_ethnicity']


def test_an_empty_peer_result_reports_zero_peers_used(run):
    result, _ = run(peers_rows=[])
    assert result['success'] is True and result['metadata']['peer_count'] == 0


@pytest.mark.parametrize('label, what', [
    ('peers', 'peer lender'),
    ('subject lender', 'subject lender'),
    ('all metros', 'all metros'),
    ('peer selection volumes', 'lender volume'),
])
def test_a_failed_query_fails_the_run_with_a_safe_message(run, label, what):
    result, tracker = run(fail=label)
    assert result['success'] is False and 'report_data' not in result
    assert what in result['error'] and 'Reference:' in result['error']
    assert SECRET not in result['error'] and 'RuntimeError' not in result['error']
    # The progress tracker ends in the failed state with the same safe text.
    assert tracker.done == (False, result['error'])
