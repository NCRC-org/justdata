"""LendSight sections are written by code (Jay, 2026-12-04), so every section
the page and PDF show is filled even when the model is off or fails; only the
overview can come from the model (Workflow 13277127143 left Section 4 blank
whenever a combined AI call failed)."""

import inspect

from justdata.apps.lendsight.analysis import build_narratives

SECTION_KEYS = ("key_findings", "demographic_overview_discussion", "income_borrowers_discussion",
                "income_tracts_discussion", "minority_tracts_discussion", "income_neighborhood_discussion",
                "top_lenders_detailed_discussion", "market_concentration_discussion")


def _report():
    years = ["2023", "2024"]

    def table(rows):
        return [dict({"Metric": m, "Population Share (%)": p, "Change Over Time (2023-2024)": c},
                     **dict(zip(years, v))) for m, v, p, c in rows]
    total = ("Total Loans", ["1,000", "900"], "", "-10.0%")
    return {
        "demographic_overview": table([total, ("Black", ["10.0%", "9.0%"], "20.0%", "-1.0pp")]),
        "income_borrowers": table([total, ("Low to Moderate Income Borrowers", ["30.0%", "28.0%"], "40.0%", "-2.0pp")]),
        "income_tracts": table([total, ("Low to Moderate Income Census Tracts", ["20.0%", "21.0%"], "25.0%", "+1.0pp")]),
        "minority_tracts": table([total, ("Majority Minority Census Tracts", ["40.0%", "41.0%"], "45.0%", "+1.0pp")]),
        "top_lenders_detailed": [{"Lender Name": "LENDER A", "Lender Type": "Bank or Affiliate", "Total Loans": "120"}],
        "market_concentration": [{"Loan Purpose": "All Loans", "2023": 812.4, "2024": 905.6}],
    }


def test_every_section_is_written_without_the_model():
    out = build_narratives(_report(), ["Cook County, Illinois"], [2023, 2024], analyzer=None)
    for key in SECTION_KEYS:
        assert out[key].strip(), key
    assert out["overview_source"] == "template" and out["overview"].strip()
    assert out["trends_analysis"] == ""          # the PDF-only Trends Analysis is gone
    assert "906" in out["market_concentration_discussion"]   # HHI as the page rounds it


def test_core_has_no_per_section_model_calls():
    import justdata.apps.lendsight.core as core
    src = inspect.getsource(core.run_analysis)
    assert "build_narratives(" in src
    for gone in ("generate_all_table_discussions", "generate_key_findings", "generate_trends_analysis",
                 "generate_table_narrative"):
        assert gone not in src, gone
