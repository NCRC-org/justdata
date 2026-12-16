"""Lender Report Excel download: report-ready layout (2026-12-09). Run in node against de_lender_export.js."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
EXPORT_JS = (DE / 'static' / 'js' / 'de_lender_export.js').as_posix()
BG_JS = (DE / 'static' / 'js' / 'de_lender_background.js').as_posix()


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def _n(v, z):
    return {'t': 'n', 'v': v, 'z': z}


RACE = [
    {'Metric': 'Total Loans', '2024_Subject': 44, '2024_Peer': 6271, '2024_Diff': '—', '2023_Subject': 57, '2023_Peer': 3044, '2023_Diff': '—'},
    {'Metric': 'Hispanic (%)', '2024_Subject': 9.3, '2024_Peer': 16, '2024_Diff': '-6.7pp*', '2024_Diff_Tested': True, '2024_Diff_Significant': True, '2024_Diff_IsNegative': True,
     '2023_Subject': 0, '2023_Peer': 4.2, '2023_Diff': '-4.2pp', '2023_Diff_Tested': False, '2023_Diff_Significant': None, '2023_Diff_IsNegative': True},
    {'Metric': 'White (%)', '2024_Subject': 74.7, '2024_Peer': 'N/A', '2024_Diff': 'N/A', '2024_Diff_Tested': False,
     '2023_Subject': 70, '2023_Peer': 60, '2023_Diff': '+10.0pp', '2023_Diff_Tested': True, '2023_Diff_Significant': True, '2023_Diff_IsNegative': False},
]
COSTS = [
    {'Metric': 'Loan Amount', '2024_Subject': '$579,263', '2024_Peer': '$550,668', '2024_Diff': '+$28,595', '2023_Subject': '$-1,000', '2023_Peer': '$2,000', '2023_Diff': '-$3,000'},
    {'Metric': 'Interest Rate', '2024_Subject': 6.5, '2024_Peer': 6.6, '2024_Diff': '-0.10pp', '2023_Subject': 'N/A', '2023_Peer': 'N/A', '2023_Diff': 'N/A'},
]


def _s2():
    return _node(f"""
      global.window = global; const E = require('{EXPORT_JS}');
      E.notesRows({{lender: {{name: 'X'}}}}, {{years: [2024]}}, 'now');   // sets the unit wording
      const race = {json.dumps(RACE)};
      console.log(JSON.stringify([E.s2Aoa(race, false), E.s2Aoa(E.costRows({json.dumps(COSTS)}, [{{Metric: 'Total Loans', '2024_Subject': '12', '2023_Subject': '80'}}]), true)]));
    """)


def test_s2_sheet_has_metric_first_years_in_order_numbers_and_marks():
    share, costs = _s2()
    head = share['aoa'][0]
    assert head == ['Metric', '2023 Lender', '2023 Peers', '2023 Difference (pp)', '2023 Note', '2024 Lender', '2024 Peers', '2024 Difference (pp)', '2024 Note']
    total, hisp, white = share['aoa'][1:4]
    assert total[1:4] == [_n(57, '#,##0'), _n(3044, '#,##0'), None] and total[5:8] == [_n(44, '#,##0'), _n(6271, '#,##0'), None]
    # Differences are numbers with a signed format; * means significantly lower, the dagger means not tested.
    assert hisp[3] == _n(-4.2, '+0.0;-0.0;0.0') and hisp[4] == '†'
    assert hisp[7] == _n(-6.7, '+0.0;-0.0;0.0') and hisp[8] == '*'
    # A missing value is an empty cell, never "N/A" or 0; a real zero stays 0.
    assert hisp[1] == _n(0, '0.0') and white[6] is None and white[7] is None and white[8] is None
    assert white[3] == _n(10.0, '+0.0;-0.0;0.0') and white[4] is None
    flat = json.dumps(share['aoa'])
    assert 'N/A' not in flat and 'IsNegative' not in flat and '_Subject' not in flat and 'True' not in flat
    legend = ' '.join(str(r[0]) for r in share['aoa'][4:] if r)
    assert '* Statistically significant' in legend and '† Too few loans to test' in legend
    assert share['cols'][0] == {'wch': 46} and len(share['cols']) == len(head)


def test_loan_costs_are_numbers_with_currency_and_rate_formats_and_keep_count_and_caution():
    _, costs = _s2()
    rows = {r[0]: r for r in costs['aoa'][1:] if r}
    # 2023 rests on 80 loans (no Note column); 2024 on 12 (Note column with the double dagger).
    assert costs['aoa'][0] == ['Metric', '2023 Lender', '2023 Peers', '2023 Difference', '2024 Lender', '2024 Peers', '2024 Difference', '2024 Note']
    la = rows['Loan Amount']
    assert la[1] == _n(-1000, '$#,##0') and la[3] == _n(-3000, '+$#,##0;-$#,##0;$0')
    assert la[4] == _n(579263, '$#,##0') and la[6] == _n(28595, '+$#,##0;-$#,##0;$0') and la[7] == '\u2021'
    ir = rows['Interest Rate']
    assert ir[1] is None and ir[2] is None and ir[3] is None
    assert ir[4] == _n(6.5, '0.00') and ir[6] == _n(-0.1, '+0.00;-0.00;0.00')
    assert rows['Lender loans counted'][4] == _n(12, '#,##0') and rows['Lender loans counted'][1] == _n(80, '#,##0')
    assert any('fewer than 50 loans' in str(r[0]) for r in costs['aoa'] if r)


FIN = [{'report_date': '2025-12-31', 'total_assets_000s': 161166000, 'total_deposits_000s': 131251000, 'gross_loans_000s': 100310000, 'loans_to_deposits_pct': 76.4,
        'residential_share_of_loans_pct': 24.8, 'cre_to_capital_pct': 310.5, 'cre_growth_36m_pct': 7, 'construction_to_capital_pct': 16, 'cre_definition': 'interagency_2006',
        'cre_screen_met': False, 'construction_screen_met': False}]
BANK_BG = {
    'lender_kind': 'bank', 'years_label': '2025',
    'institution': {'name': 'Regions Bank', 'city': 'Birmingham', 'state': 'AL', 'established': '1928-01-01', 'insured_since': '1934-01-01', 'cert': 12368, 'rssd': 233031,
                    'bank_class': 'SM', 'bank_class_label': 'State-chartered bank, Federal Reserve member', 'regulator': 'FED', 'regulator_label': 'Federal Reserve',
                    'holding_company': 'REGIONS FINANCIAL CORP', 'total_assets_000s': 161166000, 'total_deposits_000s': 131251000, 'domestic_offices': 1256, 'active': True, 'as_of': '2026-09-30'},
    'history': [{'date': '2021-10-01', 'event': 'Merger', 'other_institution': 'EnerBank USA', 'other_cert': '57293'}],
    'financials': FIN,
    'branches': [{'year': 2025, 'branches': 1250, 'deposits_000s': 132002000, 'lmi_tract_branches': 357, 'lmi_tract_pct': 28.6, 'minority_tract_branches': 416, 'minority_tract_pct': None}],
    'markets': {'rows': [{'market': 'Birmingham-Hoover, AL', 'branches': 54, 'deposit_share_pct': 11.6, 'originations': 1962, 'origination_share_pct': 6.5}]},
    'cra_ratings': [{'exam_date': '2022-04-25', 'agency_name': 'FRS', 'rating_name': 'Satisfactory', 'exam_method_name': 'Large Bank', 'pdf_url': 'https://example.org/a.pdf'}],
    'purpose_mix': [{'label': 'Home purchase', 'originations': 10, 'pct': 50.0}],
    'loan_features': {'available': True, 'has_data': True, 'year': 2025, 'originations': 30269, 'applications': 68710, 'peer_count': 400, 'peer_min_originations': 100,
                      'min_base_for_share': 30, 'min_count_for_percentile': 10, 'lender_type': 'Bank or Affiliate',
                      'features': [{'group': 'Loan type', 'label': 'FHA', 'count': 1303, 'pct': 4.3, 'peer_median_pct': 0, 'percentile': 79, 'base': 30269, 'non_exempt_basis': False},
                                   {'group': 'Loan type', 'label': 'VA', 'count': 1, 'pct': None, 'peer_median_pct': None, 'percentile': None}],
                      'outcomes': [{'label': 'Denial rate', 'count': 26623, 'pct': 43.1, 'peer_median_pct': 8.7, 'percentile': 99}]},
}


def _bg(bg):
    return dict(_node(f"""
      global.window = global; global.DELenderBackground = require('{BG_JS}');
      const E = require('{EXPORT_JS}'); const wb = {{sheets: []}};
      E.backgroundSheets(wb, {json.dumps(bg)});
      console.log(JSON.stringify(wb.sheets.map(s => [s.name, s.aoa])));
    """))


def test_bank_background_sheets_follow_the_page_tables_units_and_labels():
    sh = _bg(BANK_BG)
    assert list(sh) == ['BG-Institution', 'BG-History', 'BG-Financials', 'BG-Branches', 'BG-Markets', 'BG-CRA Ratings', 'BG-Loan Features 2025']
    inst = {r[0]: r[1] for r in sh['BG-Institution'][1:]}
    assert inst['Charter'] == 'State-chartered bank, Federal Reserve member' and inst['Primary federal regulator'] == 'Federal Reserve'
    assert inst['Total assets ($M)'] == _n(161166, '$#,##0') and inst['Status'] == 'Active' and inst['FDIC certificate'] == '12368'
    assert inst['Established'] == _n(10228, 'mmm d, yyyy')
    assert not any(k in json.dumps(sh) for k in ('_000s', 'bank_class', 'chartering_agency', 'True', 'False'))
    assert sh['BG-History'][0] == ['Date', 'Event', 'Detail'] and sh['BG-History'][1][2] == 'EnerBank USA (FDIC cert 57293)'
    fin = {r[0]: r[1:] for r in sh['BG-Financials'] if len(r) > 1 and isinstance(r[0], str)}
    assert fin['Total assets ($M)'] == [_n(161166, '$#,##0')]
    assert fin['Commercial real estate to total risk-based capital'][0]['z'].startswith('[>=300]')
    assert any('2006 interagency guidance' in str(r[0]) and 'screen for closer supervisory review' in str(r[0]) for r in sh['BG-Financials'] if r)
    br = sh['BG-Branches']
    assert br[0] == ['Year (as of June 30)', 'Branches', 'Deposits ($M)', 'In LMI tracts', 'Share in LMI tracts', 'In majority-minority tracts', 'Share in majority-minority tracts']
    assert br[1][2] == _n(132002, '$#,##0') and br[1][6] is None                                   # suppressed share is empty
    assert sh['BG-Markets'][0] == ['Market', 'Branches', 'Share of deposits', 'HMDA originations', 'Share of originations']
    cra = sh['BG-CRA Ratings']
    assert cra[0] == ['Exam date', 'Regulator', 'Overall rating', 'Exam type', 'Performance evaluation'] and cra[1][4]['l']['Target'] == 'https://example.org/a.pdf'


def test_loan_features_sheet_matches_page_table_g():
    rows = _bg(BANK_BG)['BG-Loan Features 2025']
    assert rows[0] == ['Measure', 'Count', 'Share', 'Median, bank or affiliate lenders', 'Percentile']
    labels = [r[0] for r in rows if r]
    assert labels[1:6] == ['Loan purpose (share of originations)', 'Home purchase', 'Loan type (share of originations)', 'FHA', 'VA']
    assert 'Application outcomes' in labels and 'Denial rate' in labels
    fha = [r for r in rows if r and r[0] == 'FHA'][0]
    assert fha[1:] == [_n(1303, '#,##0'), _n(4.3, '0.0"%"'), _n(0, '0.0"%"'), _n(79, '0')]
    va = [r for r in rows if r and r[0] == 'VA'][0]
    assert va[2] is None and va[3] is None and va[4] is None          # the page hides what the server suppressed
    assert not any(k in json.dumps(rows) for k in ('non_exempt_basis', 'base'))
    assert str(rows[-1][0]).startswith('Source: HMDA 2025')


def _notes(metadata, report):
    rows = _node(f"""
      global.window = global; const E = require('{EXPORT_JS}');
      console.log(JSON.stringify(E.notesRows({json.dumps(metadata)}, {json.dumps(report)}, 'now')));
    """)
    return {r[0]: r[1] for r in rows if len(r) > 1}


def test_notes_spell_out_filters_rssd_and_name_only_the_sources_used():
    md = {'lender': {'name': 'X', 'rssd': '0000233031', 'type_name': 'Bank or Affiliate'},
          'hmda_filters': {'action_taken': [1], 'occupancy_type': [1], 'loan_type': [1, 2, 3, 4], 'loan_purpose': ['purchase']}}
    bank = _notes(md, {'years': [2025], 'lender_background': {'lender_kind': 'bank'}})
    assert bank['action taken:'] == 'Originations' and bank['occupancy type:'] == 'Owner-occupied' and bank['loan type:'] == 'Conventional, FHA, VA, USDA'
    assert bank['RSSD:'] == '233031'
    assert 'FDIC BankFind' in bank['Lender Background:'] and 'NCUA' not in bank['Lender Background:'] and 'including assets' in bank['Lender Information:']
    cu = _notes(dict(md, lender={'name': 'X', 'type_name': 'Credit Union'}), {'years': [2025], 'lender_background': {'lender_kind': 'credit_union'}})
    assert 'NCUA' in cu['Lender Background:'] and 'FDIC' not in cu['Lender Background:']
    mc = _notes(dict(md, lender={'name': 'X', 'type_name': 'Mortgage Company'}), {'years': [2025], 'lender_background': {'lender_kind': 'mortgage_company'}})
    assert mc['Lender Background:'].startswith('HMDA loan features only') and 'assets' not in mc['Lender Information:']
    unmatched = _notes(dict(md, lender={'name': 'X', 'type_name': 'Credit Union'}), {'years': [2025], 'lender_background': {'lender_kind': 'credit_union_no_match'}})
    assert unmatched['Lender Background:'].startswith('HMDA loan features only')


def test_download_button_is_disabled_while_preparing_ignores_a_second_click_and_names_the_file_cleanly():
    out = _node(f"""
      global.window = global; const E = require('{EXPORT_JS}');
      const btn = {{disabled: false, textContent: 'Download Excel', setAttribute() {{}}}}, st = {{hidden: true, textContent: '', classList: {{toggle() {{}}}}}};
      global.document = {{getElementById: (id) => id === 'deExportXlsx' ? btn : st}};
      const files = [], seen = [];
      window.XLSX = {{utils: {{book_new: () => ({{}}), aoa_to_sheet: (a) => ({{a}}), book_append_sheet() {{}}}}, writeFile: (wb, name) => files.push(name)}};
      let fail = false, calls = 0;
      global.fetch = () => {{ calls++; return Promise.resolve({{ok: !fail, json: () => Promise.resolve(fail ? {{error: 'boom'}} : {{success: true, report_data: {{years: [2021, 2025], data_type: 'originations', section2: {{by_purpose: {{}}}}, loan_purpose_over_time: [], loan_amount_purpose_over_time: []}}, all_metros_data: [], peer_data: []}})}}); }};
      const md = {{lender: {{lei: 'X'.repeat(20), name: "STATE EMPLOYEES' CU"}}, years: [2021, 2025]}};
      E.exportExcel({{years: [2021, 2025]}}, md, 'j'); seen.push([btn.disabled, btn.textContent, st.textContent]);
      E.exportExcel({{years: [2021, 2025]}}, md, 'j');
      setTimeout(() => {{
        seen.push([btn.disabled, btn.textContent, st.textContent]);
        fail = true; E.exportExcel({{years: [2021, 2025]}}, md, 'j');
        setTimeout(() => {{ console.log(JSON.stringify({{seen, files, calls, after: [btn.disabled, btn.textContent, st.textContent]}})); }}, 30);
      }}, 30);
    """)
    assert out['seen'][0] == [True, 'Preparing…', 'Preparing the Excel file…']
    assert out['seen'][1][:2] == [False, 'Download Excel']
    assert out['calls'] == 2 and len(out['files']) == 1                       # the second click did nothing
    assert out['files'][0].startswith('Lender_Analysis_STATE_EMPLOYEES_CU_2021-2025_') and '__' not in out['files'][0]
    assert out['after'][0] is False and out['after'][1] == 'Download Excel' and 'could not be created' in out['after'][2]


def test_notes_describe_the_selected_geography_and_peers_by_purpose():
    rows = _node(f"""
      global.window = global;
      const E = require({json.dumps(EXPORT_JS)});
      console.log(JSON.stringify(E.notesRows({{lender: {{name: 'X'}}, hmda_filters: {{}}, peer_selection_method: 'm'}},
        {{years: [2025], section1_scope: {{loan_purpose: 'selected', loan_amounts: 'selected', all_metros: 'selected'}}}}, 'now')));""")
    text = {r[0]: r[1] for r in rows if len(r) > 1}
    flat = json.dumps(rows)
    assert 'All Metros' not in flat and 'S1-Metros' in flat
    assert 'Top Metros Table:' not in text and 'not limited to the selected geography' not in flat
    assert 'chosen separately for each loan purpose' in text['Volume-Based Peer Selection:'] and '50% and 200%' in text['Volume-Based Peer Selection:']
    assert 'cover the selected geography only' in text['Section 1 Scope:'] and 'describe the lender as a whole' in text['Section 1 Scope:']
    assert 'no combined sheets' in text['Loan Purpose Sheets:'].lower() or 'There are no combined sheets' in text['Loan Purpose Sheets:']
    assert text['Lending Sheets Cover:'].startswith('The selected geography only')
