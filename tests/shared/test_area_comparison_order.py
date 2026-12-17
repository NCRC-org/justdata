"""Stored reports can return comparison rows with their keys sorted
alphabetically (National before State). Every table and sheet must still read
Change, County, Metro, State, National (Jay, 2026-12-10; found on Miami-Dade
PDFs from the testing site)."""

from justdata.shared.pdf.area_comparison_table import build_area_comparison_table
from justdata.shared.reporting.area_comparison import ordered_rows

ALPHA = [{"% Change Since 2021": 5.8, "County (2025)": 187643, "Metric": "Total Loans",
          "Metro (2025)": 195069, "National (2025)": 8567144, "State (2025)": 903333}]
SHARED = ["Metric", "% Change Since 2021", "County (2025)", "Metro (2025)", "State (2025)", "National (2025)"]


def test_ordered_rows_puts_state_before_national():
    assert list(ordered_rows(ALPHA)[0]) == SHARED


def test_pdf_table_ignores_the_stored_key_order():
    table, ok = build_area_comparison_table(ALPHA, lambda m, c, v: str(v))
    assert ok
    heads = [getattr(c, "text", c) for c in table._cellvalues[1]]
    assert heads[2:] == ["County", "Metro", "State", "National"]
    assert table._cellvalues[2][4] == "903333" and table._cellvalues[2][5] == "8567144"


def test_bizsight_excel_sheet_ignores_the_stored_key_order(tmp_path):
    import pandas as pd
    from openpyxl import load_workbook
    from justdata.apps.bizsight.excel_export import write_comparison
    path = tmp_path / "b.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        write_comparison(w, pd.DataFrame(ALPHA), "Comparison - Number")
    row = [c.value for c in load_workbook(path)["Comparison - Number"][1]]
    assert row[2:] == ["County (2025)", "Metro (2025)", "State (2025)", "National (2025)"]


def test_branchsight_and_lendsight_sheets_ignore_the_stored_key_order(tmp_path):
    from openpyxl import Workbook, load_workbook
    from justdata.apps.branchsight.comparison import add_comparison_sheet
    from justdata.apps.lendsight.comparison import write_comparison_sheet
    path = tmp_path / "br.xlsx"
    wb = Workbook(); wb.active.title = "Section 1- Summary"; wb.save(path)
    add_comparison_sheet(str(path), {"comparison": {"rows": ALPHA, "year": 2025}})
    ws = [s for s in load_workbook(path).worksheets if "Comparison" in s.title][0]
    assert [c.value for c in ws[1]][2:6] == ["County (2025)", "Metro (2025)", "State (2025)", "National (2025)"]
    wb = Workbook()
    assert write_comparison_sheet(wb, {"comparison": ALPHA, "comparison_info": {}}, 1, "Section 3 - Comparison")
    assert [c.value for c in wb["Section 3 - Comparison"][1]][2:6] == \
        ["County (2025)", "Metro (2025)", "State (2025)", "National (2025)"]


def test_change_cell_draws_a_sparkline_from_the_trend():
    """Jay, 2026-12-10: the change column carries a sparkline of the county's
    values by year, LendSight's colors, with the change figure kept."""
    from reportlab.graphics.shapes import Drawing
    trend = {"Total Loans": [177000, 180000, 185000, 186000, 187643]}
    table, _ = build_area_comparison_table(ALPHA, lambda m, c, v: str(v), trend=trend)
    cell = table._cellvalues[2][1]
    assert isinstance(cell, Drawing)
    assert any(getattr(s, "text", "") == "+5.8%" for s in cell.contents)
    # No trend (or one year): the figure alone.
    table, _ = build_area_comparison_table(ALPHA, lambda m, c, v: str(v), trend={"Total Loans": [1]})
    assert table._cellvalues[2][1] == "+5.8%"


def test_branchsight_trend_uses_table_one_by_year():
    from justdata.apps.branchsight.comparison import build_comparison
    summary = [{"Variable": "Total Branches", "2022": 590, "2026": 585},
               {"Variable": "LMI Only Branches", "2022": 10, "2026": 0},
               {"Variable": "MMCT Only Branches", "2022": 440, "2026": 438},
               {"Variable": "Both LMICT/MMCT Branches", "2022": 110, "2026": 115}]
    sums = {"county_total": 585, "county_lmi_only": 0, "county_mmct_only": 438, "county_both": 115,
            "national_total": 75859, "national_lmi_only": 9300, "national_mmct_only": 9800, "national_both": 9000,
            "state_total": 4283, "state_lmi_only": 430, "state_mmct_only": 940, "state_both": 570}
    comp = build_comparison(sums, summary, [2022, 2026], "Miami-Dade County, Florida", "12086")
    trend = comp["trend"]
    assert trend["Total Branches"] == [590, 585]
    assert round(trend[[k for k in trend if "Majority-Minority, Middle" in k][0]][0], 1) == round(440 / 590 * 100, 1)


def test_row_names_drop_their_base_on_page_and_pdf():
    """Jay, 2026-12-10: the metric column shows short names; the bases go in
    the source line."""
    from justdata.shared.reporting.area_comparison import short_metric
    assert short_metric("Black (% of Loans with Demographic Data)") == "Black"
    assert short_metric("Loans to Low Income Tracts (% of Classified Loans)") == "Loans to Low Income Tracts"
    assert short_metric("Total Loans") == "Total Loans"
    rows = [{"Metric": "Black (% of Loans with Demographic Data)", "County (2025)": 19.8, "National (2025)": 8.0}]
    table, _ = build_area_comparison_table(rows, lambda m, c, v: str(v))
    assert table._cellvalues[2][0].text == "Black"


def test_same_thing_same_name_in_all_three_apps():
    from justdata.shared.reporting.area_comparison import short_metric
    assert short_metric("Low to Moderate Income Borrowers (% of Loans with Reported Income)") == "LMI Borrowers"
    assert short_metric("Majority Minority Census Tracts (% of Loans)") == "Majority-Minority Census Tracts"
    assert short_metric("Total loan amount") == "Total Loan Amount"
