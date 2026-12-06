"""LendSight lender names and lender-type labels (QA round 2, 2026-12-04).

Names: report tables show the full lender name. The old cleanup cut names
over 30 characters to first word plus last word ("MANUFACTURERS AND TRADERS
TRUST CO" became "MANUFACTURERS CO"), which changes the lender.

Types: Jay's lender-type rule (2026-11-09) uses "Bank or Affiliate",
"Mortgage Company" and "Credit Union" on every surface.
"""
from pathlib import Path

import pandas as pd

from justdata.apps.lendsight.report_builder.formatting import (
    abbreviate_long_lender_name,
    clean_mortgage_data,
    lender_type_label,
    map_lender_type,
)

ROOT = Path(__file__).resolve().parents[3]
LONG = "MANUFACTURERS AND TRADERS TRUST COMPANY"


def test_clean_mortgage_data_keeps_the_full_lender_name():
    df = clean_mortgage_data(pd.DataFrame({"lender_name": [LONG.lower(), "AMERICAN PACIFIC MORTGAGE CORPORATION"]}))
    # Proper case for display (2026-12-06), full name kept
    assert list(df["lender_name"]) == ["Manufacturers and Traders Trust Company", "American Pacific Mortgage Corporation"]


def test_abbreviation_never_drops_words():
    short = abbreviate_long_lender_name(LONG, 25)
    assert short == "MANUFACTURERS AND TRADERS TRUST CO"
    assert len(short.split()) == len(LONG.split())


def test_lender_type_labels():
    assert lender_type_label("Bank or Affiliate") == "Bank or Affiliate"
    assert lender_type_label("Mortgage Company") == "Mortgage Company"
    assert lender_type_label("Credit Union") == "Credit Union"
    # DataExplorer still groups on the short internal keys.
    assert map_lender_type("Bank or Affiliate") == "Bank"
    assert map_lender_type("Mortgage Company") == "Mortgage"


def test_top_lenders_table_shows_the_labels():
    from justdata.apps.lendsight.report_builder.sections.top_lenders import create_top_lenders_detailed_table
    from justdata.apps.lendsight.report_builder.excel_export.top_lenders import create_top_lenders_table_for_excel
    cols = ["hispanic_originations", "black_originations", "white_originations", "asian_originations",
            "native_american_originations", "hopi_originations", "lmib_originations", "lmict_originations",
            "mmct_originations", "multi_racial_originations"]
    df = pd.DataFrame({
        "year": [2024, 2024], "lei": ["A", "B"], "lender_name": [LONG, "ROCKET MORTGAGE"],
        "lender_type": ["Bank or Affiliate", "Mortgage Company"],
        "total_originations": [10, 20], "loans_with_demographic_data": [10, 20],
        **{c: [1, 1] for c in cols}})
    web = create_top_lenders_detailed_table(df, [2024])
    assert set(web["Lender Type"]) == {"Bank or Affiliate", "Mortgage Company"}
    assert LONG in set(web["Lender Name"])
    xls = create_top_lenders_table_for_excel(df, [2024])
    assert set(xls["Lender Type"]) == {"Bank or Affiliate", "Mortgage Company"}


def test_filter_options_match_the_labels():
    html = (ROOT / "justdata/apps/lendsight/templates/partials/lendsight_report_template.html").read_text(encoding="utf-8")
    for label in ("Bank or Affiliate", "Mortgage Company", "Credit Union"):
        assert f'<option value="{label}">{label}</option>' in html
    assert 'value="Mortgage"' not in html and 'value="Bank"' not in html


def test_pdf_chart_labels_keep_every_word():
    src = (ROOT / "justdata/apps/lendsight/pdf_charts.py").read_text(encoding="utf-8")
    assert "str(r.get('Lender Name', ''))[:25]" not in src
