"""BranchSight's plain-dollar LMI definition and the metro's counties (Jay,
2026-12-10): stored with the report, in the Section 1 lead-in and Methods on
the page, in the PDF and in the Excel Methods sheet; a failed query leaves the
text out."""

import io

import pytest
from pathlib import Path

from justdata.apps.branchsight import lmi
from justdata.shared.reporting.lmi_definition import build_info, lmi_texts

ROOT = Path(__file__).resolve().parents[3]
YEARS = [2024, 2025, 2026]
WASHINGTON = {'cbsa_code': '47900', 'cbsa_name': 'Washington-Arlington-Alexandria, DC-VA-MD-WV',
              'metro_micro': '1', 'other_counties': 2}
INFO = build_info({'msamd': '23224', 'mfi': 177400, 'msa_name': None, 'county': 'Montgomery County',
                   'state': 'Maryland', **WASHINGTON,
                   'counties': [{'geoid5': '24031', 'county': 'Montgomery County', 'state': 'Maryland'},
                                {'geoid5': '11001', 'county': 'District of Columbia', 'state': 'District of Columbia'},
                                {'geoid5': '24021', 'county': 'Frederick County', 'state': 'Maryland'}]},
                  '24031', 2026)
TEXTS = lmi_texts(INFO, several_years=True)
TRACT = '$177,400 in 2026. A tract is low income below 50% of that figure (under $88,700)'


def report_data():
    return {
        'summary': [{'Variable': 'Total Branches', **{str(y): 4 for y in YEARS}, 'Net Change': 0}],
        'by_bank': [], 'by_county': [], 'trends': [], 'raw_data': [], 'hhi': {}, 'hhi_by_year': [],
        lmi.KEY: TEXTS,
    }


def test_finish_stores_the_texts_and_a_failure_leaves_them_out():
    class Done:
        def result(self, timeout=None):
            return INFO

    class Boom:
        def result(self, timeout=None):
            raise RuntimeError('no')
    stored = lmi.finish(Done(), YEARS)
    assert TRACT in stored['tract'] and 'Frederick-Gaithersburg-Bethesda' in stored['methods']
    assert lmi.finish(Boom(), YEARS) is None and lmi.finish(None, YEARS) is None
    assert lmi.start(['A County, State', 'B County, State'], YEARS) is None


def test_texts_read_from_report_data_or_the_stored_metadata():
    assert lmi.tract_sentence({}, {lmi.KEY: TEXTS}) == TEXTS['tract']
    assert lmi.methods_texts(report_data()) == [TEXTS['methods'], TEXTS['metro_counties']]
    assert lmi.methods_texts({}) == [] and lmi.tract_sentence(None) == ''


def test_pdf_lead_in_and_methods_carry_the_text():
    PdfReader = pytest.importorskip("pypdf").PdfReader
    from justdata.apps.branchsight.pdf_report import generate_branchsight_pdf
    buf = generate_branchsight_pdf(report_data(), {'counties': ['Montgomery County, MD'], 'years': YEARS}, {})
    text = ' '.join((p.extract_text() or '') for p in PdfReader(io.BytesIO(buf.getvalue())).pages)
    flat = ' '.join(text.split())
    assert '(under $88,700)' in flat and '(under $141,920)' in flat
    assert 'Frederick-Gaithersburg-Bethesda, MD metropolitan division' in flat
    assert 'the county in this report' in flat


def test_excel_methods_sheet_carries_the_text(tmp_path):
    from openpyxl import Workbook, load_workbook
    from justdata.apps.branchsight.blueprint import _add_methods_sheet
    path = tmp_path / 'b.xlsx'
    Workbook().save(path)
    _add_methods_sheet(path, {'counties': ['Montgomery County, MD'], 'years': YEARS}, report_data())
    rows = {r[0]: r[1] for r in load_workbook(path)['Methods & Definitions'].iter_rows(values_only=True)}
    assert TRACT in rows['LMI Census Tract (in dollars)']
    assert rows['Low- and Moderate-Income Definition'] == TEXTS['methods']
    assert rows['Metro Area Counties'] == TEXTS['metro_counties']
    Workbook().save(path)
    _add_methods_sheet(path, {'counties': ['X'], 'years': YEARS})
    rows = {r[0] for r in load_workbook(path)['Methods & Definitions'].iter_rows(values_only=True)}
    assert 'Metro Area Counties' not in rows


def test_page_lead_in_and_methods_read_the_stored_text():
    js = (ROOT / 'justdata/shared/web/static/js/branchsight/br_report.js').read_text(encoding='utf-8')
    assert 'lmi.tract' in js and "$('brLmiMethods')" in js
    assert 'data.lmi_definition || md.lmi_definition' in js
    tpl = (ROOT / 'justdata/apps/branchsight/templates/partials/branchsight_methods.html').read_text(encoding='utf-8')
    assert 'id="brLmiMethods"' in tpl and 'at or below 50%' not in tpl


def test_narrative_gets_the_area_figure_in_dollars():
    from justdata.apps.branchsight.analysis import build_facts
    fs = build_facts(report_data(), ['Montgomery County, Maryland'], YEARS)
    f = fs.get('lmi.area_mfi')
    assert f.unit == 'dollars' and f.display == '$177,400'


def test_the_texts_survive_storing_the_report():
    """Found on testing, 2026-12-10: BranchSight stores only named sections, so
    report_data['lmi_definition'] was computed and then lost. It is stored as
    its own section and comes back under the same key."""
    from justdata.shared.utils.analysis_cache import extract_sections
    sections = extract_sections('branchsight', {'report_data': report_data()})
    stored = {s['section_name']: s for s in sections}
    assert 'lmi_definition' in stored and stored['lmi_definition']['section_type'] == 'data_table'
    assert stored['lmi_definition']['section_data']['tract'] == TEXTS['tract']
    # No texts (failed query): no section.
    assert 'lmi_definition' not in {s['section_name'] for s in extract_sections('branchsight', {'report_data': {}})}
