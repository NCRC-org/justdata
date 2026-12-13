"""Published wording that restates what the code does (Codex audit, 2026-12-11).

Each test reads the text a reader sees and checks the claim, so the wording
cannot drift back from the code it describes.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APPS = ROOT / 'justdata' / 'apps'


def _read(*parts) -> str:
    return (ROOT.joinpath(*parts)).read_text(encoding='utf-8')


def _etl_codes(column: str) -> set:
    """The income codes the sb_county_summary query counts into a column."""
    sql = _read('scripts', 'sync', 'main.py')
    m = re.search(r"IN \(([^)]*)\)\s*THEN d\.num_under_100k[^\n]*\n?[^\n]*as " + column + r"\b", sql)
    assert m, column
    return set(re.findall(r"'(\d+)'", m.group(1)))


def _legend_codes(codes_text: str) -> set:
    out = set()
    for part in re.split(r'\s*(?:,|or)\s*', codes_text.strip()):
        if not part:
            continue
        m = re.fullmatch(r'(\d+)-(\d+)', part)
        if m:
            width = len(m.group(1))
            out.update(str(n).zfill(width) for n in range(int(m.group(1)), int(m.group(2)) + 1))
        else:
            out.add(part)
    return out


def test_bizsight_excel_income_legend_equals_etl_mapping():
    from justdata.apps.bizsight.excel_export import INCOME_CODE_LEGEND
    legend = dict(INCOME_CODE_LEGEND)
    by_column = {
        'Low Income': 'low_income_loans',
        'Moderate Income': 'moderate_income_loans',
        'Middle and Upper Income (combined by NCRC)': 'midu_income_loans',
        'Unknown': 'unknown_income_loans',
    }
    assert set(legend) == set(by_column)
    for label, column in by_column.items():
        assert _legend_codes(legend[label]) == _etl_codes(column), label


def test_bizsight_excel_connecticut_note_is_the_bizsight_one():
    from justdata.apps.bizsight import excel_export
    assert not hasattr(excel_export, 'CT_METHODS_NOTE')
    assert 'placed in an old county' not in excel_export.CT_BIZSIGHT_NOTE
    assert 'No figures are allocated' in excel_export.CT_BIZSIGHT_NOTE


def test_bizsight_methods_describe_the_county_summary():
    html = _read('justdata', 'apps', 'bizsight', 'templates', 'partials', 'bizsight_methods.html')
    assert 'reports middle- and upper-income tracts together' not in html
    assert 'NCRC adds the separately reported middle- and upper-income codes' in html
    assert 'Amount in LMI tracts' not in html
    assert 'percent change' in html and 'percentage points' in html
    assert 'fewer than 30 small business loans' in html
    report = _read('justdata', 'apps', 'bizsight', 'templates', 'partials', 'bizsight_report_template.html')
    assert 'tract-level and county-level' not in report
    assert 'selected counties across' not in report
    js = _read('justdata', 'shared', 'web', 'static', 'js', 'bizsight', 'bs_report.js')
    assert 'same top lenders' not in js


def test_bizsight_excel_does_not_name_sources_it_does_not_export():
    xl = _read('justdata', 'apps', 'bizsight', 'excel_export.py')
    assert 'Section 1071 / CRA' not in xl
    assert 'complete raw dataset' not in xl
    assert 'selects and orders those sentences' not in xl


def test_majority_minority_is_fifty_percent_or_more():
    for rel in (('lendsight', 'templates', 'partials', 'lendsight_methods.html'),
                ('lendsight', 'templates', 'partials', 'lendsight_report_template.html'),
                ('lendsight', 'pdf_report.py'), ('lendsight', 'pptx_slides.py'),
                ('lendsight', 'report_builder', 'excel_export', 'writer.py'),
                ('branchsight', 'pdf_report.py'), ('branchsight', 'pptx_slides.py')):
        text = _read('justdata', 'apps', *rel)
        assert 'more than 50%' not in text, rel
        assert 'more than half of residents' not in text, rel


def test_lendsight_excel_lmi_is_at_or_below_80():
    text = _read('justdata', 'apps', 'lendsight', 'report_builder', 'excel_export', 'writer.py')
    assert 'income below 80%' not in text
    assert 'is below 80%' not in text


def test_lendsight_sources_name_ffiec_and_hud():
    methods = _read('justdata', 'apps', 'lendsight', 'templates', 'partials', 'lendsight_methods.html')
    assert 'All figures come from HMDA, Census Bureau, FFIEC and HUD data.' in methods
    report = _read('justdata', 'apps', 'lendsight', 'templates', 'partials', 'lendsight_report_template.html')
    assert 'classifications from HUD' not in report


def test_branchsight_wording_matches_the_exports():
    pdf = _read('justdata', 'apps', 'branchsight', 'pdf_report.py')
    assert 'American Community Survey (ACS) 5-year' not in pdf
    assert 'FFIEC census tract table' in pdf
    builder = _read('justdata', 'shared', 'reporting', 'report_builder.py')
    assert 'for the most recent year. HHI <' not in builder
    methods = _read('justdata', 'apps', 'branchsight', 'templates', 'partials', 'branchsight_methods.html')
    assert 'whole millions of dollars' in methods
    assert 'fewer than 30 branches' in methods


def test_dataexplorer_population_labels_name_the_files_used():
    export = _read('justdata', 'apps', 'dataexplorer', 'static', 'js', 'de_area_export.js')
    assert 'DHC' not in export and 'PL 94-171' in export
    methods = _read('justdata', 'apps', 'dataexplorer', 'templates', 'partials', '_de_area_methods.html')
    assert 'PL 94-171' in methods and 'Loans left out of borrower income shares' in methods
    tables = _read('justdata', 'apps', 'dataexplorer', 'static', 'js', 'de_area_tables.js')
    assert 'Shares are of all loans. Population share is the share of the area’s people in each income band' not in tables


def test_dataexplorer_lender_report_names_no_unused_sources():
    core = _read('justdata', 'apps', 'dataexplorer', 'lender_analysis', 'core.py')
    assert 'census_data={}' in core and 'hud_data={}' in core
    page = _read('justdata', 'apps', 'dataexplorer', 'templates', 'partials', '_lender_report_methodology.html')
    assert 'does not use Census Bureau population data' not in page and 'does not use HUD data' not in page
    assert 'FFIEC census tract values that come with the HMDA records' in page
    assert 'default continuity correction' in page
    export = _read('justdata', 'apps', 'dataexplorer', 'static', 'js', 'de_lender_export.js')
    assert 'HUD Low/Moderate Income data' not in export
    assert 'American Community Survey' not in export


def test_hhi_bands_name_their_source_where_stated():
    sentence = 'These bands follow the 2010 DOJ and FTC Horizontal Merger Guidelines.'
    for rel in (('lendsight', 'templates', 'partials', 'lendsight_methods.html'),
                ('bizsight', 'templates', 'partials', 'bizsight_methods.html'),
                ('branchsight', 'templates', 'partials', 'branchsight_methods.html'),
                ('dataexplorer', 'templates', 'partials', '_de_area_methods.html')):
        text = _read('justdata', 'apps', *rel)
        assert text.count(sentence) == 1, rel
        assert '1,500' in text and '2,500' in text
