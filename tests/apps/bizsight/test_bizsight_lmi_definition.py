"""BizSight defines LMI tracts in dollars and lists the comparison metro's
counties (Jay, 2026-12-10): the Section 1 tract lead-in and Methods carry the
shared lmi_definition text on the page, in the PDF and in the Excel notes."""

import io
from pathlib import Path

import pytest
from openpyxl import load_workbook

from justdata.apps.bizsight.excel_export import save_bizsight_excel_report
from justdata.apps.bizsight.pdf_report import generate_bizsight_pdf
from justdata.shared.reporting import lmi_definition as L

ROOT = Path(__file__).resolve().parents[3]
JS = ROOT / "justdata/shared/web/static/js/bizsight/bs_report.js"
METHODS = ROOT / "justdata/apps/bizsight/templates/partials/bizsight_methods.html"

INFO = L.build_info({'msamd': '23224', 'mfi': 165100, 'msa_name': None, 'county': 'Montgomery County',
                     'state': 'Maryland', 'cbsa_code': '47900',
                     'cbsa_name': 'Washington-Arlington-Alexandria, DC-VA-MD-WV', 'metro_micro': '1',
                     'other_counties': 1,
                     'counties': [{'geoid5': '24031', 'county': 'Montgomery County', 'state': 'Maryland'},
                                  {'geoid5': '11001', 'county': 'District of Columbia',
                                   'state': 'District of Columbia'}]}, '24031', 2025)
TEXTS = L.lmi_texts(INFO)
YEARS = ["2021", "2025"]
COUNTY_SUMMARY = [
    {"Variable": "Total Loans", "2021": 1000, "2025": 1200},
    {"Variable": "Loans to LMI Tracts (% of Classified Loans)", "2021": 20.0, "2025": 22.5},
]


def _result():
    return {"county_summary_table": COUNTY_SUMMARY, "comparison_table": [], "top_lenders_table": [],
            "hhi_by_year": [], "ai_insights": {}}


def _meta():
    return {"county_data": {"name": "Montgomery County, Maryland"}, "years": YEARS,
            "county_name": "Montgomery County", "lmi_definition": TEXTS}


def test_texts_are_the_shared_wording():
    assert '$165,100 in 2025' in TEXTS['tract'] and 'under $82,550' in TEXTS['tract']
    assert 'Frederick-Gaithersburg-Bethesda, MD metropolitan division' in TEXTS['methods']
    assert TEXTS['metro_counties'].startswith('The Washington-Arlington-Alexandria')
    assert TEXTS['borrower'] == ''


def test_excel_methods_sheet_carries_the_methods_and_metro_counties(tmp_path):
    out = tmp_path / 'b.xlsx'
    save_bizsight_excel_report(_result(), str(out), _meta())
    ws = load_workbook(out)['Methods & Definitions']
    text = [str(c.value) for r in ws.iter_rows() for c in r if c.value]
    assert TEXTS['methods'] in text and TEXTS['metro_counties'] in text
    assert not any('≤' in t for t in text)


def test_excel_without_info_has_no_lmi_text(tmp_path):
    out = tmp_path / 'b.xlsx'
    save_bizsight_excel_report(_result(), str(out), {**_meta(), 'lmi_definition': L.lmi_texts(None)})
    text = ' '.join(str(c.value) for r in load_workbook(out)['Methods & Definitions'].iter_rows()
                    for c in r if c.value)
    assert '$165,100' not in text and 'metro area includes' not in text


def test_pdf_tract_lead_in_and_methods_carry_the_text():
    PdfReader = pytest.importorskip("pypdf").PdfReader
    buf = generate_bizsight_pdf(_result(), _meta())
    text = " ".join(" ".join(p.extract_text() for p in PdfReader(io.BytesIO(buf.getvalue())).pages).split())
    assert "the FFIEC median family income for the Frederick-Gaithersburg-Bethesda, MD metropolitan division, " \
           "$165,100 in 2025" in text
    assert "In 2025, Montgomery County, MD, was in the Frederick-Gaithersburg-Bethesda" in text
    assert "includes Montgomery County, MD, the county in this report" in text
    assert "at or below 80%" not in text


def test_page_reads_the_stored_text_into_section1_and_methods():
    js = JS.read_text(encoding='utf-8')
    assert 'md.lmi_definition' in js and 'lmi.tract' in js
    assert "'bsLmiMethods'" in js and "'bsMetroCounties'" in js
    html = METHODS.read_text(encoding='utf-8')
    assert 'id="bsLmiMethods"' in html and 'id="bsMetroCounties"' in html
    assert 'at or below' not in html


def test_core_runs_the_query_beside_the_others_and_stores_the_text():
    core = (ROOT / "justdata/apps/bizsight/core.py").read_text(encoding='utf-8')
    assert 'start_lmi_info(' in core and "'lmi_definition': lmi_definition" in core
    assert "'lmi_info': lmi_definition.get('info')" in core
    bp = (ROOT / "justdata/apps/bizsight/blueprint.py").read_text(encoding='utf-8')
    assert "'lmi_definition': stored.get('lmi_definition')" in bp


def test_narrative_fact_is_added():
    from justdata.apps.bizsight.ai_analysis import THRESHOLDS, build_facts
    before = list(THRESHOLDS)
    fs = build_facts({'county_summary_table': COUNTY_SUMMARY, 'lmi_info': INFO}, 'Montgomery County',
                     'Maryland', [2021, 2025])
    assert fs.get('lmi.area_mfi').display == '$165,100'
    assert THRESHOLDS == before  # the module list is not extended
