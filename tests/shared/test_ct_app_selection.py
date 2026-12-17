"""How LendSight, BizSight and BranchSight run a Connecticut old county or
planning region (Jay, 2026-12-07). No BigQuery: the SQL each app would send is
captured and checked."""
from pathlib import Path

import pytest

from justdata.shared.utils import ct_geography as ct

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# LendSight
# ---------------------------------------------------------------------------

@pytest.fixture
def lendsight_sql(monkeypatch):
    from justdata.apps.lendsight import data_utils as du
    seen = []
    monkeypatch.setattr(du, "get_bigquery_client", lambda *a, **k: object())
    monkeypatch.setattr(du, "find_exact_county_match", lambda c: [c])
    monkeypatch.setattr(du, "execute_query", lambda client, sql: seen.append(sql) or [])
    monkeypatch.setattr(ct, "HMDA_CT_COUNTY_COLUMN", None)
    return du, seen


def test_lendsight_old_county_is_built_from_de_hmda_by_tract(lendsight_sql):
    du, seen = lendsight_sql
    du.execute_tiered_queries("Hartford County, Connecticut", [2024], ["purchase"])
    county_sql, tract_sql = seen
    for sql in (county_sql, tract_sql):
        assert "justdata-ncrc.dataexplorer.de_hmda" in sql
        assert "de_hmda_county_summary" not in sql and "de_hmda_tract_summary" not in sql
        assert "h.activity_year = 2024" in sql
        assert "STARTS_WITH(h.census_tract, '09003')" in sql
        assert "'09003' AS geoid5" in sql and "'Hartford County, Connecticut' AS county_state" in sql
        assert "loan_purpose = '1'" in sql
        # LendSight's scope, as in the summary builders
        assert "h.action_taken = '1'" in sql and "h.construction_method = '1'" in sql
    assert "avg_origination_charges" in county_sql and "low_income_tract_originations" in tract_sql


def test_lendsight_region_and_other_counties_keep_the_summaries(lendsight_sql):
    du, seen = lendsight_sql
    du.execute_tiered_queries("Capitol Planning Region, Connecticut", [2022], None)
    du.execute_tiered_queries("Montgomery County, Maryland", [2022], None)
    assert all("lendsight.de_hmda_" in sql and "dataexplorer" not in sql for sql in seen)
    assert "county_state = 'Capitol Planning Region, Connecticut'" in seen[0]


def test_lendsight_old_county_columns_match_the_summary_query(lendsight_sql):
    """The report builder gets the same columns either way."""
    import re
    du, seen = lendsight_sql
    du.execute_tiered_queries("Montgomery County, Maryland", [2022], None)
    du.execute_tiered_queries("Hartford County, Connecticut", [2022], None)

    def cols(sql):
        select = sql.split("FROM", 1)[0]
        return [re.split(r"\s+(?:as|AS)\s+", c.strip())[-1].split(".")[-1].strip()
                for c in re.split(r",\s*\n", re.sub(r"--[^\n]*", "", select.split("SELECT", 1)[1]))]
    assert cols(seen[0]) == cols(seen[2])   # county summary
    assert cols(seen[1]) == cols(seen[3])   # tract summary


# ---------------------------------------------------------------------------
# BranchSight
# ---------------------------------------------------------------------------

TEMPLATE = (ROOT / "justdata/apps/branchsight/sql_templates/branch_report.sql").read_text(encoding="utf-8")


def test_branchsight_ct_sql_places_branches_by_tract_and_names_the_selection():
    from justdata.apps.branchsight.data_utils import ct_branch_sql
    sql = ct_branch_sql(TEMPLATE, "09110")
    assert "c.county_state = @county" not in sql
    assert sql.count("STARTS_WITH(CAST(s.geoid5 AS STRING), '09')") == 2   # sod and sod_legacy
    assert sql.startswith("SELECT * REPLACE(@ct_geoid5 AS geoid5, @county AS county_state) FROM (")
    assert sql.rstrip().endswith("ORDER BY year, bank_name, county_state")


def test_branchsight_ct_sql_fails_loudly_if_the_template_changes():
    from justdata.apps.branchsight.data_utils import ct_branch_sql
    with pytest.raises(ValueError):
        ct_branch_sql(TEMPLATE.replace("c.county_state = @county", "c.geoid5 = @geoid5"), "09003")


def test_branchsight_ct_match_needs_no_query_and_no_region_to_county_mapping(monkeypatch):
    from justdata.apps.branchsight import data_utils as du
    monkeypatch.setattr(du, "get_bigquery_client", lambda *a, **k: pytest.fail("no BigQuery for Connecticut"))
    assert du.find_exact_county_match("Capitol Planning Region, Connecticut") == ["Capitol Planning Region, Connecticut"]
    assert du.find_exact_county_match("Hartford County, Connecticut") == ["Hartford County, Connecticut"]


def test_branchsight_query_adds_the_ct_parameter(monkeypatch):
    from justdata.apps.branchsight import data_utils as du
    seen = {}

    class Client:
        def query(self, sql, job_config=None):
            seen["sql"], seen["params"] = sql, {p.name: p for p in job_config.query_parameters}
            return type("J", (), {"result": lambda self, timeout=None: []})()
    monkeypatch.setattr(du, "get_bigquery_client", lambda *a, **k: Client())
    du.execute_branch_query(TEMPLATE, "Hartford County, Connecticut", [2022, 2023])
    assert seen["params"]["ct_geoid5"].value == "09003"
    assert "STARTS_WITH(LPAD(CAST(s.geoid AS STRING), 11, '0'), '09003')" in seen["sql"]
    du.execute_branch_query(TEMPLATE, "Montgomery County, Maryland", [2022])
    assert "ct_geoid5" not in seen["params"] and seen["sql"] == TEMPLATE


def test_branchsight_tract_context_uses_old_county_tracts(monkeypatch):
    from justdata.apps.branchsight import data_utils as du
    seen = {}

    class Client:
        def query(self, sql, job_config=None):
            seen["sql"] = sql
            return type("J", (), {"result": lambda self: []})()
    monkeypatch.setattr(du, "get_bigquery_client", lambda *a, **k: Client())
    du.tract_context.cache_clear()
    du.tract_context("09003")
    du.tract_context.cache_clear()
    assert "LPAD(CAST(geoid AS STRING), 11, '0') IN (" in seen["sql"]
    assert "'09110400101'" in seen["sql"] or any(f"'{t}'" in seen["sql"] for t in ct.tracts_in("09003"))
    assert "999999" in seen["sql"]


# ---------------------------------------------------------------------------
# BizSight
# ---------------------------------------------------------------------------

def test_bizsight_old_county_runs_on_its_pre_region_years():
    from justdata.apps.bizsight.config import BizSightConfig
    from justdata.apps.bizsight.core import parse_web_parameters
    window = ",".join(map(str, BizSightConfig.SB_YEARS))
    first = BizSightConfig.CT_PLANNING_REGION_FIRST_YEAR
    geoid, years = parse_web_parameters({"geoid5": "09003"}, window)
    assert geoid == "09003" and years == [y for y in BizSightConfig.SB_YEARS if y < first]
    geoid, years = parse_web_parameters({"geoid5": "09110"}, window)
    assert years == [y for y in BizSightConfig.SB_YEARS if y >= first]
    geoid, years = parse_web_parameters({"geoid5": "24031"}, window)
    assert years == BizSightConfig.SB_YEARS


def test_bizsight_ct_geography_with_no_years_left_is_refused():
    from justdata.apps.bizsight.config import BizSightConfig
    from justdata.apps.bizsight.core import parse_web_parameters
    first = BizSightConfig.CT_PLANNING_REGION_FIRST_YEAR
    with pytest.raises(ValueError, match="old county"):
        parse_web_parameters({"geoid5": "09003"}, str(first))
    with pytest.raises(ValueError, match="Planning region"):
        parse_web_parameters({"geoid5": "09110"}, str(first - 1))


def test_bizsight_minority_threshold_uses_old_county_tracts():
    from justdata.apps.bizsight.utils import bigquery_client as b
    seen = {}

    class Fake(b.BigQueryClient):
        def __init__(self):
            self.project_id = "justdata-ncrc"

        def query(self, sql, **k):
            seen["sql"] = sql
    Fake().get_county_minority_threshold("09003")
    assert "LPAD(CAST(c.geoid AS STRING), 11, '0') IN (" in seen["sql"]
    Fake().get_county_minority_threshold("24031")
    assert "SUBSTR(c.geoid, 1, 5) = '24031'" in seen["sql"]


def test_bizsight_ct_note_reaches_page_pdf_and_excel():
    js = (ROOT / "justdata/shared/web/static/js/bizsight/bs_report.js").read_text(encoding="utf-8")
    tpl = (ROOT / "justdata/apps/bizsight/templates/partials/bizsight_report_template.html").read_text(encoding="utf-8")
    assert "md.ct_note" in js and 'id="bsCtNote"' in tpl
    assert "ct_note" in (ROOT / "justdata/apps/bizsight/pdf_report.py").read_text(encoding="utf-8")
    assert "ct_note" in (ROOT / "justdata/apps/bizsight/excel_export.py").read_text(encoding="utf-8")
    assert "'ct_note'" in (ROOT / "justdata/apps/bizsight/core.py").read_text(encoding="utf-8")


def test_picker_endpoints_relabel_connecticut():
    for app in ("lendsight", "bizsight", "branchsight"):
        text = (ROOT / f"justdata/apps/{app}/blueprint.py").read_text(encoding="utf-8")
        assert "relabel_picker_counties(counties)" in text, app
