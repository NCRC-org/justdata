"""Lender Report fixes from the December 2026 calculation review (batch 2)."""
import pandas as pd

from justdata.apps.dataexplorer import lender_report_builder as lrb
from justdata.apps.dataexplorer.lender_analysis import formatters
from justdata.apps.dataexplorer.lender_analysis.core import peer_selection_text


# --- Peers sheet filters on county codes (Codex #5) ---

def test_peer_sheet_filters_on_county_codes(monkeypatch):
    captured = {}

    def fake_query(client, sql):
        captured['sql'] = sql
        return [{'cbsa_code': '33340', 'cbsa_name': 'Milwaukee', 'year': 2024,
                 'lender_name': 'Peer Bank', 'lei': 'PEER1', 'applications': 12}]

    monkeypatch.setattr(formatters, 'execute_query', fake_query)
    rows = formatters._generate_peer_data_sheet_for_excel(
        'SUBJ', ['PEER1'], [2024], ['55079', '1001'], {'action_taken': ['1']}, 'proj', None)
    assert "'55079'" in captured['sql'] and "'01001'" in captured['sql']
    assert 'County, WI' not in captured['sql']
    assert rows == [{'CBSA Code': '33340', 'CBSA Name': 'Milwaukee', 'Year': 2024,
                     'Peer Name': 'Peer Bank', 'LEI': 'PEER1', 'Originations': 12}]


def test_peer_sheet_labels_applications_mode(monkeypatch):
    monkeypatch.setattr(formatters, 'execute_query', lambda c, s: [
        {'cbsa_code': '1', 'cbsa_name': 'X', 'year': 2024, 'lender_name': 'P', 'lei': 'P', 'applications': 3}])
    rows = formatters._generate_peer_data_sheet_for_excel(
        'S', ['P'], [2024], ['55079'], {'action_taken': ['1', '2', '3', '4', '5']}, 'proj', None)
    assert rows[0]['Applications'] == 3


def test_peer_sheet_with_no_counties_runs_no_query(monkeypatch):
    def boom(client, sql):
        raise AssertionError('should not query')
    monkeypatch.setattr(formatters, 'execute_query', boom)
    assert formatters._generate_peer_data_sheet_for_excel('S', ['P'], [2024], [], {}, 'proj', None) == []


# --- No peer data shows N/A, not 0% (Codex #12) ---

def _subject(year=2024, total=100, black=10):
    return pd.DataFrame([{'year': year, 'total_originations': total, 'black_originations': black,
                          'loans_with_demographic_data': total}])


def test_missing_peer_year_shows_na():
    peers = pd.DataFrame(columns=['year', 'total_originations', 'black_originations', 'loans_with_demographic_data'])
    out = lrb.create_lender_comparison_table(
        _subject(), peers, [2024], [('Black (%)', 'black_originations', 'percentage')])
    row = out.iloc[0]
    assert row['2024_Peer'] == 'N/A' and row['2024_Diff'] == 'N/A'
    assert row['2024_Diff_Tested'] is False or row['2024_Diff_Tested'] == False  # noqa: E712
    assert row['2024_Subject'] == '10.0%'


def test_peer_year_present_still_compares():
    peers = pd.DataFrame([{'year': 2024, 'total_originations': 1000, 'black_originations': 200,
                           'loans_with_demographic_data': 1000}])
    out = lrb.create_lender_comparison_table(
        _subject(), peers, [2024], [('Black (%)', 'black_originations', 'percentage')])
    assert out.iloc[0]['2024_Peer'] == '20.0%'
    assert out.iloc[0]['2024_Diff'].startswith('-10.0pp')


def test_neighborhood_demographics_blank_when_no_peers():
    subj = pd.DataFrame([{'year': 2024, 'total_originations': 50, 'mmct_originations': 20,
                          'tract_minority_population_percent': 60.0, 'tract_code': '1'}])
    peers = pd.DataFrame(columns=subj.columns)
    out = lrb.create_lender_neighborhood_demographics_comparison_table(subj, peers, [2024])
    shares = out[out['Metric'] != 'Total Loans']
    assert (shares['2024_Peer'] == 'N/A').all()
    assert (shares['2024_Diff'] == 'N/A').all()


# --- Peer rule actually used is disclosed (Codex #13) ---

def test_peer_selection_text_by_strategy():
    assert peer_selection_text('standard', 0.5, 2.0) == '50% to 200% of subject lender volume'
    assert peer_selection_text('expanded', 0.5, 2.0).startswith('25% to 400% of subject lender volume, the 20 largest')
    assert peer_selection_text('top_lenders', 0.5, 2.0).startswith('The 20 largest lenders in the geography')


# --- All Metros sheet keeps non-metro areas (Codex #20) ---

def test_all_metros_sheet_keeps_non_metro(monkeypatch):
    def fake_query(client, sql):
        assert "!= '99999'" not in sql
        return [{'cbsa_code': '33340', 'cbsa_name': 'Milwaukee-Waukesha, WI', 'geoid5': '55079'},
                {'cbsa_code': '99999-55', 'cbsa_name': 'Wisconsin non-metro', 'geoid5': '55003'}]

    monkeypatch.setattr(formatters, 'execute_query', fake_query)
    df = pd.DataFrame([
        {'geoid5': '55079', 'loan_purpose': '1', 'total_originations': 40},
        {'geoid5': '55003', 'loan_purpose': '31', 'total_originations': 60},
    ])
    rows = formatters._format_all_metros_for_excel(df, [2024], 'proj', None)
    by_name = {r['CBSA Name']: r for r in rows}
    assert by_name['Wisconsin non-metro']['All Loans'] == 60
    assert by_name['Wisconsin non-metro']['Refinance'] == 60
    assert by_name['Milwaukee-Waukesha, WI']['Home Purchase'] == 40
    assert rows[0]['CBSA Name'] == 'Wisconsin non-metro'
