"""Excel sheets read label first, years oldest to newest, then Change and Population
Share, whatever order the stored rows arrive in (Jay Richardson, 2026-12-12).

A stored report keeps its table rows as JSON maps whose keys come back in alphabetical
order, so the real writers are fed rows with alphabetical keys and with reversed keys.
The audit from the Codex test deck (tests/shared/helpers/excel_layout_audit.py) runs on
every table sheet, and year cells must be plain years (2021, not 2,021.00).
"""

import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

from justdata.shared.utils import race_disclosure as rd
from justdata.shared.utils.excel_columns import YEARS, column_order, fix_year_cells, order_columns
from tests.shared.helpers.excel_layout_audit import audit_sheet

ROOT = Path(__file__).resolve().parents[2]
LENDSIGHT_YEARS = [2021, 2022, 2023, 2024, 2025]
NOT_TABLES = ('Methods', 'Notes', 'Raw Data', 'Contents')


def _arrival(rows, how):
    """Rows whose keys come in alphabetical order (a stored report) or in reverse."""
    out = []
    for r in rows:
        keys = sorted(r) if how == 'alpha' else sorted(r, reverse=True)
        out.append({k: r[k] for k in keys})
    return out


ORDERS = pytest.mark.parametrize('how', ['alpha', 'reverse'])


def _header(ws, row=1):
    return [c.value for c in ws[row] if c.value is not None]


def _sheet(wb, prefix):
    return wb[[n for n in wb.sheetnames if n.startswith(prefix)][0]]


def _audit_all(wb):
    found = {}
    for ws in wb.worksheets:
        if ws.title.startswith(NOT_TABLES):
            continue
        flags = audit_sheet(ws)
        if flags:
            found[ws.title] = flags
    return found


def _years_asc(header):
    ys = [h for h in header if str(h).isdigit() and len(str(h)) == 4]
    assert ys == sorted(ys, key=int), header
    return ys


# ---- the helper -------------------------------------------------------------------------------

def test_column_order_puts_label_first_years_ascending_then_change_then_share():
    cols = ['2023', '2021', 'Population Share (%)', 'Change', 'Metric', '2022']
    assert column_order(cols) == ['Metric', '2021', '2022', '2023', 'Change', 'Population Share (%)']
    assert column_order(reversed(cols)) == ['Metric', '2021', '2022', '2023', 'Change', 'Population Share (%)']


def test_column_order_keeps_a_preferred_order_and_unknown_columns_after_it():
    cols = ['Zeta', 'Total Loans', 'Lender Type', 'Lender Name', 'Black (%)', 'Hispanic (%)']
    got = column_order(cols, ('Lender Name',), ['Lender Type', 'Total Loans', 'Hispanic (%)', 'Black (%)'])
    assert got == ['Lender Name', 'Lender Type', 'Total Loans', 'Hispanic (%)', 'Black (%)', 'Zeta']


def test_order_columns_keeps_the_text_number_formats():
    from justdata.shared.utils.no_data import text_numbers_to_numbers
    df = text_numbers_to_numbers(pd.DataFrame({'2022': ['5.0%'], 'Metric': ['x'], '2021': ['4.0%']}))
    out = order_columns(df, ('Metric',))
    assert list(out.columns) == ['Metric', '2021', '2022'] and out.attrs['number_formats'] == df.attrs['number_formats']


# ---- LendSight --------------------------------------------------------------------------------

def _year_table(first_label='Total Loans', pop=True, change='Change'):
    rows = [
        {'Metric': first_label, **{str(y): f'{1000 + i}' for i, y in enumerate(LENDSIGHT_YEARS)}, change: '-27.6%'},
        {'Metric': 'Low to Moderate Income Borrowers', **{str(y): f'{20 + i}.0%' for i, y in enumerate(LENDSIGHT_YEARS)},
         change: '+1.5pp'},
    ]
    if pop:
        rows[0]['Population Share (%)'] = ''
        rows[1]['Population Share (%)'] = '40.0%'
    return rows


def _lenders():
    out = []
    for i in range(3):
        out.append({'Lender Name': f'LENDER {i}', 'Lender Type': 'Bank or Affiliate', 'Total Loans': f'{1200 - i}',
                    'Hispanic (%)': '10.0', 'Black (%)': '11.0', 'White (%)': '52.0', 'Asian (%)': '5.0',
                    'Multi-Racial (%)': '1.0', 'LMIB (%)': '30.0', 'LMICT (%)': '20.0', 'MMCT (%)': '25.0'})
    return out


def _race_rows():
    df = pd.DataFrame([{'year': y, 'lender_name': 'A', 'total_originations': 1000, 'loans_with_demographic_data': 912,
                        'white_originations': 500, 'hispanic_originations': 200, 'black_originations': 100,
                        'asian_originations': 50, 'native_american_originations': 5, 'hopi_originations': 3,
                        'multi_racial_originations': 7} for y in LENDSIGHT_YEARS])
    return rd.year_rows(df, LENDSIGHT_YEARS)


def _lendsight_wb(tmp_path, how):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    report = {
        'demographic_overview': pd.DataFrame(_arrival(_year_table(), how)),
        'income_borrowers': pd.DataFrame(_arrival(_year_table(), how)),
        'income_tracts': pd.DataFrame(_arrival(_year_table(), how)),
        'minority_tracts': pd.DataFrame(_arrival(_year_table(), how)),
        'top_lenders_detailed': pd.DataFrame(_arrival(_lenders(), how)),
        'race_disclosure': rd.disclosure(_race_rows()),
    }
    out = tmp_path / f'ls_{how}.xlsx'
    save_mortgage_excel_report(report, str(out), {'years': LENDSIGHT_YEARS, 'counties': ['Hamilton County, Ohio']})
    return load_workbook(out)


WEB_YEAR_TABLE = ['Metric', '2021', '2022', '2023', '2024', '2025', 'Change', 'Population Share (%)']
# The web table (ls_tables.js): name, type, total, race groups, then LMIB, LMICT and MMCT.
WEB_LENDERS = ['Lender Name', 'Lender Type', 'Total Loans', 'Hispanic (%)', 'Black (%)', 'White (%)', 'Asian (%)',
               'Multi-Racial (%)', 'LMIB (%)', 'LMICT (%)', 'MMCT (%)']


@ORDERS
def test_lendsight_year_tables_read_metric_years_change_share(tmp_path, how):
    wb = _lendsight_wb(tmp_path, how)
    for prefix in ('Section 2a', 'Section 2b', 'Section 2c'):
        header = _header(_sheet(wb, prefix))
        assert header == WEB_YEAR_TABLE, (prefix, header)
        _years_asc(header)
    s1 = _header(_sheet(wb, 'Section 1 - '))
    assert s1[0] == 'Metric' and s1[1:6] == [str(y) for y in LENDSIGHT_YEARS]


@ORDERS
def test_lendsight_top_lenders_read_name_type_total_then_the_web_order(tmp_path, how):
    wb = _lendsight_wb(tmp_path, how)
    ws = _sheet(wb, 'Section 4')
    assert _header(ws) == WEB_LENDERS
    assert [c.value for c in ws[2]][:3] == ['LENDER 0', 'Bank or Affiliate', 1200]
    # Counts have separators; shares keep their format.
    assert ws['C2'].number_format == '#,##0'


@ORDERS
def test_lendsight_no_race_year_cells_are_plain_years(tmp_path, how):
    wb = _lendsight_wb(tmp_path, how)
    ws = _sheet(wb, 'Section 1b')
    years = [ws.cell(row=r, column=1) for r in range(2, 7)]
    assert [c.value for c in years] == LENDSIGHT_YEARS
    assert {c.number_format for c in years} <= {'General', '0'}
    assert ws['B2'].number_format == '#,##0' and ws['E2'].number_format == '0.0"%"'


@ORDERS
def test_lendsight_workbook_passes_the_layout_audit(tmp_path, how):
    assert _audit_all(_lendsight_wb(tmp_path, how)) == {}


def test_lendsight_year_column_in_raw_data_is_a_plain_year(tmp_path):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    raw = pd.DataFrame([{'year': 2025, 'lender_name': 'A', 'total_originations': 3}])
    out = tmp_path / 'raw.xlsx'
    save_mortgage_excel_report({'raw_data': raw}, str(out), {'years': [2025], 'counties': ['X County, Ohio']})
    ws = load_workbook(out)['Raw Data']
    assert ws['A2'].value == 2025 and ws['A2'].number_format in ('General', '0')


# ---- BizSight ---------------------------------------------------------------------------------

def _bizsight_wb(tmp_path, how):
    from justdata.apps.bizsight.excel_export import save_bizsight_excel_report
    years = ['2021', '2022', '2023', '2024', '2025']
    county = [{'Variable': 'Total Loans', **{y: 35000 + i for i, y in enumerate(years)}},
              {'Variable': 'Loans Under $100K (% of Total)', **{y: 93.1 + i for i, y in enumerate(years)}},
              {'Variable': 'Total loan amount', **{y: 1_224_732_000 - i for i, y in enumerate(years)}},
              {'Variable': 'Amount Under $100K (% of Total)', **{y: 39.9 + i for i, y in enumerate(years)}}]
    lenders = [{'Lender Name': 'A BANK', 'Num Total': 10042, 'Num Under 100K': 9904, 'Num 100K 250K': 121,
                'Num 250K 1M': 17, 'Numsb Under 1M': 2118, 'Low Income %': 3.8, 'Moderate Income %': 16.5,
                'Middle or Upper Income %': 79.6, 'Amt Total': 150397000, 'Amt Under 100K': 126770000,
                'Amt 100K 250K': 17441000, 'Amt 250K 1M': 6186000, 'Amtsb Under 1M %': 15.1,
                'Low Income Amt %': 3.9, 'Moderate Income Amt %': 13.2, 'Middle or Upper Income Amt %': 82.9}]
    hhi = [{'year': 2021, 'hhi_value': 684.49, 'concentration_level': 'Low', 'state_name': 'Maryland',
            'state_hhi_value': 551.35}]
    out = tmp_path / f'bz_{how}.xlsx'
    save_bizsight_excel_report({'county_summary_table': _arrival(county, how), 'top_lenders_table': _arrival(lenders, how),
                                'hhi_by_year': _arrival(hhi, how)}, str(out),
                               {'county_name': 'Montgomery County', 'state_name': 'Maryland', 'years': [2021, 2025]})
    return load_workbook(out)


@ORDERS
def test_bizsight_county_summary_puts_the_variable_first(tmp_path, how):
    wb = _bizsight_wb(tmp_path, how)
    for name in ('County Summary - Number', 'County Summary - Amount'):
        assert _header(wb[name]) == ['Variable', '2021', '2022', '2023', '2024', '2025'], name
    num = wb['County Summary - Number']
    assert num['B2'].value == 35000 and num['B2'].number_format == '#,##0'
    assert wb['County Summary - Amount']['B2'].number_format == '"$"#,##0'


@ORDERS
def test_bizsight_lenders_and_hhi_keep_their_order_and_years_are_plain(tmp_path, how):
    wb = _bizsight_wb(tmp_path, how)
    assert _header(wb['Top Lenders - Number (2025)'])[:3] == ['Lender Name', 'Num Total', 'Num Under 100K']
    assert wb['Top Lenders - Number (2025)']['B2'].number_format == '#,##0'
    hhi = wb['HHI by Year']
    assert _header(hhi)[0] == 'Year' and hhi['A2'].value == 2021 and hhi['A2'].number_format in ('General', '0')
    assert _audit_all(wb) == {}


# ---- BranchSight ------------------------------------------------------------------------------

def _branchsight_wb(tmp_path, how):
    from justdata.shared.reporting.report_builder import save_excel_report
    years = ['2022', '2023', '2024', '2025', '2026']
    summary = [{'Variable': 'Total Branches', **{y: 241 - i for i, y in enumerate(years)}, 'Net Change': -24},
               {'Variable': 'LMI Only Branches', **{y: 4 for y in years}, 'Net Change': 1}]
    banks = [{'Bank Name': 'Truist Bank', 'Total Branches': 27, 'Deposits ($ Millions)': '4,812',
              'LMI Only Branches': '1 (3.7%)', 'MMCT Only Branches': '9 (33.3%)', 'Both LMICT/MMCT Branches': '7 (25.9%)',
              'Net Change': -3, 'Acquired': 0, 'Transferred Out': 0},
             {'Bank Name': 'Bank of America', 'Total Branches': 23, 'Deposits ($ Millions)': '7,010',
              'LMI Only Branches': '0 (0.0%)', 'MMCT Only Branches': '7 (30.4%)', 'Both LMICT/MMCT Branches': '8 (34.8%)',
              'Net Change': -5, 'Acquired': 0, 'Transferred Out': 0}]
    raw = [{'bank_name': 'BANK OF AMERICA', 'branch_name': 'North', 'address': '1 Main St', 'city': 'Silver Spring',
            'county': 'Montgomery', 'county_state': 'Montgomery County, Maryland', 'geoid5': '24031',
            'year': 2026, 'br_lmi': 0, 'br_minority': 0, 'lmict': 0, 'mmct': 0, 'rssd': '480228'}]
    report = {'summary': pd.DataFrame(_arrival(summary, how)), 'by_bank': pd.DataFrame(_arrival(banks, how)),
              'raw_data': pd.DataFrame(_arrival(raw, how)),
              'hhi_by_year': [{'year': 2022, 'hhi_value': 1025.2}]}
    out = tmp_path / f'br_{how}.xlsx'
    save_excel_report(report, str(out), {'years': [2022, 2026], 'counties': ['Montgomery County, Maryland']})
    return load_workbook(out)


@ORDERS
def test_branchsight_yearly_breakdown_variable_first_net_change_last(tmp_path, how):
    wb = _branchsight_wb(tmp_path, how)
    header = _header(_sheet(wb, 'Section 1'))
    assert header == ['Variable', '2022', '2023', '2024', '2025', '2026', 'Net Change']
    assert _sheet(wb, 'Section 1')['B2'].number_format == '#,##0'


@ORDERS
def test_branchsight_banks_read_name_first_in_the_web_order(tmp_path, how):
    wb = _branchsight_wb(tmp_path, how)
    ws = _sheet(wb, 'Section 3')
    # Branch counts and the share of the bank's branches side by side; Acquired and Transferred Out are
    # no longer shown (Jay, 2026-12-13).
    assert _header(ws) == ['Bank Name', 'Total Branches', 'Deposits ($ Millions)',
                           'LMI Only Branches', 'LMI Only Branches (% of bank branches)',
                           'MMCT Only Branches', 'MMCT Only Branches (% of bank branches)',
                           'Both LMICT/MMCT Branches', 'Both LMICT/MMCT Branches (% of bank branches)', 'Net Change']
    assert ws['A2'].value == 'Truist Bank' and ws['C2'].value == 4812 and ws['C2'].number_format == '#,##0'


@ORDERS
def test_branchsight_raw_data_and_workbook_pass_the_audit(tmp_path, how):
    wb = _branchsight_wb(tmp_path, how)
    raw = _header(wb['Raw Data'])
    assert raw[:2] == ['bank_name', 'branch_name'] and raw != sorted(raw)
    assert _audit_all(wb) == {}
    hhi = _sheet(wb, 'Section 4')
    assert hhi['A2'].value == 2022 and hhi['A2'].number_format in ('General', '0')


# ---- DataExplorer lender report (JavaScript) --------------------------------------------------

UNITS_JS = (ROOT / 'justdata' / 'apps' / 'dataexplorer' / 'static' / 'js' / 'de_units.js').as_posix()
EXPORT_JS = (ROOT / 'justdata' / 'apps' / 'dataexplorer' / 'static' / 'js' / 'de_lender_export.js').as_posix()


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_lender_all_metros_sheet_reads_name_then_code_then_the_numbers():
    row = {'All Loans': 1648, 'CBSA Code': '35620', 'CBSA Name': 'New York-Newark', 'Home Equity': 5,
           'Home Purchase': 10038, 'Refinance': 21481}
    peers = {'CBSA Code': '35620', 'CBSA Name': 'New York', 'LEI': 'L1', 'Originations': 4, 'Peer Name': 'P', 'Year': 2024}
    got = _node(f"""
      global.window = global;
      global.XLSX = {{utils: {{aoa_to_sheet: function (a) {{ return {{aoa: a}}; }}}}}};
      const E = require('{EXPORT_JS}');
      const rev = function (o) {{ const r = {{}}; Object.keys(o).reverse().forEach(function (k) {{ r[k] = o[k]; }}); return r; }};
      console.log(JSON.stringify([require('{UNITS_JS}').headerOrder(Object.keys({json.dumps(row)})), require('{UNITS_JS}').headerOrder(Object.keys(rev({json.dumps(row)}))),
        require('{UNITS_JS}').headerOrder(Object.keys({json.dumps(peers)})), E.sheet([{json.dumps(row)}]).aoa, E.sheet([{json.dumps(peers)}]).aoa]));
    """)
    metros = ['CBSA Name', 'CBSA Code', 'All Loans', 'Home Purchase', 'Refinance', 'Home Equity']
    assert got[0] == metros and got[1] == metros
    assert got[2] == ['CBSA Name', 'CBSA Code', 'Peer Name', 'LEI', 'Year', 'Originations']
    assert got[3][0] == metros
    assert got[3][1][0] == 'New York-Newark' and got[3][1][1] == '35620'
    assert got[3][1][2] == {'t': 'n', 'v': 1648, 'z': '#,##0'}     # a count, not 1648.00
    assert got[4][1][4] == 2024                                       # a year stays a plain number


# ---- the shared year-cell fix -----------------------------------------------------------------

def test_fix_year_cells_only_touches_a_year_column():
    from openpyxl import Workbook
    ws = Workbook().active
    ws.append(['Year', 'Loans'])
    ws.append([2021, 1234])
    ws['A2'].number_format = '#,##0.00'
    ws['B2'].number_format = '#,##0'
    fix_year_cells(ws)
    assert ws['A2'].number_format == '0' and ws['B2'].number_format == '#,##0'
    assert YEARS == '<years>'
