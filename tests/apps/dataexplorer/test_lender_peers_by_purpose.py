"""Lender Report peers are chosen separately for each loan purpose.

The 50% to 200% volume rule runs on one purpose's loan dollars at a time and only for
the default peers group. Fixed groups and custom lists are used as selected for every
purpose. BigQuery is replaced by fakes, as in the other lender tests.
"""
import copy
import threading
import time

import pytest

from justdata.apps.dataexplorer import lender_report_builder  # noqa: F401  (imported by core)
from justdata.apps.dataexplorer.excel_years import EXCEL_KEY
from justdata.apps.dataexplorer.lender_analysis import core, peers_by_purpose as pbp
from justdata.apps.dataexplorer.shared.filters import purpose_name_sql, purpose_views

GEOIDS = ['01001', '01003']
SUBJECT = 'SUBJECT'


def _v(volume, loans=None, type_name='Bank'):
    # The 50% to 200% band is on loan units (counts), so by default loans equal the number given.
    return {'total_volume': volume * 1000, 'loans': volume if loans is None else loans, 'type_name': type_name}


# Different peers in each purpose: A is near the subject in purchase only, B in refinance only.
VOLUMES = {
    'purchase': {SUBJECT: _v(1000), 'A': _v(1100), 'B': _v(50), 'C': _v(9000)},
    'refinance': {SUBJECT: _v(2000), 'A': _v(100), 'B': _v(2100), 'D': _v(1500)},
    'equity': {SUBJECT: _v(500), 'A': _v(100000)},
}
PURPOSES = ['purchase', 'refinance', 'equity']


def _select(volumes=VOLUMES, purposes=PURPOSES, group='peers', custom=None, method='All other lenders'):
    return pbp.select_peers_by_purpose(volumes, SUBJECT, purposes, group, custom, 0.5, 2.0, method)


# ---- selection rules --------------------------------------------------------------------------

def test_purpose_views_has_only_the_chosen_purposes_and_never_all():
    assert purpose_views(None) == ['purchase', 'refinance', 'equity']
    assert purpose_views(['equity', 'purchase']) == ['purchase', 'equity']
    assert purpose_views(['refinance']) == ['refinance']


def test_each_purpose_gets_its_own_peers():
    sel = _select()
    assert sorted(sel['purchase']['leis']) == ['A'] and sel['purchase']['strategy'] == 'standard'
    assert sorted(sel['refinance']['leis']) == ['B', 'D'] and sel['refinance']['strategy'] == 'standard'
    assert all(sel[p]['status'] == 'ok' for p in ('purchase', 'refinance'))
    assert sel['purchase']['count'] == 1 and sel['refinance']['count'] == 2
    assert sel['purchase']['subject_loans'] == 1000


def test_expansion_is_per_purpose_and_disclosed():
    volumes = {'purchase': {SUBJECT: _v(1000), 'E': _v(300), 'F': _v(3500)}}
    sel = _select(volumes, ['purchase'])
    assert sorted(sel['purchase']['leis']) == ['E', 'F'] and sel['purchase']['strategy'] == 'expanded'
    assert '25% to 400%' in sel['purchase']['method']


def test_no_peers_is_a_status_not_a_top_20_fallback():
    sel = _select()
    assert sel['equity']['leis'] == [] and sel['equity']['status'] == 'no_peers'
    assert sel['equity']['strategy'] == 'none' and sel['equity']['count'] == 0
    assert sel['equity']['method'].startswith('No peers')
    assert pbp.peer_groups(sel) == [{'purposes': ['purchase'], 'leis': ['A']},
                                    {'purposes': ['refinance'], 'leis': ['B', 'D']}]


def test_no_subject_loans_in_a_purpose_is_a_status():
    volumes = {'purchase': {SUBJECT: _v(1000), 'A': _v(1100)}, 'refinance': {'A': _v(900)}}
    sel = _select(volumes, ['purchase', 'refinance'])
    assert sel['refinance']['status'] == 'no_subject_loans' and sel['refinance']['subject_loans'] == 0
    assert sel['refinance']['leis'] == [] and sel['purchase']['status'] == 'ok'


def test_one_purpose_chosen_gives_one_entry():
    sel = _select({'refinance': VOLUMES['refinance']}, ['refinance'])
    assert list(sel) == ['refinance'] and sorted(sel['refinance']['leis']) == ['B', 'D']
    assert pbp.summary_text(sel, ['refinance']) == '50% to 200% of subject lender volume'


def test_custom_and_type_groups_use_the_same_peers_for_every_purpose():
    custom = _select(group='custom', custom=['X', 'Y'], method='Peers chosen by the user (2 lenders)')
    assert all(e['leis'] == ['X', 'Y'] and e['strategy'] == 'custom' and e['status'] == 'ok' for e in custom.values())
    banks = _select(group='banks', method='All banks')
    sets = {tuple(e['leis']) for e in banks.values()}
    assert len(sets) == 1 and set(sets.pop()) == {'A', 'B', 'C', 'D'}            # every lender, no volume rule
    assert all(e['strategy'] == 'standard' and e['method'] == 'All banks' for e in banks.values())
    assert len(pbp.peer_groups(banks)) == 1                                     # one peer query


def test_summary_text_names_purposes_only_when_they_differ():
    sel = _select({'purchase': VOLUMES['purchase'], 'refinance': VOLUMES['refinance']}, ['purchase', 'refinance'])
    assert pbp.summary_text(sel, ['purchase', 'refinance']) == '50% to 200% of subject lender volume'
    sel['refinance']['method'] = 'x'
    assert pbp.summary_text(sel, ['purchase', 'refinance']).startswith('Home purchase: ')


def test_volume_sql_names_each_purpose():
    sql = purpose_name_sql('h')
    assert "h.loan_purpose IN ('1') THEN 'purchase'" in sql and "IN ('31', '32') THEN 'refinance'" in sql
    assert "IN ('2', '4') THEN 'equity'" in sql


# ---- full run with fakes ---------------------------------------------------------------------

class Tracker:
    def __init__(self):
        self.done = None

    def update_progress(self, *a, **k):
        pass

    def complete(self, success=True, error=None):
        self.done = (success, error)


CODES = {'purchase': '1', 'refinance': '31', 'equity': '2'}


def _row(year, code, n, geo=None):
    row = {'year': year, 'loan_purpose': code, 'tract_minority_population_percent': 35.0, 'total_originations': n,
           'total_loan_amount': n * 200000, 'mmct_originations': 1, 'hispanic_originations': 1,
           'loans_with_demographic_data': n, 'avg_loan_amount': 200000.0, 'avg_property_value': 300000.0,
           'avg_interest_rate': 6.5, 'avg_total_loan_costs': 5000.0, 'avg_origination_charges': 1000.0}
    if geo:
        row['geoid5'] = geo
    return row


def _volume_rows(volumes):
    return [{'lei': lei, 'purpose_name': p, 'year': y, 'total_volume': v['total_volume'], 'loans': v['loans'],
             'type_name': v['type_name']} for p, by in volumes.items() for lei, v in by.items()
            for y in (2021, 2022, 2023, 2024, 2025)]


@pytest.fixture
def run(monkeypatch):
    import justdata.apps.dataexplorer.data_utils as du
    import justdata.apps.dataexplorer.lender_background as lb
    seen = {'calls': [], 'metros': [], 'peer_sheets': []}

    def go(wizard_extra=None, volumes=None, peer_total=None, fail_label=None, sheet_delay=0.0):
        volumes = VOLUMES if volumes is None else volumes
        peer_total = peer_total or {'purchase': 400, 'refinance': 700, 'equity': 900}

        class Client:
            def query(self, *a, **k):
                raise RuntimeError('not available in this test')
        monkeypatch.setattr(core, 'get_bigquery_client', lambda *a, **k: Client())
        monkeypatch.setattr(core, 'execute_query',
                            lambda client, sql, *a, **k: [{'geoid5': g, 'county_state': f'County {g}'} for g in GEOIDS])
        monkeypatch.setattr(du, 'get_lender_details_by_lei', lambda *a, **k: None)
        monkeypatch.setattr(du, 'get_gleif_data_by_lei', lambda *a, **k: None)
        monkeypatch.setattr(lb, 'build_lender_background', lambda *a, **k: {})
        monkeypatch.setattr(core, 'lenders_for_names', lambda: [])

        def sheet(subject_lei, leis, years, geoids, filters, *a, **k):
            seen.setdefault('sheet_started', []).append(time.monotonic())
            time.sleep(sheet_delay)
            seen['peer_sheets'].append((list(leis), list(filters.get('loan_purpose') or [])))
            return [{'CBSA Code': '1', 'Peer Name': 'x'}]
        monkeypatch.setattr(core, '_generate_peer_data_sheet_for_excel', sheet)

        def metros(df, *a, **k):
            seen['metros'].append(df)
            return [{'CBSA Code': '1'}]
        monkeypatch.setattr(core, '_format_all_metros_for_excel', metros)

        def fake_run_query(client, sql, params, label='query', timeout=0):
            p = {x.name: getattr(x, 'values', getattr(x, 'value', None)) for x in params}
            seen['calls'].append((label, p))
            if label.startswith('peers'):
                seen.setdefault('peer_started', []).append(time.monotonic())
            if label == fail_label or (fail_label == 'first peer' and label.startswith('peers')):
                if fail_label == 'first peer':
                    time.sleep(0.3)   # long enough for the other peer query to be waiting for the slot
                seen['failed_at'] = time.monotonic()
                raise RuntimeError('query failed in this test')
            if label == 'peer selection volumes':
                return _volume_rows(volumes), {}
            if label == 'all metros':
                return [{'geoid5': g, 'year': y, 'loan_purpose': '1', 'total_originations': 10}
                        for g in GEOIDS + ['06037', '36061'] for y in (2023, 2024, 2025)], {}
            if label == 'subject lender':
                return [_row(y, CODES[pu], 20, g) for y in (2023, 2024, 2025) for g in GEOIDS
                        for pu in PURPOSES if volumes.get(pu, {}).get(SUBJECT)], {}
            assert label.startswith('peers')
            wanted = [pu for pu in PURPOSES if pu in p['loan_purpose']]
            return [_row(y, CODES[pu], peer_total[pu]) for y in (2023, 2024, 2025) for pu in wanted], {}
        monkeypatch.setattr(core.pushdown, 'run_query', fake_run_query)
        wizard = {'lender': {'name': 'Subject Bank', 'lei': SUBJECT}, 'geography_scope': 'custom',
                  'lenderAnalysis': {'customCounties': GEOIDS}, 'comparison_group': 'peers',
                  'years': [2023, 2024, 2025], 'filters': {}}
        wizard.update(copy.deepcopy(wizard_extra or {}))
        return core.run_lender_analysis(wizard, None, Tracker()), seen
    return go


def _peer_calls(seen):
    return {label: p for label, p in seen['calls'] if label.startswith('peers')}


def test_each_purpose_is_queried_with_its_own_peers_and_reported_on_its_own(run):
    result, seen = run()
    assert result['success'] is True
    calls = _peer_calls(seen)
    # The fake volumes are the same in every year, so each purpose has one peer set for all five years.
    assert sorted(calls) == ['peers purchase 2021/2022/2023/2024/2025', 'peers refinance 2021/2022/2023/2024/2025']   # equity has no peers: no query
    purchase, refinance = calls['peers purchase 2021/2022/2023/2024/2025'], calls['peers refinance 2021/2022/2023/2024/2025']
    assert purchase['leis'] == ['A'] and purchase['loan_purpose'] == 'purchase'
    assert sorted(refinance['leis']) == ['B', 'D'] and refinance['loan_purpose'] == 'refinance'
    by_purpose = result['report_data']['section2']['by_purpose']
    assert list(by_purpose) == ['purchase', 'refinance', 'equity']                 # no 'all'
    # Each table reads only its own purpose's peer rows: 400 and 700 loans per year.
    total = lambda pu: next(r for r in by_purpose[pu]['loans_by_race_ethnicity'] if r['Metric'] == 'Total Loans')['2025_Peer']
    assert total('purchase') == '400' and total('refinance') == '700'
    # The race disclosure and loan cost paths see only that purpose's peers too.
    assert by_purpose['purchase']['race_disclosure']['peer_rows'] and by_purpose['refinance']['race_disclosure']['peer_rows']
    tot = lambda pu: {r['year']: r['total_loans'] for r in by_purpose[pu]['race_disclosure']['peer_rows']}
    assert tot('purchase')[2025] == 400 and tot('refinance')[2025] == 700
    assert not by_purpose['equity']['race_disclosure']['peer_rows']
    assert by_purpose['equity']['loans_by_race_ethnicity']                         # the subject's own figures show
    eq = next(r for r in by_purpose['equity']['loans_by_race_ethnicity'] if r['Metric'] != 'Total Loans')
    assert eq['2025_Peer'] == 'N/A' and eq['2025_Diff'] == 'N/A' and eq['2025_Diff_Tested'] is False


def test_metadata_peer_list_and_peer_count(run):
    result, _ = run()
    md = result['metadata']
    pbp_md = md['peers_by_purpose']
    by_year = pbp_md['purchase'].pop('by_year')
    assert sorted(by_year) == ['2021', '2022', '2023', '2024', '2025'] and by_year['2023']['count'] == 1
    assert pbp_md['purchase'] == {'count': 1, 'strategy': 'standard', 'method': '50% to 200% of subject lender volume',
                                  'subject_loans': 5000, 'status': 'ok'}        # 1,000 loans in each of five years
    assert pbp_md['refinance']['count'] == 2 and pbp_md['equity']['status'] == 'no_peers'
    assert md['peer_count'] == 3                                                   # A, B, D distinct
    assert md['peer_selection_method'].startswith('Home purchase: 50% to 200% of subject lender volume. Refinance: ')
    assert 'Home equity: No peers' in md['peer_selection_method']
    rows = result['peer_list']
    assert {(r['lei'], r['purpose']) for r in rows} == {('A', 'purchase'), ('B', 'refinance'), ('D', 'refinance')}
    assert {r['year'] for r in rows} == {2021, 2022, 2023, 2024, 2025}
    assert len(rows) == 3 * 5                                                      # one row per peer, purpose and year
    assert all(r['chosen_by'] == 'rule' for r in rows)
    assert next(r for r in rows if r['lei'] == 'B')['loans'] == 2100


def test_peer_data_sheet_uses_each_purposes_peers(run):
    result, seen = run()
    assert sorted(seen['peer_sheets']) == [(['A'], ['purchase']), (['B', 'D'], ['refinance'])]
    assert {r['Loan Purpose'] for r in result['peer_data']} == {'Home purchase', 'Refinance'}


def test_one_purpose_chosen_builds_only_that_purpose(run):
    result, seen = run({'filters': {'loanPurpose': ['refinance']}},
                       volumes={'refinance': VOLUMES['refinance']})
    assert result['success'] is True
    assert list(result['report_data']['section2']['by_purpose']) == ['refinance']
    assert list(result['report_data'][EXCEL_KEY]['section2']['by_purpose']) == ['refinance']
    assert list(result['metadata']['peers_by_purpose']) == ['refinance']
    vol_call = next(p for label, p in seen['calls'] if label == 'peer selection volumes')
    assert vol_call['loan_purpose'] == 'refinance'
    assert list(_peer_calls(seen)) == ['peers']                                    # a single query


def test_no_subject_loans_in_one_purpose_still_completes_the_others(run):
    volumes = {'purchase': VOLUMES['purchase'], 'refinance': {'A': _v(900)}}
    result, _ = run(volumes=volumes)
    assert result['success'] is True
    md = result['metadata']['peers_by_purpose']
    assert md['refinance']['status'] == 'no_subject_loans' and md['purchase']['status'] == 'ok'
    by_purpose = result['report_data']['section2']['by_purpose']
    assert by_purpose['purchase']['loans_by_race_ethnicity'] and not by_purpose['refinance']['loans_by_race_ethnicity']


def test_no_subject_loans_in_any_chosen_purpose_fails(run):
    result, _ = run(volumes={'purchase': {'A': _v(900)}})
    assert result['success'] is False and 'No HMDA data found' in result['error']


def test_every_purpose_with_no_peers_still_reports_the_subject(run):
    volumes = {pu: {SUBJECT: _v(1000), 'Z': _v(900000)} for pu in PURPOSES}
    result, seen = run(volumes=volumes)
    assert result['success'] is True and not _peer_calls(seen)
    md = result['metadata']
    assert md['peer_count'] == 0 and all(e['status'] == 'no_peers' for e in md['peers_by_purpose'].values())
    assert result['peer_list'] == []


def test_type_group_uses_one_query_and_the_same_peers_for_every_purpose(run):
    result, seen = run({'comparison_group': 'banks'})
    calls = _peer_calls(seen)
    assert list(calls) == ['peers'] and set(calls['peers']['leis']) == {'A', 'B', 'C', 'D'}
    assert set(calls['peers']['loan_purpose'].split(',')) == {'purchase', 'refinance', 'equity'}
    md = result['metadata']
    assert md['peer_selection_method'] == 'All banks'
    assert all(e['count'] == 4 and e['status'] == 'ok' for e in md['peers_by_purpose'].values())
    assert all(r['purpose'] is None for r in result['peer_list'])
    assert 'Loan Purpose' not in result['peer_data'][0]


def test_custom_peers_are_used_exactly_for_every_purpose(run, monkeypatch):
    from justdata.apps.dataexplorer.lender_analysis import custom_peers as cp
    monkeypatch.setattr(cp, 'known_lender_leis', lambda: {'AAAAAAAAAAAAAAAAAAAA', 'BBBBBBBBBBBBBBBBBBBB'})
    chosen = ['AAAAAAAAAAAAAAAAAAAA', 'BBBBBBBBBBBBBBBBBBBB']
    result, seen = run({'comparison_group': 'custom', 'custom_peers': chosen})
    assert result['success'] is True
    calls = _peer_calls(seen)
    assert list(calls) == ['peers'] and sorted(calls['peers']['leis']) == chosen
    md = result['metadata']
    assert md['peer_selection_strategy'] == 'custom' and md['peer_count'] == 2
    assert all(e['strategy'] == 'custom' and e['count'] == 2 for e in md['peers_by_purpose'].values())
    assert all(r['purpose'] is None for r in result['peer_list'])


# ---- geography of the Excel copies ----------------------------------------------------------------

def test_all_metros_sheet_is_limited_to_the_selected_counties(run):
    result, seen = run()
    assert len(seen['metros']) == 1
    assert set(seen['metros'][0]['geoid5']) == set(GEOIDS)                         # 06037 and 36061 are left out
    assert result['all_metros_data']


def test_excel_copy_always_exists_and_covers_the_selected_geography(run, monkeypatch):
    from justdata.apps.dataexplorer import excel_years
    # Export years equal to the page years: the copy is still built.
    monkeypatch.setattr(core, 'export_years_for', lambda years: list(years))
    result, _ = run()
    excel = result['report_data'][EXCEL_KEY]
    assert excel['section1_scope'] == {'loan_purpose': 'selected', 'loan_amounts': 'selected', 'all_metros': 'selected'}
    # Subject rows are 20 loans in each of 2 counties per purpose: selected geography, not the 10-per-county national fake.
    row = next(r for r in excel['loan_purpose_over_time'] if r['year'] == 2025)
    assert row['Home Purchase'] == 40 and row['Refinance'] == 40 and row['Home Equity'] == 40
    assert excel['loan_amount_purpose_over_time']
    assert list(excel['section2']['by_purpose']) == ['purchase', 'refinance', 'equity']
    assert 'section1_scope' in excel_years.EXCEL_MERGE_KEYS
    # The page's own Section 1 loan purpose table stays nationwide.
    page = result['report_data']
    assert page['section1_scope']['loan_purpose'] == 'nationwide'
    nat = next(r for r in page['loan_purpose_over_time'] if r['year'] == 2025)
    assert nat['Home Purchase'] == 40 and nat['Refinance'] == 0                 # 4 counties x 10, purchase only


def test_loan_costs_without_peers_show_no_peer_value_or_gap():
    """No peers for a purpose: the cost rows say N/A, never a $0 peer and a false gap."""
    import pandas as pd
    from justdata.apps.dataexplorer.lender_report_builder import create_lender_loan_costs_comparison_table
    subject = pd.DataFrame([{'year': 2025, 'total_originations': 50, 'avg_property_value': 500000.0,
                             'avg_loan_amount': 100000.0, 'avg_interest_rate': 9.2,
                             'avg_total_loan_costs': 69.0, 'avg_origination_charges': 30.0}])
    for peers in (pd.DataFrame(), subject.iloc[0:0]):
        rows = create_lender_loan_costs_comparison_table(subject, peers, [2025]).to_dict('records')
        assert len(rows) == 6
        assert {r['2025_Peer'] for r in rows} == {'N/A'} and {r['2025_Diff'] for r in rows} == {'N/A'}
        assert next(r for r in rows if r['Metric'] == 'Interest Rate')['2025_Subject'] == '9.20%'


# ---- peers chosen year by year ------------------------------------------------------------------

def _by_year(spec):
    """{purpose: {year: {lei: volume}}} to the structures the selection reads."""
    by_year = {p: {y: {lei: _v(n) for lei, n in lenders.items()} for y, lenders in years.items()} for p, years in spec.items()}
    pooled = {}
    for p, years in by_year.items():
        for lenders in years.values():
            for lei, v in lenders.items():
                t = pooled.setdefault(p, {}).setdefault(lei, {'total_volume': 0, 'loans': 0, 'type_name': 'Bank'})
                t['total_volume'] += v['total_volume']
                t['loans'] += v['loans']
    return by_year, pooled


def _select_by_year(spec, years, **kw):
    by_year, pooled = _by_year(spec)
    return pbp.select_peers_by_purpose_year(by_year, pooled, SUBJECT, list(spec), years, 'peers', None, 0.5, 2.0, 'All other lenders')


# The subject shrinks from 10,000 loans to 1,000. A is the right size in 2021, B in 2023.
SWING = {'refinance': {2021: {SUBJECT: 10000, 'A': 9000, 'B': 1000},
                       2023: {SUBJECT: 1000, 'A': 9000, 'B': 900}}}


def test_peers_are_chosen_for_each_year_on_its_own():
    sel = _select_by_year(SWING, [2021, 2023])['refinance']
    assert sel['by_year'][2021]['leis'] == ['A'] and sel['by_year'][2023]['leis'] == ['B']
    assert sorted(sel['leis']) == ['A', 'B'] and sel['count'] == 2 and sel['status'] == 'ok'
    assert sel['subject_loans'] == 11000
    # Pooled, the subject's 11,000 loans would have matched neither lender's 9,000 or 1,900.
    pooled = _select({'refinance': _by_year(SWING)[1]['refinance']}, ['refinance'])['refinance']
    assert pooled['leis'] == ['A']


def test_a_year_with_no_peers_or_no_subject_loans_is_its_own_status():
    spec = {'purchase': {2021: {SUBJECT: 1000, 'A': 900}, 2022: {'A': 900}, 2023: {SUBJECT: 1000, 'A': 90000}}}
    sel = _select_by_year(spec, [2021, 2022, 2023])['purchase']
    assert sel['by_year'][2021]['status'] == 'ok'
    assert sel['by_year'][2022]['status'] == 'no_subject_loans' and sel['by_year'][2022]['leis'] == []
    assert sel['by_year'][2023]['status'] == 'no_peers'
    assert sel['status'] == 'ok' and sel['strategy'] == 'mixed'


def test_peer_cells_group_years_and_purposes_that_share_a_peer_set():
    spec = {'refinance': {2021: {SUBJECT: 10000, 'A': 9000}, 2022: {SUBJECT: 10000, 'A': 9500}, 2023: {SUBJECT: 1000, 'B': 900}},
            'purchase': {2021: {SUBJECT: 100, 'A': 90}, 2022: {SUBJECT: 100, 'C': 90}, 2023: {SUBJECT: 100, 'C': 90}}}
    sel = _select_by_year(spec, [2021, 2022, 2023])
    groups = {tuple(sorted(g['leis'])): g for g in pbp.peer_cells(sel, ['refinance', 'purchase'], [2021, 2022, 2023])}
    assert groups[('A',)]['cells'] == {('refinance', 2021), ('refinance', 2022), ('purchase', 2021)}
    assert groups[('B',)]['cells'] == {('refinance', 2023)}
    assert groups[('C',)]['cells'] == {('purchase', 2022), ('purchase', 2023)}
    assert groups[('A',)]['purposes'] == ['refinance', 'purchase'] and groups[('A',)]['years'] == [2021, 2022]


def test_a_custom_list_is_the_same_in_every_year():
    by_year, pooled = _by_year(SWING)
    sel = pbp.select_peers_by_purpose_year(by_year, pooled, SUBJECT, ['refinance'], [2021, 2023], 'peers', ['Z'], 0.5, 2.0, 'Chosen by the user')
    assert sel['refinance']['by_year'][2021]['leis'] == ['Z'] and sel['refinance']['by_year'][2023]['leis'] == ['Z']
    assert [g['cells'] for g in pbp.peer_cells(sel, ['refinance'], [2021, 2023])] == [{('refinance', 2021), ('refinance', 2023)}]


def test_a_run_keeps_only_the_cells_each_peer_set_was_chosen_for(run):
    """A peer query reads every year and purpose of its group, so rows outside its cells are dropped."""
    volumes = {'purchase': {SUBJECT: _v(1000), 'A': _v(1100)}}
    result, seen = run(volumes=volumes)
    assert result['success'] is True
    assert {r['year'] for r in result['peer_list']} == {2021, 2022, 2023, 2024, 2025}


def test_the_widened_range_breaks_ties_by_lei_so_every_run_picks_the_same_20():
    """With no lender at 50% to 200%, the 20 largest at 25% to 400% are kept. Lenders tied at the 20th place
    are decided by LEI, not by the order the database returned them (2026-12-17)."""
    import random
    from justdata.apps.dataexplorer.lender_analysis import peers_by_purpose as pbp
    by_lei = {'SUBJECT': {'loans': 100}}
    by_lei.update({f'BIG{i:02d}': {'loans': 300} for i in range(15)})      # 300%: widened range only
    by_lei.update({f'TIE{i:02d}': {'loans': 30} for i in range(10)})       # 30%: ten tied for the last five places
    by_lei['TINY'] = {'loans': 10}                                         # 10%: outside both ranges
    picks = set()
    for seed in range(20):
        items = list(by_lei.items())
        random.Random(seed).shuffle(items)
        out = pbp.select_peers_by_purpose({'purchase': dict(items)}, 'SUBJECT', ['purchase'], 'peers', None, 0.5, 2.0)
        assert out['purchase']['strategy'] == 'expanded' and out['purchase']['count'] == 20
        picks.add(tuple(sorted(out['purchase']['leis'])))
    assert len(picks) == 1
    chosen = set(picks.pop())
    assert {f'BIG{i:02d}' for i in range(15)} <= chosen and 'TINY' not in chosen
    assert {x for x in chosen if x.startswith('TIE')} == {f'TIE{i:02d}' for i in range(5)}


def test_the_excel_sheet_and_the_peer_queries_share_one_limit(run, monkeypatch):
    """Both sets of queries take their slots from one counter of pbp.MAX_PEER_QUERIES, so together they never
    run more than that many at once (Codex, 2026-12-17)."""
    made = []

    class Counted:
        def __init__(self, n):
            self.limit, self.active, self.most, self.taken = n, 0, 0, 0
            self.lock = threading.Lock()
            made.append(self)

        def __enter__(self):
            with self.lock:
                self.active += 1
                self.taken += 1
                self.most = max(self.most, self.active)

        def __exit__(self, *exc):
            with self.lock:
                self.active -= 1
    monkeypatch.setattr(threading, 'BoundedSemaphore', Counted)
    result, seen = run(sheet_delay=0.01)
    assert result['success'] is True and len(made) == 1
    counter = made[0]
    assert counter.limit == pbp.MAX_PEER_QUERIES
    assert counter.taken == len(seen['peer_sheets']) + len(_peer_calls(seen)) > 0


def test_a_failed_report_starts_no_more_excel_queries(run, monkeypatch):
    monkeypatch.setattr(pbp, 'MAX_PEER_QUERIES', 1)
    result, seen = run(fail_label='subject lender', sheet_delay=0.05)
    assert result['success'] is False
    time.sleep(0.5)   # long enough for any queued sheet query to have started if it were going to
    late = [t for t in seen.get('sheet_started', []) if t > seen['failed_at']]
    assert late == [] and len(seen.get('sheet_started', [])) < 6


def test_after_a_peer_query_fails_a_query_waiting_for_a_slot_does_not_start(run, monkeypatch):
    """Two peer queries run at once but only one slot is free: the second waits for it. When the first fails, the
    second takes the slot, sees the report has failed and does not run. (Python's pool already cancels queries
    that have not started; this covers the ones already waiting for a slot.)"""
    real = threading.BoundedSemaphore
    monkeypatch.setattr(pbp, 'MAX_PEER_QUERIES', 2)
    monkeypatch.setattr(threading, 'BoundedSemaphore', lambda n: real(1))
    result, seen = run(fail_label='first peer', sheet_delay=0.0)
    assert result['success'] is False
    assert len(seen['peer_started']) == 1
