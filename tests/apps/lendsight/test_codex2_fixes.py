"""Codex audit round two, LendSight fixes (F1 to F14, except F9 and F11).
Each test fails on the code before the fix and passes after."""
import importlib
import re
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

from justdata.shared.utils.no_data import NO_DATA

ROOT = Path(__file__).resolve().parents[3]
LS = ROOT / 'justdata/apps/lendsight'
RACE = ['hispanic', 'black', 'white', 'asian', 'native_american', 'hopi', 'multi_racial']


def text(path):
    return (ROOT / path).read_text(encoding='utf-8')


def loan_rows(spec, lender='FIRST BANK', lei='LEI0000000000000001'):
    """spec: {year: dict(total, demo, <group>=count)} -> one row per year."""
    rows = []
    for year, s in spec.items():
        r = {f'{g}_originations': s.get(g, 0) for g in RACE}
        r.update(year=year, total_originations=s['total'], loans_with_demographic_data=s['demo'],
                 lender_name=lender, lei=lei, lender_type='Bank', geoid5='48301',
                 county_state='Loving County, Texas', lmib_originations=0, lmict_originations=0,
                 mmct_originations=0, total_loan_amount=1000000)
        rows.append(r)
    return pd.DataFrame(rows)


# ---- F1: summary tables are off unless asked for

def test_f1_summary_tables_default_to_false(monkeypatch):
    monkeypatch.delenv('USE_SUMMARY_TABLES', raising=False)
    from justdata.apps.lendsight import config, data_utils
    importlib.reload(config)
    importlib.reload(data_utils)
    assert data_utils.USE_SUMMARY_TABLES is False
    assert config.USE_SUMMARY_TABLES is False
    monkeypatch.setenv('USE_SUMMARY_TABLES', 'true')
    importlib.reload(data_utils)
    assert data_utils.USE_SUMMARY_TABLES is True
    monkeypatch.delenv('USE_SUMMARY_TABLES')
    importlib.reload(data_utils)


# ---- F2: the lender table's denominators in the static text

def test_f2_static_text_gives_the_lmib_denominator():
    methods = text('justdata/apps/lendsight/templates/partials/lendsight_methods.html')
    intro = text('justdata/apps/lendsight/templates/partials/lendsight_report_template.html')
    for page in (methods, intro):
        assert 'income and neighborhood indicators use' not in page.lower()
        assert 'reported income above zero' in page and 'fewer than 30' in page or 'below 30' in page
    top = re.search(r'<strong>Top Lenders:</strong>.*?</p>', methods, re.S).group(0)
    assert 'LMIB' in top and 'LMICT and MMCT' in top and 'total loans' in top
    assert 'total loans as denominator' not in methods
    pdf = text('justdata/apps/lendsight/pdf_report.py')
    assert 'Neighborhood indicators use total loans as the denominator' not in pdf


# ---- F3 and F7: Excel Section 1

def census_real(total=1000, black=20.0):
    """The structure census_utils stores: demographics under time_periods."""
    demo = {'total_population': total, 'white_percentage': 50.0, 'black_percentage': black,
            'hispanic_percentage': 20.0, 'asian_percentage': 5.0, 'native_american_percentage': 1.0,
            'hopi_percentage': 0.5, 'multi_racial_percentage': 3.5}
    return {'time_periods': {'acs': {'year': '2024 ACS', 'data_year': '2024 (ACS 5-year estimates)',
                                     'demographics': demo}}}


def test_f3_total_loans_change_is_a_percent_change():
    from justdata.apps.lendsight.report_builder.excel_export.demographic import (
        create_demographic_overview_table_for_excel as build)
    df = loan_rows({2021: dict(total=200, demo=180, white=90), 2025: dict(total=250, demo=225, white=100)})
    table = build(df, [2021, 2025]).set_index('Metric')
    change = [c for c in table.columns if c.startswith('Change')][0]
    assert table.loc['Total Loans', change] == pytest.approx(25.0)
    # Share rows stay percentage-point differences: 50% -> 44.44%.
    assert table.loc['White', change] == pytest.approx(100 / 225 * 100 - 50.0)
    zero = loan_rows({2021: dict(total=0, demo=0), 2025: dict(total=250, demo=225, white=100)})
    assert build(zero, [2021, 2025]).set_index('Metric').loc['Total Loans', change] is None


def test_f3_workbook_formats_the_change_with_one_decimal_and_percent(tmp_path):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    df = loan_rows({2021: dict(total=200, demo=180, white=90), 2025: dict(total=250, demo=225, white=100)})
    out = tmp_path / 'ls.xlsx'
    save_mortgage_excel_report({'raw_data': df}, str(out), {'years': [2021, 2025], 'counties': ['Loving County, Texas']})
    ws = load_workbook(out)[[s for s in load_workbook(out).sheetnames if s.startswith('Section 1 ')][0]]
    col = [c.column for c in ws[1] if str(c.value).startswith('Change')][0]
    total_row = [r for r in range(2, 8) if ws.cell(row=r, column=1).value == 'Total Loans'][0]
    cell = ws.cell(row=total_row, column=col)
    assert cell.value == pytest.approx(25.0)
    assert cell.number_format == '0.0"%"'


def test_f7_section_1_reads_the_real_census_structure():
    from justdata.apps.lendsight.report_builder.excel_export.demographic import (
        create_demographic_overview_table_for_excel as build)
    df = loan_rows({2021: dict(total=200, demo=180, white=90), 2025: dict(total=250, demo=225, white=100)})
    census = {'A County, Texas': census_real(1000, 20.0), 'B County, Texas': census_real(3000, 40.0)}
    table = build(df, [2021, 2025], census_data=census).set_index('Metric')
    assert 'Population Share (%)' in table.columns
    assert table.loc['Black', 'Population Share (%)'] == pytest.approx(35.0)   # weighted: (200 + 1200) / 4000
    assert table.loc['White', 'Population Share (%)'] == pytest.approx(50.0)


# ---- F4: the under-1% rule uses matched years

def test_f4_a_group_that_is_10_percent_in_one_year_is_shown():
    from justdata.apps.lendsight.report_builder.sections.demographics import create_demographic_overview_table
    df = loan_rows({2021: dict(total=100, demo=100, white=90, black=10),
                    2025: dict(total=2000, demo=2000, white=1990, asian=0)})
    metrics = list(create_demographic_overview_table(df, [2021, 2025])['Metric'])
    assert 'Black' in metrics          # old rule: 10 / 2,000 = 0.5%, hidden
    assert 'Asian' not in metrics      # never 1% in any year


def test_f4_top_lenders_use_matched_years_and_no_multiracial_exception():
    from justdata.apps.lendsight.report_builder.sections.top_lenders import create_top_lenders_detailed_table
    one = loan_rows({2021: dict(total=100, demo=100, white=90, black=10, multi_racial=1),
                     2025: dict(total=2000, demo=2000, white=1990, multi_racial=3)})
    cols = list(create_top_lenders_detailed_table(one, [2021, 2025]).columns)
    assert 'Black (%)' in cols
    assert 'Multi-Racial (%)' in cols            # 1 of 100 in 2021 is exactly 1%
    two = loan_rows({2021: dict(total=100, demo=100, white=99, multi_racial=0),
                     2025: dict(total=2000, demo=2000, white=1980, multi_racial=3)})
    assert 'Multi-Racial (%)' not in create_top_lenders_detailed_table(two, [2021, 2025]).columns   # 0.15%


# ---- F5: no race data is a dash

def test_f5_no_race_data_shows_a_dash_not_zero():
    from justdata.apps.lendsight.report_builder.sections.demographics import create_demographic_overview_table
    from justdata.apps.lendsight.report_builder.sections.top_lenders import create_top_lenders_detailed_table
    df = loan_rows({2021: dict(total=50, demo=50, white=40, black=10), 2025: dict(total=10, demo=0)})
    table = create_demographic_overview_table(df, [2021, 2025]).set_index('Metric')
    assert table.loc['White', '2025'] == NO_DATA and table.loc['Black', '2025'] == NO_DATA
    assert table.loc['White', '2021'] != NO_DATA
    lenders = create_top_lenders_detailed_table(df, [2021, 2025])
    assert lenders.iloc[0]['White (%)'] == NO_DATA and lenders.iloc[0]['Black (%)'] == NO_DATA


def test_f5_comparison_has_no_race_share_without_race_data():
    from justdata.apps.lendsight import comparison as C
    sums = {'total': 100, 'loans_with_demographic_data': 0, 'black_originations': 10}
    out = C.shares(sums)
    assert out['Black (% of Loans with Demographic Data)'] is None
    assert C.bases(sums)['Black (% of Loans with Demographic Data)'] == 0


# ---- F6: the ACS product actually used

def test_f6_one_named_constant_and_product_label():
    from justdata.apps.lendsight import census_utils as cu
    assert cu.ACS_LATEST_YEAR == '2024' and cu.get_most_recent_acs_year() == '2024'
    five = {'x': census_real()}
    one = {'x': {'time_periods': {'acs': {'data_year': '2024 (ACS 1-year estimates)', 'data_product': '1-year'}}}}
    assert cu.acs_product_label(five) == 'ACS 5-year estimates'
    assert cu.acs_product_label(one) == 'ACS 1-year estimates'
    assert cu.acs_product_label({**five, 'y': one['x']}) == 'ACS 5-year and 1-year estimates'
    assert cu.acs_product_label({}) == 'ACS 5-year estimates'
    src = text('justdata/apps/lendsight/census_utils.py')
    assert "'data_product': '1-year'" in src and "'data_product': '5-year'" in src
    assert 'ACS5_LATEST_YEAR' in src            # the comment names the yearly step


def test_f6_excel_methods_and_pdf_say_the_one_year_product(tmp_path):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    df = loan_rows({2021: dict(total=200, demo=180, white=90), 2025: dict(total=250, demo=225, white=100)})
    one = {'time_periods': {'acs': {'data_year': '2024 (ACS 1-year estimates)', 'data_product': '1-year',
                                    'demographics': census_real()['time_periods']['acs']['demographics']}}}

    def methods_text(census, name):
        out = tmp_path / name
        save_mortgage_excel_report({'raw_data': df}, str(out), {'years': [2021, 2025], 'counties': ['X'],
                                                                'census_data': census})
        ws = load_workbook(out)['Methods and Definitions']
        return ' '.join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
    assert 'ACS) 1-Year Estimates' in methods_text({'X': one}, 'a.xlsx')
    assert 'ACS) 5-Year Estimates' in methods_text({'X': census_real()}, 'b.xlsx')
    assert 'acs_product_label(census_data)' in text('justdata/apps/lendsight/pdf_report.py')


def test_f6_powerpoint_says_one_year_when_it_is():
    from justdata.apps.lendsight.pptx_slides import _population_source, acs_term
    census = {'X': {'time_periods': {'acs': {'data_year': '2024 (ACS 1-year estimates)', 'demographics': {
        'white_percentage': 50.0, 'black_percentage': 17.0}}}}}
    _, vintage = _population_source({'census_data': census})
    assert vintage == '2024 ACS 1-year estimates' and acs_term(vintage) == '1-year'
    census['X']['time_periods']['acs']['data_year'] = '2024 (ACS 5-year estimates)'
    _, vintage = _population_source({'census_data': census})
    assert vintage == '2024 ACS 5-year estimates' and acs_term(vintage) == '5-year'
    js = text('justdata/shared/web/static/js/lendsight/ls_report.js')
    assert "acsTerm" in js and "ACS) 5-year estimates (' + acs" not in js


def test_f6_powerpoint_source_lines_use_the_product():
    from tests.apps.lendsight import test_lendsight_pptx as P
    from justdata.apps.lendsight.pptx_slides import deck_spec

    def lines(data_year):
        r = P.result()
        r['metadata']['census_data']['Hillsborough County, Florida']['time_periods']['acs']['data_year'] = data_year
        spec = deck_spec(r)
        return ' '.join([s.source for s in spec.slides] + list(spec.methods_bullets))
    one = lines('2024 (ACS 1-year estimates)')
    assert 'ACS 2024 1-year' in one and '5-year' not in one
    assert 'ACS 2024 5-year' in lines('2024 (ACS 5-year estimates)')


# ---- F8: Connecticut Section 3 uses the tract predicate

def test_f8_comparison_sql_for_a_connecticut_old_county_and_region():
    from justdata.apps.lendsight.data_utils import comparison_sql
    old = comparison_sql('Hartford County, Connecticut', '09003', 2025, ['purchase'])
    assert "h.county_state = 'Hartford County, Connecticut'" not in old
    assert 'STARTS_WITH(h.census_tract' in old or 'h.census_tract IN' in old   # the tract predicate
    assert "'09003'" in old
    region = comparison_sql('Capitol Planning Region, Connecticut', '09110', 2025, ['purchase'])
    assert "h.county_state = 'Capitol Planning Region, Connecticut'" not in region
    assert "h.geoid5 IN ('09110')" in region or "h.geoid5 IN (\\'09110\\')" in region
    plain = comparison_sql('Loving County, Texas', '48301', 2025, ['purchase'])
    assert "h.county_state = 'Loving County, Texas'" in plain


# ---- F10: a smaller tract universe is disclosed

class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def result(self):
        return self.rows


class _Client:
    def __init__(self, rows, fail=False):
        self.rows, self.fail = rows, fail

    def query(self, sql, job_config=None):
        if self.fail:
            raise RuntimeError('no table')
        return _Rows(self.rows)


def _tract_row(geoid):
    from types import SimpleNamespace
    return SimpleNamespace(geoid=geoid, total_persons=100, minority_population=40.0, income_level=2, data_year=2025)


def _loans():
    return pd.DataFrame({'year': [2025], 'geoid5': ['24031']})


@pytest.fixture
def universe(monkeypatch):
    from justdata.apps.lendsight.report_builder.sections import tract_universe as TU
    from types import SimpleNamespace
    TU.clear_tract_universe_cache()
    holder = SimpleNamespace(TU=TU, client=None)
    monkeypatch.setattr('justdata.shared.utils.bigquery_client.get_bigquery_client',
                        lambda *a, **k: holder.client)
    yield holder
    TU.clear_tract_universe_cache()


def test_f10_full_universe_has_no_note(universe, monkeypatch):
    universe.client = _Client([_tract_row('24031000100')])
    monkeypatch.setattr(universe.TU, '_cbsa_counties', lambda *a, **k: ['24031', '24033'])
    assert universe.TU.get_tract_population_data_for_counties(_loans())
    assert universe.TU.tract_universe_note(_loans()) == ''


def test_f10_metro_lookup_failure_names_the_counties_fallback(universe, monkeypatch):
    universe.client = _Client([_tract_row('24031000100')])

    def boom(*a, **k):
        raise RuntimeError('cbsa table unavailable')
    monkeypatch.setattr(universe.TU, '_cbsa_counties', boom)
    assert universe.TU.get_tract_population_data_for_counties(_loans())
    note = universe.TU.tract_universe_note(_loans())
    assert 'selected counties' in note and 'metro area lookup was unavailable' in note


def test_f10_tract_file_failure_names_the_loan_tracts_fallback(universe, monkeypatch):
    universe.client = _Client([], fail=True)
    monkeypatch.setattr(universe.TU, '_cbsa_counties', lambda *a, **k: ['24031'])
    assert universe.TU.get_tract_population_data_for_counties(_loans()) == {}
    assert 'tracts in the loan data' in universe.TU.tract_universe_note(_loans())


def test_f10_methods_and_captions_carry_the_note():
    methods = text('justdata/apps/lendsight/templates/partials/lendsight_methods.html')
    assert 'If the metro area lookup is unavailable' in methods and 'appear in the loan data' in methods
    assert 'tract_universe_note' in text('justdata/shared/web/static/js/lendsight/ls_report.js')
    assert 'tract_universe_note' in text('justdata/apps/lendsight/report_builder/coordinator.py')
    assert '_tract_note(report_data)' in text('justdata/apps/lendsight/pdf_report.py')


# ---- F12: LendSight's LMI wording is "at or below 80%"

def test_f12_lendsight_definition_overrides_without_touching_other_apps():
    from justdata.shared.analysis.narrative.glossary import definition, glossary_lines
    from justdata.shared.reporting.pptx import notes as N
    for term in ('LMI', 'LMI borrower', 'LMI tract'):
        assert 'at or below 80%' in definition(term, 'lendsight')
        assert 'below 80%' in definition(term) and 'at or below' not in definition(term)
        assert 'at or below' not in definition(term, 'bizsight')
    assert 'at or below 80%' in glossary_lines(['LMI'], 'lendsight')
    assert 'at or below' not in glossary_lines(['LMI'])
    assert all('at or below 80%' in x for x in N.lmi_lines({}, app='lendsight'))
    assert all('at or below' not in x for x in N.lmi_lines({}))


def test_f12_lendsight_powerpoint_fallback_notes_say_at_or_below():
    from tests.apps.lendsight import test_lendsight_pptx as P
    from justdata.apps.lendsight.pptx_slides import deck_spec
    r = P.result()
    r['report_data'].pop('lmi_definition', None)
    spec = deck_spec(r)
    notes = ' '.join(str(n) for s in spec.slides for n in s.notes) + ' '.join(str(n) for n in spec.methods_notes)
    assert 'is below 80%' not in notes


# ---- F13 and F14: wording

def test_f13_excel_names_the_three_purpose_groups(tmp_path):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    df = loan_rows({2021: dict(total=200, demo=180, white=90), 2025: dict(total=250, demo=225, white=100)})
    out = tmp_path / 'ls.xlsx'
    save_mortgage_excel_report({'raw_data': df}, str(out), {
        'years': [2021, 2025], 'counties': ['X'], 'loan_purpose': ['purchase', 'refinance', 'equity']})
    ws = load_workbook(out)['Methods and Definitions']
    cells = [str(c.value) for row in ws.iter_rows() for c in row if c.value]
    assert 'Loan Purpose: All report purpose groups: home purchase, refinance and cash-out refinance, and home equity' in cells
    assert 'Loan Purpose: All loan purposes' not in cells


def test_f14_pdf_tract_captions_name_hmda_and_ffiec():
    pdf = text('justdata/apps/lendsight/pdf_report.py')
    assert pdf.count("_caption('Source: HMDA data and FFIEC census tract data.'") == 2
    assert "_caption('Source: HMDA data')" not in pdf
