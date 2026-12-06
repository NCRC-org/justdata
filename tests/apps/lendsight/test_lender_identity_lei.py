"""LendSight aggregates lenders by LEI, never by name (P1, lender identity).

Fixture: HMDA originations on the report's filters, one row per county, year
and LEI, for Cook County, IL (17031) and Marion County, IN (18097),
2023-2025, with each LEI's panel city and state (lendsight.lenders18).
Marion has two same-named pairs that both lend there in 2024: Citizens Bank
(Mooresville, IN and Providence, RI) and First Financial Bank (Terre Haute,
IN and Cincinnati, OH).

"Before" is the old method, grouping on the cleaned name; "after" is the
report's method. The pinned values are the before/after figures reported
with the fix, except that "before" now groups on the full cleaned name: the
cleanup stopped cutting names over 30 characters on 2026-12-04, so a few
names that the cut had merged now count separately (Cook 2023 749 -> 752,
Cook 2025 604 -> 606, Marion 2023 444 -> 445).
"""
from pathlib import Path

import pandas as pd
import pytest

from justdata.apps.lendsight.report_builder.excel_export.top_lenders import (
    create_top_lenders_by_year_table_for_excel,
)
from justdata.apps.lendsight.report_builder.formatting import apply_lender_names, clean_mortgage_data
from justdata.apps.lendsight.report_builder.sections.concentration import (
    calculate_mortgage_hhi,
    calculate_mortgage_hhi_for_year,
    statewide_market_concentration,
)
from justdata.apps.lendsight.report_builder.sections.summaries import (
    create_lender_summary,
    create_mortgage_county_summary,
)
from justdata.shared.reporting.lender_identity import display_names, place

FIXTURE = Path(__file__).parent / "fixtures" / "hmda_lender_counties.csv"
ROOT = Path(__file__).resolve().parents[3] / "justdata" / "apps" / "lendsight"
YEARS = [2023, 2024, 2025]

# (county, year): (HHI before, HHI after, lenders before, lenders after)
EXPECTED = {
    ("17031", 2023): (229.69, 229.68, 752, 756),
    ("17031", 2024): (284.32, 284.32, 594, 595),
    ("17031", 2025): (282.86, 282.86, 606, 609),
    ("18097", 2023): (188.52, 188.21, 445, 450),
    ("18097", 2024): (209.83, 209.74, 394, 396),
    ("18097", 2025): (218.21, 218.13, 379, 381),
}


@pytest.fixture(scope="module")
def rows():
    return pd.read_csv(FIXTURE, dtype={"geoid5": str, "lei": str})


@pytest.fixture(scope="module")
def hq(rows):
    out = {}
    for r in rows.drop_duplicates("lei").itertuples():
        where = place(r.hq_city if isinstance(r.hq_city, str) else None,
                      r.hq_state if isinstance(r.hq_state, str) else None)
        if where:
            out[r.lei] = where
    return lambda leis: {l: out[l] for l in leis if l in out}


def county(rows, geoid5, hq):
    df = rows[rows.geoid5 == geoid5].copy()
    df["county_state"] = geoid5
    for col in ("lmib_originations", "mmct_originations"):
        df[col] = 0
    df = clean_mortgage_data(df)
    return df, apply_lender_names(df, headquarters=hq)


@pytest.mark.parametrize("key", sorted(EXPECTED), ids=lambda k: f"{k[0]}-{k[1]}")
def test_hhi_and_lender_count_before_and_after(rows, hq, key):
    geoid5, year = key
    before_df, after_df = county(rows, geoid5, hq)
    before = calculate_mortgage_hhi_for_year(before_df[before_df.year == year].drop(columns=["lei"]), year)
    after = calculate_mortgage_hhi_for_year(after_df[after_df.year == year], year)
    hhi_b, hhi_a, n_b, n_a = EXPECTED[key]
    assert round(before["hhi"], 2) == hhi_b and before["total_lenders"] == n_b
    assert round(after["hhi"], 2) == hhi_a and after["total_lenders"] == n_a
    # After: one entry per LEI, and HHI from LEI-level shares.
    year_rows = after_df[after_df.year == year]
    assert n_a == year_rows["lei"].nunique()
    amounts = year_rows.groupby("lei")["total_loan_amount"].sum()
    amounts = amounts[amounts > 0]
    assert after["hhi"] == pytest.approx(((amounts / amounts.sum() * 100) ** 2).sum())


def test_same_named_lenders_get_their_headquarters(rows, hq):
    _, df = county(rows, "18097", hq)
    names = df.drop_duplicates("lei").set_index("lei")["lender_name"]
    assert names["549300CABYW2DE2UTD57"] == "CITIZENS BANK (Mooresville, IN)"
    assert names["DRMSV1Q0EKMEXLAU1P80"] == "CITIZENS BANK (Providence, RI)"
    assert names["549300E0S1LZYZ9QNX81"] == "FIRST FINANCIAL BANK (Terre Haute, IN)"
    assert names["MV4O55SH8HO6KQSGW013"] == "FIRST FINANCIAL BANK (Cincinnati, OH)"
    # Every LEI shows a name no other LEI in the report shows.
    assert names.is_unique


def test_top_lenders_and_lender_summary_are_one_row_per_lei(rows, hq):
    _, df = county(rows, "18097", hq)
    latest = df[df.year == 2024]
    summary = create_lender_summary(df, [2024])
    assert len(summary) == latest["lei"].nunique()
    citizens = summary[summary["Lender Name"].str.startswith("CITIZENS BANK (")]
    assert len(citizens) == 2
    hhi = calculate_mortgage_hhi(df[df.year <= 2024])
    assert len({l["lender_name"] for l in hhi["top_lenders"]}) == len(hhi["top_lenders"])
    by_year = create_top_lenders_by_year_table_for_excel(df, YEARS)
    assert by_year["Lender Name"].is_unique


def test_county_summary_counts_leis(rows, hq):
    _, cook = county(rows, "17031", hq)
    _, marion = county(rows, "18097", hq)
    df = pd.concat([cook, marion])
    table = create_mortgage_county_summary(df, ["17031", "18097"], YEARS).set_index("County")
    assert table.loc["18097", "Number of Lenders"] == 381
    assert table.loc["17031", "Number of Lenders"] == 609


def test_failed_headquarters_lookup_shows_the_lei():
    df = pd.DataFrame({"year": [2024, 2024], "lei": ["A1", "B2"], "lender_name": ["PEOPLES BANK"] * 2})

    def broken(_):
        raise RuntimeError("panel unavailable")

    names = display_names(df, "lei", headquarters=broken, id_label="LEI")
    assert names == {"A1": "PEOPLES BANK (LEI A1)", "B2": "PEOPLES BANK (LEI B2)"}


def test_same_city_adds_the_lei():
    df = pd.DataFrame({"year": [2024, 2024], "lei": ["A1", "B2"], "lender_name": ["PEOPLES BANK"] * 2})
    names = display_names(df, "lei", headquarters=lambda ids: {i: "Tulsa, OK" for i in ids}, id_label="LEI")
    assert names == {"A1": "PEOPLES BANK (Tulsa, OK; LEI A1)", "B2": "PEOPLES BANK (Tulsa, OK; LEI B2)"}


def test_latest_year_name_is_shown():
    df = pd.DataFrame({"year": [2023, 2025], "lei": ["A1", "A1"], "lender_name": ["OLD NAME", "NEW NAME"]})
    assert display_names(df, "lei", id_label="LEI") == {"A1": "NEW NAME"}


def test_statewide_hhi_groups_by_lei():
    sql = (ROOT / "sql_templates" / "state_hhi_lender_amounts.sql").read_text()
    assert "    h.lei,\n" in sql and "GROUP BY h.activity_year, h.loan_purpose, h.lei" in sql
    fetched = [
        {"year": 2024, "loan_purpose": "1", "lei": "A1", "lender_name": "CITIZENS BANK", "total_loan_amount": 50},
        {"year": 2024, "loan_purpose": "1", "lei": "B2", "lender_name": "CITIZENS BANK", "total_loan_amount": 50},
    ]
    out = statewide_market_concentration(
        [{"geoid5": "18097", "county_state": "Marion County, Indiana"}], [2024], fetch=lambda *a: fetched)
    all_loans = next(r for r in out[0]["rows"] if r["Loan Purpose"] == "All Loans")
    assert all_loans["2024"] == pytest.approx(5000.0)  # two lenders at 50%, not one at 100%
