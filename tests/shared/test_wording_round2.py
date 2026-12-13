"""Wording and download gaps from the 2026-12-11 end-to-end comparison of the web pages with the Excel, PDF and
PowerPoint downloads (round 2). Each test reads the text a reader sees, or the workbook the code writes."""
import re
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
APPS = ROOT / 'justdata' / 'apps'
DOJ = 'These bands follow the 2010 DOJ and FTC Horizontal Merger Guidelines.'


def _read(*parts) -> str:
    return ROOT.joinpath(*parts).read_text(encoding='utf-8')


def _flat(html: str) -> str:
    import html as h
    html = re.sub(r'\{#.*?#\}', ' ', html, flags=re.S)
    return ' '.join(h.unescape(re.sub(r'<[^>]+>', ' ', html)).split())


def _lendsight_workbook(tmp_path, counties, report=None):
    from openpyxl import load_workbook
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    out = tmp_path / 'ls.xlsx'
    save_mortgage_excel_report(report or {}, str(out), {'years': [2023, 2024], 'counties': counties,
                                                        'loan_purpose': ['purchase']})
    return load_workbook(out)


def _methods_text(wb) -> str:
    ws = wb['Methods and Definitions']
    return '\n'.join(str(c.value) for row in ws.iter_rows() for c in row if c.value)


# ---- 1. loan purposes ------------------------------------------------------------------------

RULE = ('The analysis covers the loan purposes selected for the report. The default is home purchase only. '
        'Home purchase is loan purpose 1, refinance and cash-out refinance are 31 and 32, and home equity '
        'lending is 2 and 4.')


def test_loan_purpose_sentence_names_the_codes_and_the_default():
    from justdata.apps.lendsight.method_notes import LOAN_PURPOSE_RULE
    assert LOAN_PURPOSE_RULE == RULE
    methods = _flat(_read('justdata', 'apps', 'lendsight', 'templates', 'partials', 'lendsight_methods.html'))
    assert RULE in methods
    assert 'The analysis includes home purchase loans (loan purpose = 1).' not in methods
    js = _read('justdata', 'shared', 'web', 'static', 'js', 'lendsight', 'ls_report.js')
    assert 'The analysis covers the loan purposes selected for the report. The default is home purchase only.' in js
    assert '(codes 31 and 32)' in js and '(codes 2 and 4)' in js and '(code 1)' in js
    assert 'The analysis includes all loan purposes' not in js


def test_loan_purpose_rule_is_in_the_pdf_and_excel_methods(tmp_path):
    assert 'LOAN_PURPOSE_RULE' in _read('justdata', 'apps', 'lendsight', 'pdf_report.py')
    assert RULE in _methods_text(_lendsight_workbook(tmp_path, ['Montgomery County, Maryland']))


def test_bizsight_and_branchsight_do_not_copy_the_loan_purpose_sentence():
    for app in ('bizsight', 'branchsight'):
        for path in (APPS / app).rglob('*'):
            if path.suffix in ('.py', '.html', '.js'):
                assert 'loan purpose = 1' not in path.read_text(encoding='utf-8', errors='ignore'), path


# ---- 2. tracts with no income level ----------------------------------------------------------

NO_INCOME = ('Tracts with no income level on the FFIEC record are placed by the tract income ratio in the latest '
             'year\u2019s loan records, and a tract with neither is left out of the income shares.')


def test_population_share_definitions_say_where_tracts_without_an_income_level_go():
    for rel in (('lendsight', 'templates', 'partials', 'lendsight_methods.html'),
                ('dataexplorer', 'templates', 'partials', '_de_area_methods.html')):
        assert NO_INCOME in _flat(_read('justdata', 'apps', *rel)), rel


# ---- 3 and 8. HHI bands: one name per band, one source sentence, in every download ------------

def test_every_download_that_states_the_hhi_bands_names_the_source():
    from justdata.shared.reporting.pptx import notes
    from justdata.shared.utils.hhi import SOURCE_SENTENCE
    assert SOURCE_SENTENCE == DOJ
    assert DOJ in notes.HHI_BANDS                                    # the PowerPoint slides, all three apps
    for rel in (('bizsight', 'pdf_report.py'), ('branchsight', 'pdf_report.py'), ('lendsight', 'pdf_report.py'),
                ('bizsight', 'excel_export.py'), ('branchsight', 'blueprint.py'),
                ('dataexplorer', 'static', 'js', 'de_area_export.js')):
        assert DOJ in _read('justdata', 'apps', *rel), rel
    assert DOJ in _read('justdata', 'shared', 'reporting', 'report_builder.py')   # BranchSight Excel notes
    assert 'SOURCE_SENTENCE' in _read('justdata', 'apps', 'lendsight', 'report_builder', 'excel_export', 'writer.py')


def test_lendsight_excel_hhi_notes_use_low_moderate_high_concentration(tmp_path):
    text = _methods_text(_lendsight_workbook(tmp_path, ['Montgomery County, Maryland']))
    assert ('HHI below 1,500 = low concentration; 1,500 to 2,500 = moderate concentration; '
            'above 2,500 = high concentration.') in text
    assert DOJ in text


def test_static_hhi_text_uses_low_moderate_high_concentration():
    from justdata.shared.reporting.pptx import notes
    assert ('below 1,500 is low concentration, 1,500 to 2,500 is moderate concentration and above 2,500 '
            'is high concentration') in notes.HHI_BANDS
    for word in ('unconcentrated', 'highly concentrated', 'moderately concentrated'):
        assert word not in notes.HHI_BANDS
    for rel in (('bizsight', 'pdf_report.py'), ('branchsight', 'pdf_report.py'), ('lendsight', 'pdf_report.py'),
                ('bizsight', 'pdf_charts.py'), ('branchsight', 'pdf_charts.py'), ('lendsight', 'pdf_charts.py'),
                ('branchsight', 'blueprint.py')):
        text = _read('justdata', 'apps', *rel)
        for old in ('Competitive', 'Concentrated', 'Highly concentrated', 'Moderately concentrated',
                    'unconcentrated', 'highly concentrated'):
            assert old not in text, (rel, old)
    shared = _read('justdata', 'shared', 'reporting', 'pptx', 'shared_slides.py')
    assert 'hhi_band(' not in shared and 'concentration. The chart' in shared


# ---- 4. population and Connecticut sentences in the downloads ----------------------------------

POPULATION = 'The population figures in this report count all persons of all ages who live in the area.'
CT_LOANS = ('About 0.1% of Connecticut loans from 2018 to 2021 sit in a tract that cannot be placed in a '
            'planning region.')


def test_lendsight_excel_states_population_files_and_who_is_counted(tmp_path):
    text = _methods_text(_lendsight_workbook(tmp_path, ['Montgomery County, Maryland']))
    assert POPULATION in text
    assert '2010 Census (Summary File 1)' in text
    assert '2020 Census (redistricting data file, PL 94-171, tables P1 and P2)' in text


def test_lendsight_pdf_and_powerpoint_methods_carry_the_population_sentence():
    pdf = _read('justdata', 'apps', 'lendsight', 'pdf_report.py')
    assert 'POPULATION_WHO' in pdf and 'CENSUS_FILES' in pdf
    from justdata.apps.lendsight import method_notes
    assert method_notes.POPULATION_WHO == POPULATION
    assert 'Summary File 1' in method_notes.CENSUS_FILES and 'PL 94-171' in method_notes.CENSUS_FILES
    ppt = _read('justdata', 'apps', 'lendsight', 'pptx_slides.py')
    assert 'POPULATION_WHO' in ppt and 'CONNECTICUT_LOANS' in ppt
    assert method_notes.CONNECTICUT_LOANS == CT_LOANS


def test_dataexplorer_area_excel_names_the_census_files():
    js = _read('justdata', 'apps', 'dataexplorer', 'static', 'js', 'de_area_export.js')
    assert '2010 Census (Summary File 1)' in js
    assert '2020 Census (redistricting data file, PL 94-171, tables P1 and P2)' in js


# ---- 9. the Connecticut note is for Connecticut areas only ------------------------------------

def test_connecticut_note_only_for_connecticut(tmp_path):
    from justdata.apps.lendsight.method_notes import is_connecticut
    assert not is_connecticut({'counties': ['Montgomery County, Maryland']})
    assert not is_connecticut({'counties': ['Montgomery County, Maryland', 'Fairfax County, Virginia']})
    assert is_connecticut({'counties': ['Hartford County, Connecticut']})
    assert is_connecticut({'counties': ['Capitol Planning Region, Connecticut', 'Montgomery County, Maryland']})
    assert not is_connecticut({})
    assert CT_LOANS not in _methods_text(_lendsight_workbook(tmp_path, ['Montgomery County, Maryland']))
    assert CT_LOANS in _methods_text(_lendsight_workbook(tmp_path, ['Hartford County, Connecticut']))


def test_web_connecticut_section_is_hidden_unless_the_report_has_a_connecticut_area():
    js = _read('justdata', 'shared', 'web', 'static', 'js', 'lendsight', 'ls_report.js')
    assert "/,\\s*Connecticut\\s*$/" in js
    assert "['methods-geography', 'lsGeographyNavItem']" in js and '.hidden = !ctArea' in js
    html = _read('justdata', 'apps', 'lendsight', 'templates', 'partials', 'lendsight_methods.html')
    assert 'id="lsGeographyNavItem"' in html and 'id="methods-geography"' in html


# ---- 5. BizSight downloads and web --------------------------------------------------------------

def test_bizsight_excel_notes_match_what_the_workbook_holds():
    text = _read('justdata', 'apps', 'bizsight', 'excel_export.py')
    for gone in ('Race and Minority Classifications', 'Quartiles for map layers', 'treemap',
                 'Race categories include', 'Minority percentage is calculated'):
        assert gone not in text, gone
    assert 'The Raw Data sheet is the county' not in text
    assert 'if not aggregate_df.empty:\n            notes_content.append' in text
    assert 'This workbook holds the report tables' in text


def test_bizsight_pdf_methods_match_the_web_methods():
    pdf = re.sub(r"'\s*\n\s*'", '', _read('justdata', 'apps', 'bizsight', 'pdf_report.py'))   # joined string literals
    web = _flat(_read('justdata', 'apps', 'bizsight', 'templates', 'partials', 'bizsight_methods.html'))
    assert 'for the MSA or' not in pdf and 'nonmetropolitan area.' not in pdf
    assert 'area median family income (AMFI)' in pdf
    assert 'fewer than 30 small business loans' in pdf and 'fewer than 30 small business loans' in web
    assert 'percent change' in pdf and 'percentage points (pp)' in pdf
    assert 'separately reported middle- and upper-income codes together' in pdf
    assert 'separately reported middle- and upper-income codes together' in web
    for text in (pdf, web):
        assert 'FFIEC CRA and Census data' not in text
        assert 'The lending figures come from CRA small business lending data (FFIEC).' in text


# ---- 6. the AI-written definitions ---------------------------------------------------------------

def test_weave_definitions_use_the_counts_the_code_uses():
    from justdata.apps.branchsight import analysis as bs
    from justdata.apps.lendsight import analysis as ls
    for defs in (ls.WEAVE_DEFINITIONS, bs.WEAVE_DEFINITIONS):
        assert defs['def_mmct'] == ('a majority-minority census tract is one where people of color are 50% or '
                                    'more of residents')
        assert 'more than half' not in ' '.join(defs.values())
    # LendSight counts a value exactly at 80% as low or moderate; BranchSight does not.
    assert 'at or below 80%' in ls.WEAVE_DEFINITIONS['def_lmi_borrower']
    assert 'at or below 80%' in ls.WEAVE_DEFINITIONS['def_lmi_tract']
    assert 'at or below' not in bs.WEAVE_DEFINITIONS['def_lmi_tract']
    assert 'more than half' not in ls.FOCUS['minority_tracts_discussion']


def test_narrative_check_accepts_the_new_definition_and_flags_the_old_one():
    from justdata.shared.analysis.narrative.explain import ExplainItem, check_explanation
    item = ExplainItem('minority_tracts_discussion', 'x', 'x', [])

    def check_sentence(text, item):
        return check_explanation(text, item, (), sentence_only=True)
    new = 'A majority-minority census tract is a neighborhood where 50% or more of the residents are people of color.'
    old = 'A majority-minority census tract is a neighborhood where more than half the residents are people of color.'
    assert check_sentence(new, item) == []
    assert check_sentence(old, item)


# ---- 7. loan cost averages ---------------------------------------------------------------------

def test_lender_report_cost_averages_are_weighted_by_loans_that_report_the_cost():
    html = _flat(_read('justdata', 'apps', 'dataexplorer', 'templates', 'partials', '_lender_report_methodology.html'))
    js = _read('justdata', 'apps', 'dataexplorer', 'static', 'js', 'de_lender_export.js')
    for text in (html, js):
        assert 'originations in that tract' not in text
        assert 'weighted by the loans that report each cost' in text
        # Codex round 2 (F2): the Lender Report leaves no lender out; the Area small-lender rule is not applied here
        assert 'exempt lenders' not in text
        assert 'no lender is left out' not in text.lower()


# ---- 10. LendSight Excel Section 4 numbers ---------------------------------------------------------

def test_text_numbers_become_numbers_and_everything_else_stays():
    from justdata.shared.utils.no_data import NO_DATA, text_numbers_to_numbers
    df = pd.DataFrame({'Lender Name': ['A BANK', '1ST BANK'], 'Total Loans': ['1,234', '56'],
                       'LMIB (%)': ['12.3', NO_DATA], 'Change': ['+1.2%', '-3']})
    out = text_numbers_to_numbers(df)
    assert list(out['Total Loans']) == [1234, 56] and all(isinstance(v, int) for v in out['Total Loans'])
    assert out['LMIB (%)'][0] == 12.3 and isinstance(out['LMIB (%)'][0], float) and out['LMIB (%)'][1] == NO_DATA
    assert out['Lender Name'][1] == '1ST BANK'          # a name that starts with a digit is not a plain number
    # A percent or signed change becomes a number; the format that shows it the same way comes with it.
    assert out['Change'][0] == 1.2 and out['Change'][1] == -3
    assert out.attrs['number_formats'][(0, 'Change')] == '+0.0"%";-0.0"%";0.0"%"'


def test_lendsight_excel_section_4_cells_are_numbers(tmp_path):
    """A download built from a stored report has no raw data: Section 4 comes from the preformatted table."""
    rows = [{'Lender Name': 'FIRST BANK', 'Lender Type': 'Bank or Affiliate', 'Total Loans': '1,234',
             'White (%)': '55.5', 'LMIB (%)': '—', 'LMICT (%)': '20.0', 'MMCT (%)': '8.1'}]
    wb = _lendsight_workbook(tmp_path, ['Montgomery County, Maryland'], {'top_lenders_detailed': rows})
    name = [s for s in wb.sheetnames if s.startswith('Section 4')][0]
    ws = wb[name]
    header = [c.value for c in ws[1]]
    row = {h: c for h, c in zip(header, ws[2])}
    assert row['Total Loans'].value == 1234 and row['Total Loans'].number_format == '#,##0'
    for col in ('White (%)', 'LMICT (%)', 'MMCT (%)'):
        assert isinstance(row[col].value, (int, float)), col
        assert row[col].number_format == '#,##0.00', col
    assert row['White (%)'].value == 55.5 and row['LMICT (%)'].value == 20 and row['MMCT (%)'].value == 8.1
    assert row['LMIB (%)'].value == '—'
    assert row['Lender Name'].value == 'FIRST BANK'
