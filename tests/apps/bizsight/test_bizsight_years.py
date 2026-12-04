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
ALLOWED = re.compile(r"\d{4}-\d{2}-\d{2}|PPP|Paycheck|Workflow \d+|ticket \d+|&copy;|©")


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
    assert list(table.columns) == ["Metric", "County (2025)", "State (2025)", "National (2025)", "% Change Since 2021"]
    first = table.iloc[0]
    assert first["County (2025)"] == 120 and first["% Change Since 2021"] == pytest.approx(20.0)


def test_prompts_name_the_run_years(monkeypatch):
    from justdata.apps.bizsight import ai_analysis
    seen = []

    class FakeAI:  # no AI client is created (JUSTDATA_AI_DISABLED); prompts are only recorded
        def generate_text(self, prompt, *a, **k):
            seen.append(prompt)
            return ""

    analyzer = object.__new__(ai_analysis.BizSightAnalyzer)
    analyzer.ai = FakeAI()
    data = {"county_name": "Cook County, Illinois", "state_name": "Illinois", "years": [2021, 2022, 2023, 2024, 2025],
            "comparison_table": [{"Metric": "Total Loans"}], "top_lenders_table": [{"Lender Name": "A"}],
            "hhi_by_year": [{"year": y, "hhi_value": 400 + y % 10} for y in range(2021, 2026)]}
    for method in ("generate_comparison_number_discussion", "generate_comparison_amount_discussion",
                   "generate_comparison_discussion", "generate_top_lenders_number_discussion",
                   "generate_top_lenders_amount_discussion", "generate_top_lenders_discussion",
                   "generate_hhi_trends_discussion"):
        getattr(analyzer, method)(data)
    assert len(seen) == 7
    for prompt in seen:
        assert "2025" in prompt
        for line in prompt.splitlines():
            if not ALLOWED.search(line):
                assert "2020" not in line, line
    hhi = seen[-1]
    assert "from 2021 to 2025" in hhi and "Baseline (2021) HHI" in hhi and "Most recent (2025) HHI" in hhi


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
