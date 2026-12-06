"""BizSight PDF and Excel fixes from QA round 2 (2026-12-04).

- The PDF tract income lines printed dollar rows as percents
  ("Amount to LMI Tracts: 2025: 1820000.0%").
- The PDF kept one AI narrative per section (4 of the page's 7).
- The Excel "Top Lenders - Amount" sheet was ordered by loan count.
- The comparison "% Change Since" column showed the relative change of the
  counts behind a share row ("+29.4%" while the share fell 5.0 points).
"""
import io

import pandas as pd
import pytest
from openpyxl import load_workbook

from justdata.apps.bizsight.pdf_report import generate_bizsight_pdf
from justdata.apps.bizsight.excel_export import save_bizsight_excel_report
from justdata.apps.bizsight.report_builder import create_comparison_table

YEARS = ["2021", "2025"]

COUNTY_SUMMARY = [
    {"Variable": "Total Loans", "2021": 1000, "2025": 1200},
    {"Variable": "Loans to LMI Tracts (% of Classified Loans)", "2021": 20.0, "2025": 22.5},
    {"Variable": "Total loan amount", "2021": 50_000_000, "2025": 61_000_000},
    {"Variable": "Amount to LMI Tracts (% of Classified Amount)", "2021": 18.0, "2025": 19.0},
    {"Variable": "Amount to LMI Tracts", "2021": 1_500_000, "2025": 1_820_000},
]

NARRATIVES = {
    "county_summary_number_discussion": "Narrative one county number.",
    "county_summary_amount_discussion": "Narrative two county amount.",
    "comparison_number_discussion": "Narrative three comparison number.",
    "comparison_amount_discussion": "Narrative four comparison amount.",
    "top_lenders_number_discussion": "Narrative five lenders number.",
    "top_lenders_amount_discussion": "Narrative six lenders amount.",
    "hhi_trends_discussion": "Narrative seven market concentration.",
}

LENDERS = [  # ordered by loan count, as the report stores them
    {"Lender Name": "MANY SMALL LOANS BANK", "Num Total": 500, "Amt Total": 2_000_000},
    {"Lender Name": "FEW LARGE LOANS BANK", "Num Total": 50, "Amt Total": 9_000_000},
    {"Lender Name": "MIDDLE BANK", "Num Total": 100, "Amt Total": 5_000_000},
]


def _county_df():
    def year(y, n_under, n_mid, n_big, low, mod, midu):
        return {"year": y, "num_under_100k": n_under, "num_100k_250k": n_mid, "num_250k_1m": n_big,
                "amt_under_100k": n_under * 10.0, "amt_100k_250k": n_mid * 150.0, "amt_250k_1m": n_big * 500.0,
                "numsbrev_under_1m": n_under, "amtsbrev_under_1m": n_under * 10.0,
                "low_income_loans": low, "moderate_income_loans": mod, "midu_income_loans": midu,
                "low_income_amount": low * 10.0, "moderate_income_amount": mod * 10.0,
                "midu_income_amount": midu * 10.0}
    # Under-$100K loans rise 400 -> 450 (+12.5%) while their share falls 40% -> 30%.
    return pd.DataFrame([year("2021", 400, 300, 300, 100, 100, 800),
                         year("2025", 450, 500, 550, 150, 150, 1200)])


def _baseline():
    return {"total_loans": 1000, "total_amount": 4000 + 45000 + 150000, "num_under_100k": 400,
            "num_100k_250k": 300, "num_250k_1m": 300, "numsb_under_1m": 400,
            "low_income_loans": 100, "moderate_income_loans": 100, "middle_income_loans": 0,
            "upper_income_loans": 800, "low_income_amount": 1000.0, "moderate_income_amount": 1000.0,
            "middle_income_amount": 0.0, "upper_income_amount": 8000.0, "lmi_tract_loans": 200,
            "amt_under_100k": 4000.0, "amt_100k_250k": 45000.0, "amt_250k_1m": 150000.0,
            "amtsb_under_1m": 4000.0}


def _comparison():
    return create_comparison_table(_county_df(), {}, {}, county_baseline_data=_baseline(),
                                   year=2025, baseline_year=2021)


def test_share_rows_change_in_percentage_points():
    df = _comparison().set_index("Metric")
    change = df["% Change Since 2021"]
    assert change["Loans Under $100K (% of Total)"] == pytest.approx(30.0 - 40.0)
    assert change["Loans to Low Income Tracts (% of Classified Loans)"] == pytest.approx(10.0 - 10.0)
    # Totals keep the relative change: 1,000 -> 1,500 loans is +50%.
    assert change["Total Loans"] == pytest.approx(50.0)


def _result():
    return {
        "county_summary_table": COUNTY_SUMMARY,
        "comparison_table": _comparison().to_dict("records"),
        "top_lenders_table": LENDERS,
        "hhi_by_year": [{"year": 2021, "hhi_value": 900, "concentration_level": "Competitive"},
                        {"year": 2025, "hhi_value": 950, "concentration_level": "Competitive"}],
        "ai_insights": NARRATIVES,
    }


@pytest.fixture(scope="module")
def pdf_text():
    # pypdf is a local test aid, not in requirements.txt; CI skips the PDF text checks.
    PdfReader = pytest.importorskip("pypdf").PdfReader
    buf = generate_bizsight_pdf(_result(), {"county_data": {"name": "Test County, Kentucky"},
                                            "years": YEARS, "county_name": "Test County"})
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(buf.getvalue())).pages)
    return " ".join(text.split())


def test_pdf_tract_income_amounts_are_dollars(pdf_text):
    assert "1820000.0%" not in pdf_text
    assert "Amount to LMI Tracts: 2025: $1.8M, 2021: $1.5M" in pdf_text
    assert "Loans to LMI Tracts (% of Classified Loans): 2025: 22.5%" in pdf_text


def test_pdf_has_every_narrative_in_page_order(pdf_text):
    positions = [pdf_text.find(n.rstrip(".")) for n in NARRATIVES.values()]
    assert all(p >= 0 for p in positions), positions
    assert positions == sorted(positions)


def test_pdf_comparison_change_labels_pp(pdf_text):
    assert "-10.0pp" in pdf_text
    assert "+50.0%" in pdf_text


def test_excel_amount_sheet_ranks_by_dollars_and_labels_pp(tmp_path):
    path = tmp_path / "bizsight.xlsx"
    save_bizsight_excel_report(_result(), str(path), {"county_name": "Test County", "years": [2021, 2025]})
    wb = load_workbook(path)
    amount = wb["Top Lenders - Amount (2025)"]
    assert [amount.cell(row=r, column=1).value for r in range(2, 5)] == [
        "FEW LARGE LOANS BANK", "MIDDLE BANK", "MANY SMALL LOANS BANK"]
    number = wb["Top Lenders - Number (2025)"]
    assert number.cell(row=2, column=1).value == "MANY SMALL LOANS BANK"
    comp = wb["Comparison - Number"]
    headers = [c.value for c in comp[1]]
    col = headers.index("Change Since 2021") + 1
    rows = {comp.cell(row=r, column=1).value: comp.cell(row=r, column=col) for r in range(2, comp.max_row + 1)}
    assert rows["Loans Under $100K (% of Total)"].number_format.startswith('+0.0"pp"')
    assert rows["Loans Under $100K (% of Total)"].value == pytest.approx(-10.0)
    assert rows["Total Loans"].number_format.startswith('+0.0"%"')
