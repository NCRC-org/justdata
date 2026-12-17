"""LendSight small items (Jay, 2026-12-12): the race-data sentence under the Section 3
table, and the Excel Section 1 share formats."""

from pathlib import Path

import pytest
from openpyxl import load_workbook

from justdata.apps.lendsight import comparison as C
from .test_codex2_fixes import loan_rows
from .test_lendsight_comparison import DC_METRO, built, counts, query_row

ROOT = Path(__file__).resolve().parents[3]


def test_race_text_gives_all_four_columns():
    text = built()["comparison_info"]["race_text"]
    # county: 10,000 loans, 9,000 with data; metro 20,000 / 18,000; state 200,000 / 180,000; nation 3,000,000 / 2,700,000
    assert text.startswith("Shares are of loans with race and ethnicity data. "
                           "10.0% of loans (1,000) in the county have none and are excluded.")
    assert "10.0% (2,000) in the rest of the metro area" in text
    assert "10.0% (20,000) in the state" in text and "10.0% (300,000) in the nation" in text
    assert "—" not in text


def test_race_text_leaves_out_columns_that_do_not_exist():
    dc = built(county="District of Columbia", metro=DC_METRO)["comparison_info"]["race_text"]
    assert "in the state" not in dc and "in the nation" in dc
    none = built(metro=None)["comparison_info"]["race_text"]
    assert "metro area" not in none and "in the state" in none


def test_race_text_never_invents_a_figure():
    row = query_row()
    row["county_loans_with_demographic_data"] = 99999999  # more than the total: no usable count
    text = C.race_text(row, None, False)
    assert text == ("Shares are of loans with race and ethnicity data. "
                    "Loans with none are excluded for the county column.")
    row = query_row()
    row["state_loans_with_demographic_data"] = 99999999
    assert "in the state" not in C.race_text(row, {"cbsa_code": "1"}, False)


def test_race_text_zero_excluded():
    row = query_row(county=counts(1000, demo=1000))
    assert "No loans in the county lack race and ethnicity data." in C.race_text(row, None, False)


def test_page_pdf_pptx_and_excel_carry_the_sentence():
    js = (ROOT / "justdata/shared/web/static/js/lendsight/ls_report.js").read_text(encoding="utf-8")
    assert "info.race_text" in js
    tpl = (ROOT / "justdata/apps/lendsight/templates/partials/lendsight_report_template.html").read_text(encoding="utf-8")
    sec3 = tpl[tpl.index('id="lsSection3"'):tpl.index('lsComparisonNarrative')]
    assert 'href="#methods-race-data"' in sec3
    pdf = (ROOT / "justdata/apps/lendsight/pdf_report.py").read_text(encoding="utf-8")
    assert "cmp_info.get('race_text')" in pdf
    pptx = (ROOT / "justdata/apps/lendsight/pptx_slides.py").read_text(encoding="utf-8")
    assert "info['race_text']" in pptx


def test_excel_section_3_notes_carry_the_sentence(tmp_path):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    import pandas as pd
    path = tmp_path / "ls.xlsx"
    report = dict(built(), demographic_overview=pd.DataFrame([{"Metric": "Total Loans", "2025": "10,000"}]))
    save_mortgage_excel_report(report, str(path), {"years": [2021, 2025], "counties": ["Hillsborough County, Florida"]})
    ws = load_workbook(path)["Section 3 - Comparison"]
    notes = [str(ws.cell(row=r, column=1).value or "") for r in range(1, ws.max_row + 1)]
    assert any("in the county have none and are excluded" in n for n in notes)


def test_excel_section_1_race_rows_use_percent_formats(tmp_path):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    df = loan_rows({2021: dict(total=200, demo=180, white=90), 2025: dict(total=250, demo=225, white=100)})
    out = tmp_path / "ls.xlsx"
    save_mortgage_excel_report({"raw_data": df}, str(out), {"years": [2021, 2025], "counties": ["Loving County, Texas"]})
    wb = load_workbook(out)
    ws = wb[[s for s in wb.sheetnames if s.startswith("Section 1 ")][0]]
    headers = [c.value for c in ws[1]]
    seen = {"share": 0, "change": 0}
    for r in range(2, ws.max_row + 1):
        metric = ws.cell(row=r, column=1).value
        if metric is None:
            break
        for c, h in enumerate(headers, start=1):
            cell = ws.cell(row=r, column=c)
            if c == 1 or not isinstance(cell.value, (int, float)):
                continue
            h = str(h)
            if metric == "Total Loans":
                assert cell.number_format == ('0.0"%"' if h.startswith("Change") else "#,##0"), (metric, h)
            elif h.startswith("Change"):
                assert cell.number_format == C.PP_FORMAT, (metric, h)
                seen["change"] += 1
            else:
                assert cell.number_format == '0.0"%"', (metric, h)
                seen["share"] += 1
    assert seen["share"] > 0 and seen["change"] > 0


def test_lender_names_show_numbers_not_an_lei_when_no_id_label():
    import pandas as pd
    from justdata.shared.reporting.lender_identity import display_names

    df = pd.DataFrame({"lei": ["B2", "A1", "C3"], "lender_name": ["PEOPLES BANK", "PEOPLES BANK", "ONE BANK"]})
    names = display_names(df, "lei", id_label=None)
    assert names == {"A1": "Peoples Bank (1)", "B2": "Peoples Bank (2)", "C3": "One Bank"}
    same_city = display_names(df, "lei", headquarters=lambda ids: {i: "Tulsa, OK" for i in ids}, id_label=None)
    assert same_city["A1"] == "Peoples Bank (Tulsa, OK; 1)"
    assert same_city["B2"] == "Peoples Bank (Tulsa, OK; 2)"
    assert not any("LEI" in n for n in same_city.values())
