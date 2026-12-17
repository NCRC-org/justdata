"""BizSight's analysis years come from one place, config.SB_YEARS (ticket
13229487819; 2021 to 2025 from 2026-12-03, Jay's decision).

Every year the report names or filters on (comparison table, benchmarks, top
lenders, HHI, summary totals, the "% change since" baseline and the AI prompt
years) comes from the run's years, which sit inside SB_YEARS. A literal year in
the app's code would go stale the next time the window moves.
"""

import ast
import re
from pathlib import Path

import pandas as pd
import pytest

from justdata.apps.bizsight.config import BizSightConfig

ROOT = Path(__file__).resolve().parents[3]
APP = ROOT / "justdata" / "apps" / "bizsight"
JS = ROOT / "justdata" / "shared" / "web" / "static" / "js" / "bizsight"
YEAR = re.compile(r"\b20(0[7-9]|[12]\d|30)\b")
# Not analysis years: dates of changes, ticket numbers, and the Paycheck
# Protection Program's years (2020 and 2021), a fact about the data, and the
# copyright line.
ALLOWED = re.compile(r"\d{4}-\d{2}-\d{2}|PPP|Paycheck|Horizontal Merger Guidelines|Workflow \d+|ticket \d+|&copy;|©")


def test_config_window_is_2021_to_2025():
    assert BizSightConfig.SB_LATEST_YEAR == 2025
    assert BizSightConfig.SB_YEARS == [2021, 2022, 2023, 2024, 2025]
    assert BizSightConfig.DEFAULT_YEARS == BizSightConfig.SB_YEARS


def _python_year_literals(path):
    """Year-like numbers and strings in code, skipping comments and docstrings."""
    tree = ast.parse(path.read_text())
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
                docstrings.add(id(body[0].value))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or id(node) in docstrings:
            continue
        if isinstance(node.value, int) and not isinstance(node.value, bool) and 2007 <= node.value <= 2030:
            found.append((node.lineno, node.value))
        elif isinstance(node.value, str):
            for line in node.value.splitlines():
                if YEAR.search(ALLOWED.sub("", line)) and not ALLOWED.search(line):
                    found.append((node.lineno, line.strip()[:80]))
    return found


def test_no_literal_analysis_year_in_python_outside_config():
    offenders = {}
    for path in sorted(APP.rglob("*.py")):
        if path.name == "config.py":
            continue
        hits = _python_year_literals(path)
        if hits:
            offenders[str(path.relative_to(ROOT))] = hits
    assert not offenders, offenders


def test_no_literal_analysis_year_in_page_scripts_or_templates():
    offenders = []
    files = sorted(JS.glob("*.js")) + sorted((APP / "templates").rglob("*.html"))
    for path in files:
        for n, line in enumerate(path.read_text().splitlines(), 1):
            code = line.split("//")[0] if path.suffix == ".js" else line
            if YEAR.search(code) and not ALLOWED.search(code):
                offenders.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()[:80]}")
    assert not offenders, offenders


def test_comparison_columns_are_named_for_the_run_years():
    from justdata.apps.bizsight.report_builder import create_comparison_table
    county = pd.DataFrame([
        {"year": 2021, "num_under_100k": 80, "num_100k_250k": 10, "num_250k_1m": 10, "amt_under_100k": 1, "amt_100k_250k": 1, "amt_250k_1m": 1},
        {"year": 2025, "num_under_100k": 90, "num_100k_250k": 10, "num_250k_1m": 20, "amt_under_100k": 1, "amt_100k_250k": 1, "amt_250k_1m": 1},
    ])
    table = create_comparison_table(county, {}, {}, {"total_loans": 100}, year=2025, baseline_year=2021)
    # Change first, then the county, then wider areas nearest to farthest (Jay, 2026-12-10).
    assert list(table.columns) == ["Metric", "% Change Since 2021", "County (2025)", "State (2025)", "National (2025)"]
    first = table.iloc[0]
    assert first["County (2025)"] == 120 and first["% Change Since 2021"] == pytest.approx(20.0)
    # DC is its own state: no State column.
    dc = create_comparison_table(county, {}, {}, {"total_loans": 100}, year=2025, baseline_year=2021, include_state=False)
    assert list(dc.columns) == ["Metric", "% Change Since 2021", "County (2025)", "National (2025)"]


def test_narrative_names_the_run_years():
    """Every year the narrative names is a run year (sections are code from 2026-12-04)."""
    from justdata.apps.bizsight import ai_analysis
    years = BizSightConfig.SB_YEARS
    result = {"county_summary_table": [dict({"Variable": "Total Loans"}, **{str(y): 100 + i for i, y in enumerate(years)})],
              "comparison_table": [{"Metric": "Total Loans", f"County ({years[-1]})": 104}],
              "top_lenders_table": [{"Lender Name": "A BANK", "Num Total": 40, "Amt Total": 900000}],
              "hhi_by_year": [{"year": y, "hhi_value": 400 + y % 10} for y in years]}
    out = ai_analysis.build_narratives(result, "Cook County, Illinois", "Illinois", years)
    text = " ".join(v for v in out.values() if isinstance(v, str))
    assert str(years[-1]) in text and str(years[0]) in text
    named = {int(y) for y in re.findall(r"\b20\d\d\b", text)}
    assert named <= set(years), named


def test_default_request_uses_the_config_window(monkeypatch):
    from justdata.main.app import create_app
    import justdata.apps.bizsight.blueprint as bp
    seen = {}
    monkeypatch.setattr(bp, "lookup_cached_analysis", lambda app, params, *a, **k: seen.update(params) or None)
    monkeypatch.setattr(bp, "run_in_background", lambda work, **kw: None)
    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()
    with client.session_transaction() as s:
        s["user_type"] = "staff"
        s["firebase_user"] = {"uid": "t", "email": "t@example.org", "email_verified": True}
    resp = client.post("/bizsight/analyze", json={"county_data": {
        "county_fips": "031", "county_name": "Cook County", "geoid5": "17031",
        "name": "Cook County, Illinois", "state_fips": "17", "state_name": "Illinois"}})
    assert resp.status_code == 200
    assert seen["years"] == ",".join(map(str, BizSightConfig.SB_YEARS))


def test_years_listed_by_the_data_route_are_the_window_not_the_table():
    from justdata.apps.bizsight.data_utils import get_available_years, validate_year_range
    assert get_available_years() == BizSightConfig.SB_YEARS
    assert validate_year_range(2021, 2025)[0] and not validate_year_range(2020, 2024)[0]


def test_landing_and_launcher_labels_follow_the_window():
    from justdata.main.landing_content import DATA_INVENTORY
    from justdata.main.launcher_content import ANALYSIS_YEARS
    cra = next(d for d in DATA_INVENTORY if d["name"] == "CRA small business lending")
    assert cra["vintage"] == "2021 to 2025"
    assert ANALYSIS_YEARS["bizsight"] == "CRA 2021 to 2025"


def test_metro_column_sits_between_county_and_state_and_is_converted_to_dollars():
    """Rest of the metro (Jay, 2026-12-10): its own column after the county,
    built from BigQuery sums, and its amounts converted like the others."""
    import pandas as pd
    from justdata.apps.bizsight.money import report_to_dollars
    from justdata.apps.bizsight.report_builder import benchmarks_from_row, comparison_wording, create_comparison_table
    county = pd.DataFrame([
        {"year": 2025, "num_under_100k": 90, "num_100k_250k": 10, "num_250k_1m": 20, "amt_under_100k": 1, "amt_100k_250k": 1, "amt_250k_1m": 1},
    ])
    metro = benchmarks_from_row({"total_loans": 200, "total_amount": 50.0, "num_under_100k": 150, "numsb_under_1m": 100,
                                 "low_income_loans": 10, "moderate_income_loans": 30, "upper_income_loans": 160})
    table = create_comparison_table(county, {}, {}, {"total_loans": 100}, year=2025, baseline_year=2021, metro_benchmarks=metro)
    assert list(table.columns) == ["Metric", "% Change Since 2021", "County (2025)", "Metro (2025)", "State (2025)", "National (2025)"]
    rows = table.set_index("Metric")["Metro (2025)"]
    assert rows["Total Loans"] == 200 and rows["Loans Under $100K (% of Total)"] == pytest.approx(75.0)
    assert rows["Loans to Low Income Tracts (% of Classified Loans)"] == pytest.approx(5.0)
    dollars = report_to_dollars(pd.DataFrame(), table, pd.DataFrame(), {}, pd.DataFrame())[1]
    assert dollars.set_index("Metric").loc["Total loan amount", "Metro (2025)"] == 50_000
    # No metro sums (rural county or a one-county metro): no column.
    assert "Metro (2025)" not in create_comparison_table(county, {}, {}, None, year=2025, baseline_year=2021).columns
    w = comparison_wording(True, {"kind": "metro", "name": "Washington-Arlington-Alexandria, DC-VA-MD-WV", "other_counties": 24}, "DC")
    assert w["title"] == "Section 3: DC, Metro and National Comparison"
    assert w["metro_note"] == "Metro: the other 24 counties of the Washington-Arlington-Alexandria, DC-VA-MD-WV metro area, not counting DC."
    assert comparison_wording(False, None)["title"] == "Section 3: County, State and National Comparison"
