"""Codex round two fixes for BizSight (2026-12-12): Raw Data dollars, lender
30-loan rule, wording, Excel share formats, no-data summary shares, list input."""
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[3]
BS = ROOT / 'justdata' / 'apps' / 'bizsight'
JS = ROOT / 'justdata' / 'shared' / 'web' / 'static' / 'js' / 'bizsight' / 'bs_report.js'


def _read(path):
    return Path(path).read_text(encoding='utf-8')


# ---- A: Raw Data in whole dollars -------------------------------------------

def test_raw_data_sheet_holds_whole_dollars(tmp_path):
    from justdata.apps.bizsight.excel_export import save_bizsight_excel_report
    raw = pd.DataFrame([{'year': 2024, 'lender_name': 'A Bank', 'num_under_100k': 7, 'loan_count': 7,
                         'amt_under_100k': 12.5, 'loan_amount': 12.5, 'low_income_amount': 3.0}])
    out = tmp_path / 'b.xlsx'
    save_bizsight_excel_report({'report_data': {'aggregate_data': raw}}, str(out), {'years': [2024]})
    ws = load_workbook(out)['Raw Data']
    head = [c.value for c in ws[1]]
    row = {h: ws.cell(row=2, column=i + 1).value for i, h in enumerate(head)}
    assert row['amt_under_100k'] == 12500 and row['loan_amount'] == 12500 and row['low_income_amount'] == 3000
    assert row['num_under_100k'] == 7 and row['loan_count'] == 7 and row['year'] == 2024
    assert raw.loc[0, 'amt_under_100k'] == 12.5   # the in-memory frame stays in thousands


# ---- B: each ranked lender carries its own count ------------------------------

def _lenders():
    return [{'Lender Name': 'Big Bank', 'Num Total': 500, 'Amt Total': 90_000_000},
            {'Lender Name': 'Tiny Bank', 'Num Total': 12, 'Amt Total': 80_000_000},
            {'Lender Name': 'Mid Bank', 'Num Total': 300, 'Amt Total': 10_000_000}]


def test_rank_facts_default_keeps_one_n_for_every_fact():
    from justdata.shared.analysis.narrative.facts import FactSet, rank_facts
    fs = FactSet('x', 'Place', [2024])
    rank_facts(fs, 'bank', [('A', 5, '5'), ('B', 4, '4')], 'branches', 2024, 'Branches', n=400)
    assert [f.n for f in fs.facts] == [400, 400]


def test_rank_facts_with_counts_gives_each_entity_its_own_n():
    from justdata.shared.analysis.narrative.facts import FactSet, rank_facts
    fs = FactSet('x', 'Place', [2024])
    rank_facts(fs, 'lender', [('A', 5, '5'), ('B', 4, '4')], 'count', 2024, 'Loans', n=400, counts=[400, 12])
    assert [f.n for f in fs.facts] == [400, 12] and [f.small for f in fs.facts] == [False, True]


def test_lender_ranking_with_a_small_lender_is_not_stated():
    from justdata.apps.bizsight.ai_analysis import build_facts
    from justdata.shared.analysis.narrative.claims import rank_claims
    result = {'county_summary_table': [{'Variable': 'Total Loans', '2024': 5000}],
              'top_lenders_table': _lenders()}
    fs = build_facts(result, 'Cook County, Illinois', 'Illinois', [2024])
    by_amount = [fs.get(f'lender.amount.{i}') for i in range(1, 4)]
    assert by_amount[1].entity == 'Tiny Bank' and by_amount[1].n == 12 and by_amount[1].small
    assert fs.get('lender.count.1').n == 500
    assert rank_claims('lender_amount', by_amount, 2024, '', '', 'reported', 'reported the most', amount=True) == []
    # A ranking of lenders that all have 30 or more loans is still stated.
    ok = [dict(r, **{'Num Total': 100}) for r in _lenders()]
    fs = build_facts(dict(result, top_lenders_table=ok), 'Cook County, Illinois', 'Illinois', [2024])
    assert rank_claims('lender_amount', [fs.get(f'lender.amount.{i}') for i in range(1, 4)], 2024, '', '',
                       'reported', 'reported the most', amount=True)


# ---- C, D, E, F, G, H: wording ------------------------------------------------

def test_revenue_boundary_is_one_million_or_less_everywhere():
    methods = _read(BS / 'templates/partials/bizsight_methods.html')
    pdf = _read(BS / 'pdf_report.py')
    excel = _read(BS / 'excel_export.py')
    assert 'gross annual revenue of $1 million or less' in methods
    assert 'less than $1 million' not in methods and 'revenues under $1 million' not in methods
    assert 'revenues of less than $1 million' not in pdf and 'revenues under $1 million' not in pdf
    assert 'of $1 million or less. This helps' in pdf
    assert 'Small business loans under $1,000,000' not in excel
    assert 'gross annual revenue of $1 million or less' in excel
    assert 'revenues under $1 million' not in _read(JS)


def test_amfi_source_is_named_in_every_output():
    for path in ('templates/partials/bizsight_methods.html', 'pdf_report.py', 'excel_export.py', 'pptx_slides.py'):
        text = _read(BS / path)
        assert 'All figures come from' not in text, path
        assert 'FFIEC census tract file' in text and 'CBSA crosswalk' in text, path


def test_originated_or_purchased_wording():
    js, pdf = _read(JS), _read(BS / 'pdf_report.py')
    assert 'loans originated in ' not in js and 'loans originated or purchased in ' in js
    assert 'loan origination amounts' not in pdf and 'originated or purchased' in pdf
    assert 'originated in' not in _read(BS / 'templates/partials/bizsight_report_template.html')


def test_hhi_bands_use_unrounded_value_sentence_and_labels():
    sentence = 'The bands use the unrounded HHI, so a value shown as 2,500 can be just above or below the line.'
    for path in ('templates/partials/bizsight_methods.html', 'pdf_report.py', 'excel_export.py'):
        assert sentence in _read(BS / path), path
    assert "'High (above 2,500)'" in _read(JS) and "'High (above 2,500)'" in _read(BS / 'pdf_charts.py')
    assert "'High (2,500)'" not in _read(JS) and "'High (2,500)'" not in _read(BS / 'pdf_charts.py')


def test_excel_top_lenders_note_says_every_lender_is_listed(tmp_path):
    from justdata.apps.bizsight.excel_export import save_bizsight_excel_report
    out = tmp_path / 'n.xlsx'
    save_bizsight_excel_report({'top_lenders_table': [{'Lender Name': 'A', 'Num Total': 40}]}, str(out), {'years': [2024]})
    ws = load_workbook(out)['Methods & Definitions']
    text = ' '.join(str(c.value) for r in ws.iter_rows() for c in r if c.value)
    assert 'takes its own top ten' not in text
    assert 'lists every lender, ranked independently by number of loans or by dollar amount' in text
    assert 'hold counts or dollars' in text


def test_income_code_formats_are_four():
    html = _read(BS / 'templates/partials/bizsight_methods.html')
    assert 'four different encoding formats' in html and 'all four formats' in html
    assert 'three different encoding' not in html and 'all three formats' not in html


# ---- I: percent format on share cells ------------------------------------------

def test_excel_share_cells_have_a_percent_format(tmp_path):
    from justdata.apps.bizsight.excel_export import SHARE_FORMAT, save_bizsight_excel_report
    county = [{'Variable': 'Total Loans', '2024': 80}, {'Variable': 'Loans under $100K (% of Total)', '2024': 37.5}]
    lenders = [{'Lender Name': 'A', 'Num Total': 40, 'Low Income %': 12.5, 'Amt Total': 1000, 'Low Income Amt %': 20.0}]
    out = tmp_path / 's.xlsx'
    save_bizsight_excel_report({'county_summary_table': county, 'top_lenders_table': lenders}, str(out), {'years': [2024]})
    wb = load_workbook(out)
    ws = wb['County Summary - Number']
    share = next(r for r in ws.iter_rows(min_row=2) if '%' in str(r[0].value))
    assert share[1].value == 37.5 and share[1].number_format == SHARE_FORMAT
    count = next(r for r in ws.iter_rows(min_row=2) if r[0].value == 'Total Loans')
    assert count[1].number_format == '#,##0'
    lws = wb['Top Lenders - Number (2024)']
    head = [c.value for c in lws[1]]
    assert lws.cell(row=2, column=head.index('Low Income %') + 1).number_format == SHARE_FORMAT
    assert lws.cell(row=2, column=head.index('Num Total') + 1).number_format == '#,##0'
    aws = wb['Top Lenders - Amount (2024)']
    ahead = [c.value for c in aws[1]]
    assert aws.cell(row=2, column=ahead.index('Low Income Amt %') + 1).number_format == SHARE_FORMAT


# ---- J: undefined summary shares are None ----------------------------------------

def test_summary_shares_are_none_when_nothing_is_classified(monkeypatch):
    import justdata.apps.bizsight.core as core
    from justdata.apps.bizsight.config import BizSightConfig
    years = [int(y) for y in BizSightConfig.SB_YEARS]
    rows = [{'geoid5': '17031', 'year': y, 'lender_name': 'A Bank', 'num_under_100k': 40, 'num_100k_250k': 0,
             'num_250k_1m': 0, 'total_loans': 40, 'loan_count': 40, 'amt_under_100k': 400.0, 'amt_100k_250k': 0.0,
             'amt_250k_1m': 0.0, 'loan_amount': 400.0, 'lmi_tract_loans': 0, 'low_income_loans': 0,
             'moderate_income_loans': 0, 'midu_income_loans': 0, 'lmi_tract_amount': 0.0, 'low_income_amount': 0.0,
             'moderate_income_amount': 0.0, 'midu_income_amount': 0.0, 'tract_geoid': '17031000100',
             'tract_minority_population_percent': 10.0, 'tract_to_msa_income_percentage': 90.0,
             'tract_median_income': 60000, 'tract_population': 4000, 'tract_white_percent': 60.0,
             'tract_black_percent': 20.0, 'tract_hispanic_percent': 10.0, 'tract_asian_percent': 5.0,
             'tract_other_race_percent': 5.0, 'income_category': 'Unknown', 'is_lmi_tract': False}
            for y in years]

    class Q:
        def __init__(self, df): self.df = df
        def to_dataframe(self): return self.df.copy()

    class Client:
        client, project_id = None, 'p'
        def get_aggregate_data_with_census(self, *a, **k): return Q(pd.DataFrame(rows))
        def get_county_summary_stats(self, *a, **k): return Q(pd.DataFrame(rows))
        def __getattr__(self, name):
            return lambda *a, **k: Q(pd.DataFrame())

    monkeypatch.setattr(core, 'BigQueryClient', Client)
    monkeypatch.setattr(core, 'start_lmi_info', lambda *a, **k: None)
    out = core.run_analysis({'name': 'Cook County, Illinois', 'geoid5': '17031', 'state_name': 'Illinois'},
                            ','.join(map(str, years)), defer_narratives=True)
    assert out.get('success'), out
    s = out['summary_table']
    for key in [k for k in s if k.startswith('pct_')]:
        assert s[key] is None or s[key] != s[key] or key == 'pct_amount_sb_under_1m', key
    assert s['pct_loans_to_lmi_tracts'] is None and s['pct_amount_low_income'] is None


# ---- K: a list of counties is refused before the job starts -------------------------

def test_list_of_counties_gets_a_400(monkeypatch):
    from justdata.main.app import create_app
    import justdata.apps.bizsight.blueprint as bp
    started = []
    monkeypatch.setattr(bp, 'run_in_background', lambda work, **kw: started.append(1))
    monkeypatch.setattr(bp, 'lookup_cached_analysis', lambda *a, **k: None)
    app = create_app()
    app.config['TESTING'] = True
    client = app.test_client()
    with client.session_transaction() as s:
        s['user_type'] = 'staff'
        s['firebase_user'] = {'uid': 't', 'email': 't@example.org', 'email_verified': True}
    resp = client.post('/bizsight/analyze', json={'county_data': [
        {'name': 'Cook County, Illinois', 'geoid5': '17031'}, {'name': 'Lake County, Illinois', 'geoid5': '17097'}]})
    assert resp.status_code == 400 and 'one county at a time' in resp.get_json()['error']
    assert started == []


def test_parse_web_parameters_rejects_a_list():
    from justdata.apps.bizsight.core import parse_web_parameters
    with pytest.raises(ValueError):
        parse_web_parameters([{'geoid5': '17031'}], '2024')


def test_county_summary_keeps_the_loans_and_dollars_behind_each_share():
    """Hover on the page and the numbers sheets in Excel (Jay, 2026-12-13): counts in the table's own labels,
    amounts in whole dollars like the table."""
    import pandas as pd
    from justdata.apps.bizsight.report_builder import create_county_summary_table
    df = pd.DataFrame([{'year': 2024, 'geoid5': '24031', 'num_under_100k': 60, 'num_100k_250k': 30, 'num_250k_1m': 10,
                        'amt_under_100k': 2000.0, 'amt_100k_250k': 5000.0, 'amt_250k_1m': 8000.0,
                        'numsb_under_1m': 70, 'amtsb_under_1m': 9000.0,
                        'low_income_loans': 4, 'moderate_income_loans': 6, 'upper_income_loans': 90,
                        'low_income_amount': 100.0, 'moderate_income_amount': 200.0, 'upper_income_amount': 14700.0}])
    table = create_county_summary_table(df, [2024])
    rows = {r['Variable']: r for r in table.attrs['loan_counts']}
    assert rows['Loans Under $100K (% of Total)']['2024'] == 60
    assert rows['Loans to Businesses Under $1M Revenue (% of Total)']['2024'] == 70
    assert rows['Loans to LMI Tracts (% of Classified Loans)']['2024'] == 10      # low 4 + moderate 6
    assert rows['Amount Under $100K (% of Total)']['2024'] == 2_000_000          # thousands to whole dollars
    assert rows['Amount to LMI Tracts (% of Classified Amount)']['2024'] == 300_000
    shares = table.set_index('Variable')
    assert round(shares.loc['Loans Under $100K (% of Total)', '2024'], 1) == 60.0


def test_excel_county_summary_has_the_loans_and_dollars_in_a_block_under_each_table(tmp_path):
    """Jay, 2026-12-13: the numbers behind the shares sit under the percentage table on the same sheet."""
    from justdata.apps.bizsight.excel_export import DOLLAR_FORMAT, save_bizsight_excel_report
    county = [{'Variable': 'Total Loans', '2024': 100},
              {'Variable': 'Loans Under $100K (% of Total)', '2024': 60.0},
              {'Variable': 'Total loan amount', '2024': 15_000_000},
              {'Variable': 'Amount Under $100K (% of Total)', '2024': 20.0}]
    counts = [{'Variable': 'Loans Under $100K (% of Total)', '2024': 60},
              {'Variable': 'Amount Under $100K (% of Total)', '2024': 3_000_000}]
    out = tmp_path / 'b.xlsx'
    save_bizsight_excel_report({'county_summary_table': county, 'county_summary_counts': counts}, str(out), {'years': [2024]})
    wb = load_workbook(out)
    assert not [n for n in wb.sheetnames if n.endswith('(n)')]                   # no sheets of their own
    loans = wb['County Summary - Number']
    assert loans.cell(row=1, column=1).value == 'Variable'
    assert loans.cell(row=5, column=1).value == 'Number of loans behind each share'    # two rows of table, then a gap
    assert loans.cell(row=6, column=1).value == 'Variable'
    assert [loans.cell(row=r, column=1).value for r in (7, 8)] == ['Total Loans', 'Loans Under $100K']
    assert loans.cell(row=8, column=2).value == 60 and loans.cell(row=8, column=2).number_format == '#,##0'
    dollars = wb['County Summary - Amount']
    assert dollars.cell(row=5, column=1).value == 'Dollars behind each share'
    assert dollars.cell(row=8, column=2).value == 3_000_000 and dollars.cell(row=8, column=2).number_format == DOLLAR_FORMAT


def test_lender_rows_keep_the_loans_and_dollars_behind_the_income_shares(tmp_path):
    import pandas as pd
    from justdata.apps.bizsight.report_builder import create_top_lenders_table
    from justdata.apps.bizsight.excel_export import DOLLAR_FORMAT, save_bizsight_excel_report
    df = pd.DataFrame([{'year': 2024, 'lender_name': 'BANK A', 'num_under_100k': 80, 'num_100k_250k': 15, 'num_250k_1m': 5,
                        'amt_under_100k': 4000.0, 'amt_100k_250k': 3000.0, 'amt_250k_1m': 3000.0,
                        'numsb_under_1m': 90, 'amtsb_under_1m': 9000.0,
                        'low_income_loans': 10, 'moderate_income_loans': 20, 'midu_income_loans': 70,
                        'low_income_amount': 500.0, 'moderate_income_amount': 1500.0, 'midu_income_amount': 8000.0}])
    table = create_top_lenders_table(df, 2024)
    row = table.iloc[0]
    assert row['_n:Low Income %'] == 10 and row['_n:Middle or Upper Income %'] == 70
    assert row['_n:Low Income Amt %'] == 500_000 and row['_n:Moderate Income Amt %'] == 1_500_000   # whole dollars
    out = tmp_path / 'l.xlsx'
    save_bizsight_excel_report({'top_lenders_table': table.to_dict('records')}, str(out), {'years': [2024]})
    wb = load_workbook(out)
    ws = wb['Top Lenders - Number (2024)']
    title_row = next(r for r in range(1, 12) if ws.cell(row=r, column=1).value == 'Number of loans behind each share')
    assert [c.value for c in ws[title_row + 1]][:3] == ['Lender Name', 'Low Income (loans)', 'Moderate Income (loans)']
    assert [ws.cell(row=title_row + 2, column=c).value for c in (2, 3)] == [10, 20]
    amounts = wb['Top Lenders - Amount (2024)']
    t2 = next(r for r in range(1, 12) if amounts.cell(row=r, column=1).value == 'Dollars behind each share')
    assert amounts.cell(row=t2 + 2, column=3).value == 500_000 and amounts.cell(row=t2 + 2, column=3).number_format == DOLLAR_FORMAT
