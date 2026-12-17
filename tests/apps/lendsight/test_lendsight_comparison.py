"""LendSight Section 3: the county beside the rest of its metro, its state and
the nation (Jay, 2026-12-10), on the comparison the Sight apps share."""

from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

from justdata.apps.lendsight import comparison as C
from justdata.apps.lendsight import report_sql
from justdata.apps.lendsight.comparison_narrative import add_comparison_facts, comparison_claims
from justdata.apps.lendsight.data_utils import COMPARISON_AREAS, COMPARISON_MEASURES, comparison_sql
from justdata.shared.analysis.narrative.facts import FactSet
from justdata.shared.reporting.area_comparison import METRO_SELECT

ROOT = Path(__file__).resolve().parents[3]
YEARS = [2021, 2022, 2023, 2024, 2025]
TAMPA = {"cbsa_code": "45300", "cbsa_name": "Tampa-St. Petersburg-Clearwater, FL", "metro_micro": "1"}
DC_METRO = {"cbsa_code": "47900", "cbsa_name": "Washington-Arlington-Alexandria, DC-VA-MD-WV", "metro_micro": "1"}


def counts(total, demo=None, black=0, income=None, lmi=0, tracts=0, mmct=0):
    """One area's counts, keyed like mortgage_report.sql's columns."""
    demo = int(total * 0.9) if demo is None else demo
    income = int(total * 0.95) if income is None else income
    return {"total": total, "loans_with_demographic_data": demo, "black_originations": black,
            "hispanic_originations": int(demo * 0.3), "asian_originations": int(demo * 0.05),
            "white_originations": int(demo * 0.5), "native_american_originations": 3, "hopi_originations": 1,
            "multi_racial_originations": 6, "income_reported_originations": income,
            "low_income_borrower_reported_originations": lmi // 3,
            "moderate_income_borrower_reported_originations": lmi - lmi // 3,
            "low_income_tract_originations": tracts // 4, "moderate_income_tract_originations": tracts - tracts // 4,
            "mmct_originations": mmct}


def query_row(metro=TAMPA, others=3, county=None, metro_counts=None):
    row = dict(metro or {}, other_counties=others if metro else 0)
    for area, c in (("county", county or counts(10000, black=900, lmi=2850, tracts=2000, mmct=4000)),
                    ("metro", metro_counts or counts(20000, black=1000, lmi=4750, tracts=3000, mmct=6000)),
                    ("state", counts(200000, black=15000, lmi=38000, tracts=40000, mmct=80000)),
                    ("national", counts(3000000, black=200000, lmi=800000, tracts=600000, mmct=1000000))):
        row.update({f"{area}_{k}": v for k, v in c.items()})
    return row


def first_year_frame():
    """The report's own rows for the first year (raw_data), two lenders."""
    a, b = counts(6000, black=600, lmi=2000, tracts=1000, mmct=2000), counts(6000, black=300, lmi=1000, tracts=1000, mmct=1000)
    rows = []
    for c in (a, b):
        r = {k: v for k, v in c.items() if k != "total"}
        r.update({"year": 2021, "total_originations": c["total"]})
        rows.append(r)
    return pd.DataFrame(rows)


def built(county="Hillsborough County, Florida", **kw):
    return C.build_comparison(query_row(**kw), first_year_frame(), county, YEARS, ["purchase"])


def test_metro_column_sits_between_county_and_state():
    rows = built()["comparison"]
    assert list(rows[0]) == ["Metric", "% Change Since 2021", "County (2025)", "Metro (2025)", "State (2025)",
                             "National (2025)"]
    total = rows[0]
    assert total["Metric"] == "Total Loans" and total["County (2025)"] == 10000 and total["Metro (2025)"] == 20000
    # Total change in percent: 12,000 loans in 2021 to 10,000.
    assert total["% Change Since 2021"] == pytest.approx(-16.6667, abs=1e-3)


def test_dc_has_no_state_column_and_keeps_its_metro():
    out = built("District of Columbia, District of Columbia", metro=DC_METRO, others=24)
    assert list(out["comparison"][0]) == ["Metric", "% Change Since 2021", "County (2025)", "Metro (2025)",
                                          "National (2025)"]
    info = out["comparison_info"]
    assert info["dc"] and info["title"] == "Section 3: DC, Metro and National Comparison"
    assert info["metro_note"] == ("Metro: the other 24 counties of the Washington-Arlington-Alexandria, "
                                  "DC-VA-MD-WV metro area, not counting DC.")
    assert info["intro"].startswith("This table compares home lending in Washington, DC, in 2025 with the rest of "
                                    "its metro area and the nation. DC is its own state, so the table has no state "
                                    "column.")
    assert "DC's own change since 2021" in info["intro"]


def test_no_metro_column_without_a_cbsa():
    out = built("Newton County, Texas", metro=None)
    assert list(out["comparison"][0]) == ["Metric", "% Change Since 2021", "County (2025)", "State (2025)",
                                          "National (2025)"]
    assert out["comparison_info"]["metro"] is None and out["comparison_info"]["metro_note"] == ""
    assert out["comparison_info"]["title"] == "Section 3: County, State and National Comparison"
    assert "Metro" not in out["comparison_info"]["intro"]
    # A CBSA whose other counties made no loans: no column either.
    assert "Metro (2025)" not in built(metro_counts=counts(0))["comparison"][0]


def test_all_seven_race_rows_and_the_three_indicators():
    labels = [r["Metric"] for r in built()["comparison"]]
    assert labels == ["Total Loans"] + [f"{g} (% of Loans with Demographic Data)" for g in (
        "Hispanic", "Black", "Asian", "White", "Native American", "Hawaiian/Pacific Islander", "Multi-Racial")] + [
        "Low to Moderate Income Borrowers (% of Loans with Reported Income)",
        "Low to Moderate Income Census Tracts (% of Loans)", "Majority Minority Census Tracts (% of Loans)"]
    # Every share row is labeled with "%", so the change is in points.
    assert all("%" in l for l in labels[1:]) and "%" not in labels[0]


def test_shares_use_section_one_and_two_denominators():
    rows = {r["Metric"]: r for r in built()["comparison"]}
    black = rows["Black (% of Loans with Demographic Data)"]
    assert black["County (2025)"] == pytest.approx(900 / 9000 * 100)      # loans with race or ethnicity data
    assert black["% Change Since 2021"] == pytest.approx(10.0 - 900 / 10800 * 100)   # points
    lmib = rows["Low to Moderate Income Borrowers (% of Loans with Reported Income)"]
    assert lmib["County (2025)"] == pytest.approx(2850 / 9500 * 100)      # low + moderate over reported income
    assert rows["Low to Moderate Income Census Tracts (% of Loans)"]["County (2025)"] == pytest.approx(20.0)
    assert rows["Majority Minority Census Tracts (% of Loans)"]["County (2025)"] == pytest.approx(40.0)
    # No loan with race or ethnicity data: no share (a dash), never a share of all loans.
    assert C.shares(dict(counts(100, demo=0, black=10)))["Black (% of Loans with Demographic Data)"] is None


def test_report_sql_reads_the_template_conditions():
    sql = report_sql.report_template()
    m = report_sql.measures(sql)
    assert m["black_originations"] == "h.is_black"
    assert m["income_reported_originations"].startswith("h.income > 0 AND (h.is_low_income_borrower OR")
    where = report_sql.loan_filter(sql, 2025, "purchase")
    assert "@county" not in where and "county_state" not in where and "h.activity_year = 2025" in where
    assert "h.action_taken = '1'" in where and "REGEXP_CONTAINS('purchase', r'purchase')" in where
    with pytest.raises(ValueError):
        report_sql.loan_filter(sql, 2025, "x' OR TRUE --")


def test_comparison_query_is_one_scan_with_the_report_conditions():
    sql = comparison_sql("Hillsborough County, Florida", "12057", 2025, ["purchase"])
    m = report_sql.measures(report_sql.report_template())
    for area in COMPARISON_AREAS:
        assert f"AS {area}_total" in sql
        for alias in COMPARISON_MEASURES:
            assert f"AND ({m[alias]})) AS {area}_{alias}" in sql
    assert METRO_SELECT in sql and "h.county_state = 'Hillsborough County, Florida'" in sql
    assert "SUBSTR(h.geoid5, 1, 2) = '12'" in sql and "LEFT JOIN members m" in sql
    # One FROM over HMDA (the income-corrected de_hmda), one year.
    assert sql.count("`justdata-ncrc.dataexplorer.de_hmda`") == 1 and "h.activity_year = 2025" in sql


def test_claims_name_the_metro_and_skip_small_groups():
    out = built()
    out["comparison_info"]["county_n"]["Black (% of Loans with Demographic Data)"] = 29
    fs = FactSet("lendsight", "Hillsborough County, Florida", YEARS)
    add_comparison_facts(fs, out, "Hillsborough County, Florida")
    claims = {c.id: c.variants[0] for c in comparison_claims(fs)}
    assert claims["compare.total"].startswith("Lenders made 10,000 home loans in Hillsborough County, Florida, "
                                              "in 2025, against 20,000 in the rest of the Tampa-St. "
                                              "Petersburg-Clearwater, FL metro area, 200,000 in Florida and "
                                              "3,000,000 nationwide.")
    assert not any("Black borrowers" in c for c in claims.values())     # 29 loans: no claim
    lmi = next(c for c in claims.values() if "low- and moderate-income borrowers" in c)
    assert "the rest of the Tampa-St. Petersburg-Clearwater, FL metro area" in lmi and "in Florida" in lmi


def test_lead_in_wording():
    intro = built()["comparison_info"]["intro"]
    assert intro.startswith("This table compares home lending in Hillsborough County, Florida, in 2025 with the "
                            "rest of its metro area, the state and the nation.")
    assert "home purchase loans that lenders made on owner-occupied, site-built homes" in intro
    assert "Metro: the other 3 counties of the Tampa-St. Petersburg-Clearwater, FL metro area" in intro
    assert "FFIEC census tract data" in intro and "HMDA" in intro
    assert ", and the nation" not in intro and "—" not in intro
    assert C._purposes(None) == "home purchase, refinance and home equity loans"
    assert C._purposes(["refinance", "purchase"]) == "home purchase loans and refinance and cash-out refinance loans"


def test_excel_sheet_in_shared_order_with_number_formats(tmp_path):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    path = tmp_path / "ls.xlsx"
    report = dict(built(), demographic_overview=pd.DataFrame([{"Metric": "Total Loans", "2025": "10,000"}]),
                  top_lenders_detailed=pd.DataFrame([{"Lender Name": "Example Bank", "Total Loans": 10}]))
    save_mortgage_excel_report(report, str(path), {"years": YEARS, "counties": ["Hillsborough County, Florida"]})
    wb = load_workbook(path)
    names = wb.sheetnames
    assert names.index("Section 3 - Comparison") == names.index("Section 1 - Demographic Overvie") + 1
    assert names.index("Section 3 - Comparison") < names.index("Section 4 - Top Lenders (2025)")
    ws = wb["Section 3 - Comparison"]
    assert [c.value for c in ws[1]] == ["Metric", "Change Since 2021", "County (2025)", "Metro (2025)",
                                        "State (2025)", "National (2025)"]
    assert ws["C2"].number_format == "#,##0" and ws["C3"].number_format == "0.0"
    assert ws["B2"].number_format.startswith('+0.0"%"') and ws["B3"].number_format.startswith('+0.0"pp"')
    notes = [ws.cell(row=r, column=1).value or "" for r in range(13, ws.max_row + 1)]
    assert any("Metro: the other 3 counties" in n for n in notes)
    methods = [c.value for c in wb["Methods and Definitions"]["B"] if c.value]
    assert C.COMPARISON_METHOD in methods and any(str(v).startswith("Metro: the other 3") for v in methods)


def test_page_pdf_and_methods_carry_section_three():
    page = (ROOT / "justdata/apps/lendsight/templates/lendsight_analysis.html").read_text(encoding="utf-8")
    assert page.index("js/area_comparison.js") < page.index("js/lendsight/ls_report.js")
    body = (ROOT / "justdata/apps/lendsight/templates/partials/lendsight_report_template.html").read_text(encoding="utf-8")
    assert body.index('id="lsSection2"') < body.index('id="lsComparisonTable"') < body.index("Section 4: Top Lenders")
    assert "Section 5: Market Concentration" in body
    methods = (ROOT / "justdata/apps/lendsight/templates/partials/lendsight_methods.html").read_text(encoding="utf-8")
    assert C.COMPARISON_METHOD in methods
    js = (ROOT / "justdata/shared/web/static/js/lendsight/ls_report.js").read_text(encoding="utf-8")
    assert "AreaComparison.renderTable" in js and "ai.comparison_discussion" in js and "info.intro" in js
    pdf = (ROOT / "justdata/apps/lendsight/pdf_report.py").read_text(encoding="utf-8")
    assert "build_area_comparison_table(" in pdf and "_narrative_for('comparison_discussion')" in pdf
    assert pdf.index("SECTION 3: COUNTY, METRO") < pdf.index("Section 4: Top Mortgage Lenders") < \
        pdf.index("Section 5: Market Concentration")


def _with_population(fs, shares):
    from justdata.shared.analysis.narrative.facts import Fact, fmt_pct, slug
    for group, pop in shares.items():
        fs.add(Fact(f"race.{slug(group)}.population", f"{group}, population share", pop, fmt_pct(pop), "pct"))


def test_narrative_names_only_groups_of_one_percent_or_more_of_the_population():
    """Jay, 2026-12-10: no narrative about a group under 1% of the county's
    population (census); the table still shows all seven."""
    from justdata.apps.lendsight.analysis import narrated_race
    out = built()
    fs = FactSet("lendsight", "Hillsborough County, Florida", YEARS)
    add_comparison_facts(fs, out, "Hillsborough County, Florida")
    _with_population(fs, {"Hispanic": 31.0, "Black": 16.0, "Asian": 4.5, "White": 45.0,
                          "Native American": 0.2, "Hawaiian/Pacific Islander": 0.1, "Multi-Racial": 1.0})
    text = " ".join(c.variants[0] for c in comparison_claims(fs))
    assert "Black borrowers" in text and "Hispanic borrowers" in text and "multiracial borrowers" in text
    assert "Native American" not in text and "Pacific Islander" not in text
    assert narrated_race(fs, "multi_racial") and not narrated_race(fs, "native_american")
    # No census share: the group is not named.
    assert not narrated_race(FactSet("lendsight", "X", YEARS), "black")
    assert len(out["rows"] if "rows" in out else out["comparison"]) >= 11   # the table keeps every row


def test_scope_note_says_state_and_national_include_the_county():
    """State and National are whole areas and include the county; Metro leaves it out
    (Jay, 2026-12-13). The note is there whether or not the report has a Metro column."""
    from justdata.shared.reporting.area_comparison import comparison_wording
    assert comparison_wording(False, None, 'this county')['scope_note'] == 'State and National include this county.'
    assert comparison_wording(True, None, 'DC')['scope_note'] == 'National includes DC.'
    metro = {'kind': 'metro', 'name': 'Orlando-Kissimmee-Sanford, FL', 'other_counties': 3}
    w = comparison_wording(False, metro, 'this county')
    assert 'not counting this county' in w['metro_note'] and w['scope_note'].startswith('State and National include')
