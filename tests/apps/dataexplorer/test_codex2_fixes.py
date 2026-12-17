"""Fixes from the second Codex methods audit of DataExplorer (Jay, 2026-12-12).

F1 borrower income on reported income, F3 5+ units, F5 no race data, F7 B25032 failure,
F8 top-ten tie-break, F9 Area Excel number formats, and the wording of F2, F4 and F6.
Hand-made numbers, no network.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from justdata.apps.dataexplorer import lender_report_builder as lrb
from justdata.apps.dataexplorer.report_builder import queries
from justdata.apps.dataexplorer.report_builder.income_switch import period_note, use_reported_income
from justdata.apps.dataexplorer.report_builder.sections.housing_units import create_housing_units_table
from justdata.apps.dataexplorer.report_builder.sections.lender_borrower_income import (
    create_lender_borrower_income_table)
from justdata.apps.dataexplorer.report_builder.top_lenders import top_lender_names
from tests.apps.dataexplorer.test_excel_five_years import _area, _lender, _rows, area_offline  # noqa: F401
from tests.apps.dataexplorer.test_pushdown import fake_cbsa  # noqa: F401

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
JS = DE / 'static' / 'js'


def _read(path):
    return Path(path).read_text(encoding='utf-8')


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=60, cwd=str(JS))
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


# ---- F1: borrower income on loans that reported income above zero -----------------------------

def _income_row(**over):
    """100 loans: 50 positive-income LMI, 30 positive-income upper, 10 zero income, 10 blank.
    The old columns count the 10 zero-income loans as low income (60 LMI of 100)."""
    row = {'lei': 'L1', 'lender_name': 'Alpha Bank', 'lender_type': 'Bank or Affiliate', 'year': 2024,
           'geoid5': '01001', 'county_state': 'A County, AL', 'county_code': '01001', 'loan_purpose': '1',
           'total_originations': 100,
           'lmib_originations': 60, 'low_income_borrower_originations': 60, 'moderate_income_borrower_originations': 0,
           'middle_income_borrower_originations': 0, 'upper_income_borrower_originations': 30,
           'income_reported_originations': 80, 'lmib_reported_originations': 50,
           'low_income_borrower_reported_originations': 30, 'moderate_income_borrower_reported_originations': 20,
           'middle_income_borrower_reported_originations': 0, 'upper_income_borrower_reported_originations': 30,
           'zero_income_originations': 10, 'no_income_originations': 10, 'unplaced_income_originations': 0}
    row.update(over)
    return row


def test_lender_table_in_section3_uses_reported_income():
    df, _ = use_reported_income(pd.DataFrame([_income_row()]))
    row = create_lender_borrower_income_table(df, [2024]).iloc[0]
    assert row['Low to Moderate Income Borrowers (%) (≤80% of AMFI)'] == '62.5'   # 50 / 80, not 60 / 100
    assert row['Upper Income Borrowers (%) (>120% of AMFI)'] == '37.5'
    assert row['Income Not Reported (%)'] == '20.0'                                # 20 of 100 loans left out
    assert row['_income_base'] == 80


def test_section3_table_without_the_new_columns_keeps_total_loans_as_the_base():
    old = {k: v for k, v in _income_row().items() if 'reported' not in k and k not in (
        'zero_income_originations', 'no_income_originations', 'unplaced_income_originations')}
    df, left_out = use_reported_income(pd.DataFrame([old]))
    assert left_out == []
    row = create_lender_borrower_income_table(df, [2024]).iloc[0]
    assert row['Low to Moderate Income Borrowers (%) (≤80% of AMFI)'] == '60.0'
    assert period_note(df) == ''


def test_zero_income_base_gives_a_blank_share():
    df, _ = use_reported_income(pd.DataFrame([_income_row(
        income_reported_originations=0, lmib_reported_originations=0, low_income_borrower_reported_originations=0,
        moderate_income_borrower_reported_originations=0, upper_income_borrower_reported_originations=0,
        zero_income_originations=60, no_income_originations=40)]))
    row = create_lender_borrower_income_table(df, [2024]).iloc[0]
    assert row['Low to Moderate Income Borrowers (%) (≤80% of AMFI)'] == ''
    assert row['Income Not Reported (%)'] == '100.0'


def test_period_note_counts_the_loans_left_out():
    df, _ = use_reported_income(pd.DataFrame([_income_row()]))
    note = period_note(df)
    assert '20 that did not report an income' in note and 'other 80 of 100 loans' in note


def test_area_report_borrower_income_uses_reported_income(area_offline):
    rows = [_income_row()]
    for r in _rows(1, 1):   # a full Area row (tract and cost fields), with the hand-made income counts
        full = {**r, **_income_row()}
        rows = [full]
    report = _area(rows, [2024])
    t2 = report['section2']['by_purpose']['purchase']
    table = {r['Metric']: r for r in t2['loans_by_borrower_income']}
    lmi = next(v for k, v in table.items() if k.startswith('Low to Moderate'))
    assert lmi['2024'] == '62.5%'                          # 50 / 80 (old: 60 / 100 = 60.0%)
    assert t2['income_base'] == {'2024': 80}
    assert '20 loans that did not report an income' in t2['income_exclusion_note']
    t3 = report['section3']['by_purpose']['purchase']
    assert '20 that did not report an income' in t3['income_exclusion_note']
    lender = t3['loans_by_borrower_income'][0]
    assert lender['Low to Moderate Income Borrowers (%) (≤80% of AMFI)'] == '62.5'


def test_lender_report_borrower_income_uses_reported_income(fake_cbsa):
    subject = [{**r, **_income_row()} for r in _rows(1, 1)]
    peers = [{**r, **_income_row(lei='P1', lender_name='Peer Bank',
                                 lmib_reported_originations=20, income_reported_originations=40,
                                 low_income_borrower_reported_originations=10,
                                 moderate_income_borrower_reported_originations=10,
                                 upper_income_borrower_reported_originations=20)} for r in _rows(2, 1, lei='P1', name='Peer Bank')]
    report = _lender(subject, peers, [2024])
    tables = report['section2']['by_purpose']['purchase']
    lmi = next(r for r in tables['loans_by_borrower_income'] if r['Metric'].startswith('Low to Moderate'))
    assert lmi['2024_Subject'] == '62.5%'                  # 50 / 80
    assert lmi['2024_Peer'] == '50.0%'                     # 20 / 40
    assert '20 loans that did not report an income' in tables['income_exclusion_note']


# ---- F5: no race data gives a dash, not 0.0% ----------------------------------------------------

def test_lender_report_shows_a_dash_when_no_loan_has_race_data(fake_cbsa):
    subject = [{**r, 'year': 2024, 'loan_purpose': '1', 'total_originations': 100, 'loans_with_demographic_data': 0, 'hispanic_originations': 0,
                'white_originations': 0, 'black_originations': 0} for r in _rows(1, 1)]
    peers = [{**r, 'year': 2024, 'loan_purpose': '1', 'total_originations': 100, 'loans_with_demographic_data': 0} for r in _rows(2, 1, lei='P1', name='Peer Bank')]
    report = _lender(subject, peers, [2024])
    race = report['section2']['by_purpose']['purchase']['loans_by_race_ethnicity']
    row = next(r for r in race if r['Metric'].startswith('White'))
    assert row['2024_Subject'] == '—' and row['2024_Peer'] == '—' and row['2024_Diff'] == '—'
    assert not row['2024_Diff_Significant'] and row['2024_Diff_Tested'] is False


def test_share_base_has_no_fallback_for_race():
    df = pd.DataFrame([{'total_originations': 100, 'loans_with_demographic_data': 0}])
    assert lrb.share_base(df, 'white_originations') == 0
    assert lrb.share_base(df, 'lmict_originations') == 100


# ---- F3: 5+ units matches only the HMDA range strings ------------------------------------------

def test_five_plus_units_filter_matches_only_the_range_strings():
    from justdata.apps.dataexplorer.lender_analysis.filters import apply_filters_to_sql_template
    from justdata.apps.lendsight.core import load_sql_template
    sql = apply_filters_to_sql_template(load_sql_template(), {
        'action_taken': ['1'], 'occupancy': ['1'], 'total_units': ['5+'], 'construction': ['1'], 'loan_type': ['1']})
    assert "h.total_units IN ('5-24','25-49','50-99','100-149','>149')" in sql
    assert "NOT IN ('1','2','3','4')" not in sql
    for name in ('data_utils.py', 'lender_analysis/core.py', 'lender_analysis/data_check.py', 'lender_analysis/formatters.py'):
        assert "NOT IN ('1','2','3','4')" not in _read(DE / name), name


# ---- F7: a failed B25032 request is blank, not 0% ----------------------------------------------

B25024 = {'B25024_002E': '300', 'B25024_003E': '50', 'B25024_004E': '40', 'B25024_005E': '30',
          'B25024_006E': '10', 'B25024_007E': '20', 'B25024_008E': '30', 'B25024_009E': '40',
          'B25024_010E': '50', 'B25001_001E': '1000'}


def _census(fail_b25032):
    def fake(url, params, **kwargs):
        names = params['get'].split(',')
        if fail_b25032 and 'B25032_003E' in names:
            raise RuntimeError('Census request timed out')
        values = dict(B25024)
        if not fail_b25032:
            values.update({'B25032_003E': '100', 'B25032_004E': '20', 'B25032_005E': '5', 'B25032_006E': '5',
                           'B25032_014E': '10', 'B25032_015E': '10', 'B25032_016E': '20', 'B25032_017E': '30'})
        return [names, [values.get(n, 'x' if n == 'NAME' else '0') for n in names]]
    return fake


@pytest.mark.parametrize('fail', [True, False])
def test_failed_b25032_request_leaves_owner_occupancy_blank(monkeypatch, fail):
    monkeypatch.setattr(queries, '_census_api_request_with_retry', _census(fail))
    monkeypatch.setattr(queries.time, 'sleep', lambda s: None)
    housing = queries.fetch_acs_housing_data(['24031'], api_key='k')
    period = housing['24031']['time_periods']['acs_2016_2020']
    row = next(r for r in create_housing_units_table(housing, ['24031']) if r['time_period'] == 'acs_2016_2020')
    if fail:
        assert period['owner_occupied_1_detached'] is None and period['occupied_1_detached'] is None
        assert row['pct_1_4_owner_occupied'] is None           # old code: 0 / 420 = 0.0%
        assert row['pct_1_4_units'] == pytest.approx(42.0)     # B25024 figures still show
    else:
        assert row['pct_1_4_owner_occupied'] == pytest.approx(130 / 200 * 100)


def test_one_county_without_b25032_blanks_the_pooled_percentage():
    good = {'year': '2024 ACS', 'total_housing_units': 1000, 'units_1_detached': 300, 'units_1_attached': 50,
            'units_2': 40, 'units_3_4': 30, 'owner_occupied_1_detached': 100, 'owner_occupied_1_attached': 20,
            'owner_occupied_2': 5, 'owner_occupied_3_4': 5, 'occupied_1_detached': 110, 'occupied_1_attached': 30,
            'occupied_2': 25, 'occupied_3_4': 35}
    bad = {**good, **{k: None for k in good if k.startswith(('owner_occupied', 'occupied'))}}
    data = {'01001': {'time_periods': {'acs_recent': good}}, '01003': {'time_periods': {'acs_recent': bad}}}
    row = create_housing_units_table(data, ['01001', '01003'])[-1]
    assert row['pct_1_4_owner_occupied'] is None
    data['01003'] = {'time_periods': {'acs_recent': good}}
    assert create_housing_units_table(data, ['01001', '01003'])[-1]['pct_1_4_owner_occupied'] == pytest.approx(130 / 200 * 100)


# ---- F8: top ten with a fixed order for ties -----------------------------------------------------

def test_top_lenders_break_ties_by_lei_then_name():
    rows = [{'lei': 'Z', 'lender_name': 'Zed', 'total_originations': 5}, {'lei': 'B', 'lender_name': 'Bee', 'total_originations': 5},
            {'lei': 'A', 'lender_name': 'Aye', 'total_originations': 5}, {'lei': 'C', 'lender_name': 'Big', 'total_originations': 9}]
    for order in (rows, rows[::-1], rows[1:] + rows[:1]):
        assert top_lender_names(pd.DataFrame(order), n=3) == ['Big', 'Aye', 'Bee']
    same_lei = [{'lei': 'A', 'lender_name': 'Beta', 'total_originations': 4}, {'lei': 'A', 'lender_name': 'Alpha', 'total_originations': 4}]
    assert top_lender_names(pd.DataFrame(same_lei), n=1) == ['Alpha']


def test_coordinator_uses_the_tie_break_helper_everywhere():
    src = _read(DE / 'report_builder' / 'coordinator.py')
    assert 'head(10)' not in src and src.count('top_lender_names_for(') == 4


# ---- F9: number formats in the Area workbook -----------------------------------------------------

def test_area_workbook_cells_carry_number_formats():
    out = _node(r"""
      global.window = global; var F = require('./de_formats.js');
      var X = {utils: {encode_cell: function (a) { return a.r + ',' + a.c; }}};
      var s2 = [['Metric', '2024', 'Change, 2024 to 2025', 'Population Share (%)'],
                ['Total loans', 1935, -3.2, null], ['Low Income Borrowers (50% of AMFI or less)', 12.34, 0.8, 15.2]];
      var costs = [['Metric', '2024', 'Change Over Time (2024-2025)'], ['Property Value', 300000, 5.2], ['Interest Rate', 6.85, -0.12],
                   ['Loans counted', 40, null]];
      var lenders = [['Lender', 'Lender Type', 'Total Loans', 'White (%)', 'Interest Rate', 'Closing Costs'], ['Acme', 'Bank', 1200, 55.5, 6.5, 4100]];
      var s1 = [['Period', 'Median home value', 'Housing units', 'In buildings with 1 to 4 units (%)'], ['ACS 2020 to 2024', 250000, 1000, 42.5]];
      var hhi = [['Year', 'Home Purchase HHI'], [2024, 1234]];
      function z(aoa, name) {
        var ws = {};
        aoa.forEach(function (r, i) { r.forEach(function (v, j) { if (i) ws[i + ',' + j] = {v: v, t: typeof v === 'number' ? 'n' : 's'}; }); });
        F.apply(ws, aoa, X, name);
        return Object.keys(ws).filter(function (k) { return typeof aoa[+k.split(',')[0]][+k.split(',')[1]] === 'number'; })
          .map(function (k) { return k + '=' + ws[k].z; });
      }
      console.log(JSON.stringify({s2: z(s2, 'S2 All Race'), costs: z(costs, 'S2 All Costs'), lenders: z(lenders, 'S3 All Race'),
        s1: z(s1, 'S1 Housing Units'), hhi: z(hhi, 'S4 HHI')}));
    """)
    assert out['s2'] == ['1,1=#,##0', '1,2=+0.0"%";-0.0"%";0.0"%"', '2,1=0.0"%"', '2,2=+0.0"pp";-0.0"pp";0.0"pp"', '2,3=0.0"%"']
    assert out['costs'] == ['1,1=$#,##0', '1,2=+0.0"%";-0.0"%";0.0"%"', '2,1=0.00"%"', '2,2=+0.00"pp";-0.00"pp";0.00"pp"', '3,1=#,##0']
    assert out['lenders'] == ['1,2=#,##0', '1,3=0.0"%"', '1,4=0.00"%"', '1,5=$#,##0']
    assert out['s1'] == ['1,1=$#,##0', '1,2=#,##0', '1,3=0.0"%"']
    assert out['hhi'] == ['1,0=0', '1,1=#,##0']


def test_area_workbook_applies_formats_and_writes_the_income_note():
    out = _node(r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x); }, charts: {}};
      require('./de_units.js'); require('./de_formats.js'); require('./de_race_disclosure.js'); require('./de_area_tables.js'); require('./de_area_export.js');
      var book = {sheets: []}, formatted = [];
      window.XLSX = {utils: {book_new: function () { book = {sheets: []}; return book; },
        aoa_to_sheet: function (aoa) { return {aoa: aoa}; }, book_append_sheet: function (b, ws, name) { b.sheets.push({name: name, aoa: ws.aoa}); },
        encode_cell: function (a) { return 'A' + a.r + '_' + a.c; }, decode_range: function () { return {s: {r: 0, c: 0}, e: {r: 0, c: 0}}; }, encode_range: function () { return 'A1'; }},
        writeFile: function () {}};
      var by = {all: {loans_by_borrower_income: [{Metric: 'Total Loans', '2024': '100'},
                {Metric: 'Low to Moderate Income Borrowers (%) (≤80% of AMFI)', '2024': '62.5%'}],
                income_exclusion_note: 'In 2024, borrower income shares leave out 20 loans that did not report an income.'}};
      var rd = {data_type: 'originations', section2: {years: [2024], by_purpose: by}, section3: {years: [2024], by_purpose: {}}, section4: {}};
      window.DEAreaExport.build(rd, {years: [2024], county_names: ['A County'], filters: {actionTaken: 'origination', loanPurpose: ['home-purchase', 'refinance', 'home-equity']}}, {}, 'Test', null);
      var s = book.sheets.filter(function (x) { return /Borrower Income/.test(x.name); })[0];
      var notes = book.sheets.filter(function (x) { return x.name === 'Notes & Methods'; })[0];
      console.log(JSON.stringify({sheet: s && JSON.stringify(s.aoa), notes: JSON.stringify(notes.aoa)}));
    """)
    assert '20 loans that did not report an income' in out['sheet']
    assert 'Borrower income shares are of loans that reported an income above zero' in out['notes']
    assert '25th, 50th and 75th percentile' in out['notes']
    assert 'including values of zero' in out['notes'] and 'fewer than 1,000' not in out['notes']
    assert 'ordered by LEI and then by lender name' in out['notes']


def test_formats_script_is_loaded_and_the_js_files_stay_small():
    assert 'js/de_formats.js' in _read(DE / 'templates' / 'area_report.html')
    for path in JS.glob('*.js'):
        assert len(path.read_text(encoding='utf-8').splitlines()) <= 500, path.name


# ---- Wording: F2, F4, F6 -----------------------------------------------------------------------------

AREA_METHODS = DE / 'templates' / 'partials' / '_de_area_methods.html'
LENDER_METHODS = DE / 'templates' / 'partials' / '_lender_report_methodology.html'


def test_area_cost_rule_is_described_as_the_loan_count_rule_it_is():
    text = _read(AREA_METHODS)
    assert 'Averages count every loan that reports the value, including values of zero.' in text
    assert 'fewer than 1,000' not in text
    for blob in (_read(JS / 'de_area_export.js'), _read(JS / 'de_area_tables.js')):
        assert 'exempt lenders' not in blob and 'Partially exempt' not in blob
    assert 'exempt lenders' not in _read(LENDER_METHODS) and 'exempt lenders' not in _read(JS / 'de_lender_export.js')
    assert 'including values of zero' in _read(LENDER_METHODS) and 'small-lender rule' not in _read(LENDER_METHODS)


def test_minority_bands_wording_says_percentiles_and_ties():
    sentence = 'Tracts are placed in four bands by the 25th, 50th and 75th percentile of minority population share; tracts with the same share stay together, so the bands can differ in size.'
    assert sentence in _read(AREA_METHODS)
    assert sentence in _read(JS / 'de_area_export.js')
    assert 'four equal groups' not in _read(AREA_METHODS) + _read(JS / 'de_area_export.js')


def test_lender_methods_list_gleif_and_bank_background_sources():
    text = _read(LENDER_METHODS)
    for term in ('GLEIF', 'FDIC BankFind', 'Call Reports', 'Summary of Deposits', 'CRA exam ratings'):
        assert term in text, term
    export = _read(JS / 'de_lender_export.js')
    assert 'GLEIF records' in export and 'FDIC Call Reports (financial condition)' in export


def test_methods_describe_the_reported_income_base_and_the_tie_break():
    area, lender = _read(AREA_METHODS), _read(LENDER_METHODS)
    assert 'Borrower income shares are of loans that reported an income above zero' in area
    assert 'Lenders with the same loan count are ordered by LEI and then by lender name.' in area
    assert 'Borrower income shares use loans that reported an income above zero' in lender
    assert 'total originations) × 100' not in lender


# ---- A significant difference gets the asterisk whether the lender is above or below peers (Jay, 2026-12-13) --

def _lmi_diff_row(peer_lmib, peer_reported, fake):
    subject = [{**r, **_income_row()} for r in _rows(1, 1)]
    peers = [{**r, **_income_row(lei='P1', lender_name='Peer Bank', total_originations=1000,
                                 lmib_reported_originations=peer_lmib, income_reported_originations=peer_reported,
                                 low_income_borrower_reported_originations=peer_lmib // 2,
                                 moderate_income_borrower_reported_originations=peer_lmib - peer_lmib // 2,
                                 upper_income_borrower_reported_originations=peer_reported - peer_lmib)}
             for r in _rows(2, 1, lei='P1', name='Peer Bank')]
    report = _lender(subject, peers, [2024])
    tables = report['section2']['by_purpose']['purchase']
    return next(r for r in tables['loans_by_borrower_income'] if r['Metric'].startswith('Low to Moderate'))


def test_a_significantly_higher_share_than_peers_gets_the_asterisk(fake_cbsa):
    row = _lmi_diff_row(100, 400, fake_cbsa)                 # lender 62.5% against peers 25.0%
    assert row['2024_Diff'] == '+37.5pp*'
    assert row['2024_Diff_Significant'] is True and row['2024_Diff_Tested'] is True


def test_a_significantly_lower_share_than_peers_still_gets_the_asterisk(fake_cbsa):
    row = _lmi_diff_row(360, 400, fake_cbsa)                 # lender 62.5% against peers 90.0%
    assert row['2024_Diff'] == '-27.5pp*'
    assert row['2024_Diff_Significant'] is True


def test_a_higher_share_that_is_not_significant_has_no_asterisk(fake_cbsa):
    row = _lmi_diff_row(48, 80, fake_cbsa)                   # lender 62.5% against peers 60.0%
    assert row['2024_Diff'] == '+2.5pp'
    assert row['2024_Diff_Significant'] is False and row['2024_Diff_Tested'] is True


def test_the_page_and_the_workbook_describe_the_asterisk_for_both_directions():
    tables = _read(JS / 'de_lender_tables.js')
    assert "isTrue(row[year + '_Diff_Significant']) ? (up ? 'is-up' : 'is-down') : 'is-flat'" in tables
    export = _read(JS / 'de_lender_export.js')
    assert 'Statistically significant difference from peers, higher or lower' in export
    assert 'lender below peers' not in export and 'negative difference' not in export
    page = _read(DE / 'templates' / 'lender_report.html')
    assert 'statistically significant difference from peers' in page and 'lower than peers and statistically' not in page
    methods = _read(DE / 'templates' / 'partials' / '_lender_report_methodology.html')
    assert 'AND negative' not in methods and 'significant negative difference' not in methods
