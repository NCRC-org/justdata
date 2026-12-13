"""The loans behind each LendSight share table (Jay, 2026-12-13): kept by the builders, stored in the report,
shown on hover, and on sheets of their own in the Excel download."""
import pandas as pd

from justdata.apps.lendsight.report_builder.sections.demographics import create_demographic_overview_table
from justdata.apps.lendsight.report_builder.sections.income_borrowers import create_income_borrowers_table
from justdata.shared.reporting import loan_counts as LC

YEARS = [2024, 2025]


def _rows(year, total, with_race, white, black, hisp, lmib_low, lmib_mod, mid, upper):
    return {'year': year, 'geoid5': '48301', 'total_originations': total, 'loans_with_demographic_data': with_race,
            'white_originations': white, 'black_originations': black, 'hispanic_originations': hisp,
            'asian_originations': 0, 'native_american_originations': 0, 'hopi_originations': 0, 'multi_racial_originations': 0,
            'lmib_originations': lmib_low + lmib_mod, 'low_income_borrower_originations': lmib_low,
            'moderate_income_borrower_originations': lmib_mod, 'middle_income_borrower_originations': mid,
            'upper_income_borrower_originations': upper, 'lmict_originations': 0, 'mmct_originations': 0}


def _df():
    return pd.DataFrame([_rows(2024, 100, 80, 50, 20, 10, 10, 15, 35, 40), _rows(2025, 120, 100, 60, 25, 15, 12, 18, 40, 50)])


def test_race_table_keeps_every_group_with_the_base():
    table = create_demographic_overview_table(_df(), YEARS)
    rows = {r['Metric']: r for r in LC.taken(table)}
    assert rows['Total Loans'] == {'Metric': 'Total Loans', '2024': '100', '2025': '120'}
    assert rows['Loans with race and ethnicity data']['2025'] == '100'
    assert rows['White']['2024'] == '50' and rows['Black']['2025'] == '25' and rows['Hispanic']['2025'] == '15'
    assert rows['Asian']['2024'] == '0'              # a group under 1% is still counted for Excel
    assert table.set_index('Metric').loc['White', '2024'] == '62.5%'    # 50 of the 80 loans with race data


def test_borrower_income_counts_match_the_shares():
    table = create_income_borrowers_table(_df(), YEARS)
    rows = {r['Metric']: r for r in LC.taken(table)}
    assert rows['Total Loans']['2024'] == '100' and rows['Loans with reported income']['2024'] == '100'
    assert rows['Low to Moderate Income Borrowers']['2024'] == '25'
    assert table.set_index('Metric').loc['Low to Moderate Income Borrowers', '2024'] == '25.0%'


def test_helper_formats_counts_and_never_shows_a_missing_year_as_zero():
    rows = LC.rows([2024, 2025], {2024: 1234}, [('Group', {2024: 5})])
    assert rows[0] == {'Metric': 'Total Loans', '2024': '1,234', '2025': '—'}
    assert rows[1]['2024'] == '5' and rows[1]['2025'] == '—'
    assert LC.taken(pd.DataFrame()) is None


def test_excel_has_the_loan_counts_in_a_block_under_each_table(tmp_path):
    from openpyxl import load_workbook
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    df = _df()
    borrower = create_income_borrowers_table(df, YEARS)
    race = create_demographic_overview_table(df, YEARS)
    report = {'income_borrowers': borrower, 'demographic_overview': race,
              'loan_counts': {'income_borrowers': LC.taken(borrower), 'demographic_overview': LC.taken(race)}}
    out = tmp_path / 'ls.xlsx'
    save_mortgage_excel_report(report, str(out), metadata={'years': YEARS, 'counties': ['Test County, Texas']})
    wb = load_workbook(out)
    ws = wb['Section 2a - Income Borrowers']
    n = len(borrower)
    assert ws.cell(row=1, column=1).value == 'Metric'                       # the percentage table is still first
    assert ws.cell(row=n + 6, column=1).value == 'Number of loans behind each share'
    head = [c.value for c in ws[n + 7]]
    assert head[0] == 'Metric' and '2024' in [str(h) for h in head]
    block = {ws.cell(row=r, column=1).value: [c.value for c in ws[r]] for r in range(n + 8, n + 8 + 7)}
    assert block['Low to Moderate Income Borrowers'][1] == 25 and block['Total Loans'][1] == 100
    assert ws.cell(row=n + 9, column=2).number_format == '#,##0'            # counts, not read as shares
    assert 'Section 2a - Borrower Inc (n)' not in wb.sheetnames             # no sheet of its own
    race_ws = wb[next(n for n in wb.sheetnames if n.startswith('Section 1 - Demographic'))]
    m = len(race)
    assert race_ws.cell(row=m + 6, column=1).value == 'Number of loans behind each share'
    labels = [race_ws.cell(row=r, column=1).value for r in range(m + 8, m + 16)]
    assert 'Loans with race and ethnicity data' in labels and 'White' in labels


# ---- Top lenders -------------------------------------------------------------------------------------------

def _lender_rows():
    base = _rows(2025, 100, 80, 50, 20, 10, 10, 15, 35, 40)
    base.update({'lender_name': 'LENDER A', 'lender_type': 'Bank', 'lei': 'A' * 20, 'lmict_originations': 30,
                 'mmct_originations': 35, 'hopi_originations': 0})
    other = dict(base, lender_name='LENDER B', lei='B' * 20, total_originations=60, loans_with_demographic_data=60,
                 white_originations=30, black_originations=20, hispanic_originations=10, lmib_originations=20,
                 low_income_borrower_originations=8, moderate_income_borrower_originations=12)
    return pd.DataFrame([base, other])


def test_top_lenders_keep_the_loans_behind_each_share_in_hidden_fields():
    from justdata.apps.lendsight.report_builder.sections.top_lenders import create_top_lenders_detailed_table
    table = create_top_lenders_detailed_table(_lender_rows(), [2025]).set_index('Lender Name')
    a = table.loc['LENDER A']
    assert a['White (%)'] == '62.5' and a['_n:White (%)'] == 50 and a['_race_base'] == 80
    assert a['_n:LMICT (%)'] == 30 and a['_n:MMCT (%)'] == 35


def test_split_hidden_gives_a_clean_table_and_a_counts_table():
    from justdata.apps.lendsight.report_builder.sections.top_lenders import create_top_lenders_detailed_table
    visible, counts = LC.split_hidden(create_top_lenders_detailed_table(_lender_rows(), [2025]))
    assert not [c for c in visible.columns if str(c).startswith('_')]
    assert 'White (loans)' in counts.columns and 'Loans with race and ethnicity data' in counts.columns
    assert list(counts['White (loans)']) == [50, 30] and counts['Lender Name'].tolist() == visible['Lender Name'].tolist()
    assert LC.split_hidden(pd.DataFrame())[1] is None


def test_lender_table_hover_uses_the_hidden_counts_and_never_a_column():
    import json
    import shutil
    import subprocess
    import pytest
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    js = (__import__('pathlib').Path(__file__).parents[3] / 'justdata/shared/web/static/js/lendsight/ls_tables.js').as_posix()
    script = f"""
      const fs = require('fs');
      let captured;
      global.window = {{ AppReport: {{ esc: s => String(s), sortableTable: (t, d, cols) => {{ captured = cols; return {{ render() {{}} }}; }} }} }};
      new Function('window', fs.readFileSync({json.dumps(js)}, 'utf8'))(global.window);
      const data = [{{ 'Lender Name': 'A', 'Lender Type': 'Bank', 'Total Loans': '100', 'White (%)': '62.5', 'LMIB (%)': '\\u2014',
                      '_n:White (%)': 50, '_n:LMIB (%)': 10, '_race_base': 80 }}];
      window.LendSight.tables.lenders({{ tBodies: [{{}}], tHead: {{}} }}, data, {{ expand: null, type: null }});
      const row = data[0];
      console.log(JSON.stringify({{ keys: captured.map(c => c.key), white: captured.find(c => c.key === 'White (%)').peek(row),
                                    dashed: captured.find(c => c.key === 'LMIB (%)').peek(row) }}));
    """
    out = json.loads(subprocess.run([node, '-e', script], capture_output=True, text=True, check=True, encoding='utf-8').stdout)
    assert out['keys'] == ['Lender Name', 'Lender Type', 'Total Loans', 'White (%)', 'LMIB (%)']      # no hidden column
    assert out['white'] == '50' and out['dashed'] == ''


def test_excel_top_lenders_sheet_has_no_hidden_columns_and_a_counts_block(tmp_path):
    from openpyxl import load_workbook
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    from justdata.apps.lendsight.report_builder.sections.top_lenders import create_top_lenders_detailed_table
    lenders = create_top_lenders_detailed_table(_lender_rows(), [2025])
    out = tmp_path / 'tl.xlsx'
    save_mortgage_excel_report({'top_lenders_detailed': lenders}, str(out), metadata={'years': [2025], 'counties': ['Test County, Texas']})
    ws = load_workbook(out)['Section 4 - Top Lenders (2025)']
    header = [c.value for c in ws[1]]
    assert not [h for h in header if str(h).startswith('_')] and 'White (%)' in header
    n = len(lenders)
    assert ws.cell(row=n + 6, column=1).value == 'Number of loans behind each share'
    block_head = [c.value for c in ws[n + 7]]
    assert 'White (loans)' in block_head and 'Loans with race and ethnicity data' in block_head
    row = {h: ws.cell(row=n + 8, column=i + 1).value for i, h in enumerate(block_head)}
    assert row['White (loans)'] == 50 and row['Total Loans'] == 100
    assert ws.cell(row=n + 8, column=block_head.index('White (loans)') + 1).number_format == '#,##0'


def test_borrower_income_population_share_says_who_is_counted():
    """Jay, 2026-12-13: HUD's file counts persons by their household's income band, so the note under the table says
    "the share of people in each income band". Checked against the HUD file's columns (Total Persons and the persons in each band)."""
    import pathlib
    root = pathlib.Path(__file__).parents[3] / 'justdata'
    page = (root / 'apps/lendsight/templates/partials/lendsight_report_template.html').read_text(encoding='utf-8')
    assert 'id="lsIncomeBorrowersPopulation"' in page and '<strong>Population share:</strong> The share of people in each income band.' in page
    assert page.index('id="lsIncomeBorrowersTable"') < page.index('id="lsIncomeBorrowersPopulation"')   # below the table
    assert 'county residents that are in each income bracket' not in page
    assert 'Population share is the share of people in each income band.' in (root / 'apps/lendsight/pdf_report.py').read_text(encoding='utf-8')
    assert 'Population share is the share of people in each income band.' in (root / 'apps/dataexplorer/static/js/de_area_tables.js').read_text(encoding='utf-8')
    src = (root / 'apps/lendsight/hud_processor.py').read_text(encoding='utf-8')
    assert "'Total Persons'" in src and "row['Low Income'] / total_persons" in src
