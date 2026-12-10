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
