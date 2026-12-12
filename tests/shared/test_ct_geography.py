"""Connecticut old counties and planning regions (Jay, 2026-12-07).

Planning regions are not groups of old counties; the tract is the only exact
link. These tests pin the tract lookup, the SQL predicates the apps filter on,
the picker labels, BizSight's year windows and the Census tract fallback.
"""
import json
from pathlib import Path

import pytest

from justdata.shared.utils import ct_census, ct_geography as ct

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# Tract lookup
# ---------------------------------------------------------------------------

def test_lookup_has_every_2020_tract_in_both_codings_and_one_home_each():
    data = json.loads((ROOT / "justdata/shared/data/ct_tracts.json").read_text(encoding="utf-8"))
    t2020 = data["tracts_2020"]
    old_coded = [t for t in t2020 if t[2] == "0"]
    region_coded = [t for t in t2020 if t[2] == "1"]
    assert len(old_coded) == len(region_coded) == 879
    for t in old_coded:
        county, region = t2020[t]
        assert county == t[:5] and county in ct.CT_OLD_COUNTIES
        assert region in ct.CT_PLANNING_REGIONS
        # Same tract, other coding: same last six digits, same homes.
        assert t2020[region + t[5:]] == [county, region]
    assert len(data["tracts_2010"]) == 819  # 825 less 6 Massachusetts tracts in the source table
    assert len(data["towns"]) == 169


def test_tract_geographies_both_codings_and_2010():
    # 2020 tract 528100 is in Tolland County and the Capitol region.
    assert ct.tract_geographies("09013528100") == ("09013", "09110")
    assert ct.tract_geographies("09110528100") == ("09013", "09110")
    assert ct.tract_geographies(9013528100) == ("09013", "09110")   # INT64 in BigQuery
    assert ct.tract_geographies("24031700101") == (None, None)
    assert ct.tract_geographies("NA") == (None, None)


def test_regions_are_not_groups_of_old_counties():
    """The premise of the retired mapper: Capitol is not Hartford County."""
    hartford = {t[5:] for t in ct.tracts_in("09003")}
    capitol = {t[5:] for t in ct.tracts_in("09110") if t[2] == "1"}
    assert hartford != capitol
    assert hartford & capitol and capitol - hartford and hartford - capitol


def test_every_2020_tract_is_in_exactly_one_old_county_and_one_region():
    t2020, _ = ct._tracts()
    counties = [set(t for t in ct.tracts_in(g) if t[2] == "1") for g in ct.CT_OLD_COUNTIES]
    regions = [set(t for t in ct.tracts_in(g) if t[2] == "1") for g in ct.CT_PLANNING_REGIONS]
    region_coded = {t for t in t2020 if t[2] == "1"}
    for groups in (counties, regions):
        assert set().union(*groups) == region_coded
        assert sum(len(g) for g in groups) == len(region_coded)


def test_town_region():
    assert ct.town_region("Bethel town") == ct.town_region("Bethel") == "09190"
    assert ct.town_region("Hartford town") == "09110"
    assert ct.town_region("Springfield") is None


# ---------------------------------------------------------------------------
# Names and picker labels
# ---------------------------------------------------------------------------

def test_county_state_round_trip():
    for g in list(ct.CT_OLD_COUNTIES) + list(ct.CT_PLANNING_REGIONS):
        assert ct.geoid5_for_county_state(ct.county_state(g)) == g
    assert ct.geoid5_for_county_state("hartford county, connecticut") == "09003"
    assert ct.geoid5_for_county_state("Hartford County, Maryland") is None
    assert ct.geoid5_for_county_state("Montgomery County, Maryland") is None


def test_picker_labels_say_the_type_and_list_old_counties_first():
    rows = [
        {"geoid5": "09110", "name": "Capitol Planning Region, Connecticut", "county_name": "Capitol Planning Region"},
        {"geoid5": "09003", "name": "Hartford County, Connecticut", "county_name": "Hartford County"},
        {"geoid5": "09001", "name": "Fairfield County, Connecticut", "county_name": "Fairfield County"},
    ]
    out = ct.relabel_picker_counties(rows)
    assert [r["county_name"] for r in out] == [
        "Fairfield County (old county)", "Hartford County (old county)", "Capitol Planning Region"]
    assert [r["name"] for r in out][1] == "Hartford County, Connecticut"   # value unchanged
    assert rows[1]["county_name"] == "Hartford County"                     # input not mutated
    md = [{"geoid5": "24031", "name": "Montgomery County, Maryland", "county_name": "Montgomery County"}]
    assert ct.relabel_picker_counties(md) == md


# ---------------------------------------------------------------------------
# SQL predicates
# ---------------------------------------------------------------------------

def test_hmda_old_county_predicate_uses_prefix_and_region_tracts(monkeypatch):
    monkeypatch.setattr(ct, "HMDA_CT_COUNTY_COLUMN", None)
    sql = ct.hmda_old_county_predicate("09003", "h")
    assert "h.geoid5 IN ('09001'" in sql and "'09190')" in sql      # clustering pruning
    assert "STARTS_WITH(h.census_tract, '09003')" in sql             # 2018-2023
    listed = [t for t in ct.tracts_in("09003") if t[2] == "1"]
    assert listed and all(f"'{t}'" in sql for t in listed)           # 2024-2025
    assert not any(f"'{t}'" in sql for t in ct.tracts_in("09003") if t[2] == "0")  # prefix covers these
    assert ct.hmda_old_county_table() == "justdata-ncrc.dataexplorer.de_hmda"


def test_hmda_switch_is_one_line(monkeypatch):
    monkeypatch.setattr(ct, "HMDA_CT_COUNTY_COLUMN", "ct_county_geoid5")
    sql = ct.hmda_old_county_predicate("09003", "h")
    assert "h.ct_county_geoid5 = '09003'" in sql and "census_tract" not in sql
    assert "h.geoid5 IN (" in sql
    assert ct.hmda_old_county_table() == "justdata-ncrc.shared.de_hmda"


def test_hmda_geoid_predicate_regions_by_geoid5_old_counties_by_tract(monkeypatch):
    monkeypatch.setattr(ct, "HMDA_CT_COUNTY_COLUMN", None)
    sql = ct.hmda_geoid_predicate(["9110", "24031", "09003"], "h")
    assert sql.startswith("(h.geoid5 IN ('09110', '24031') OR (h.geoid5 IN (")
    assert "STARTS_WITH(h.census_tract, '09003')" in sql
    assert ct.hmda_geoid_predicate([], "h") == "FALSE"


def test_sod_predicate_places_ct_branches_by_tract():
    sql = ct.sod_predicate(["09110", "24031"], "s")
    assert "CAST(s.geoid5 AS STRING) IN ('24031')" in sql
    assert "LPAD(CAST(s.geoid AS STRING), 11, '0') IN (" in sql
    assert all(f"'{t}'" in sql for t in ct.tracts_in("09110"))
    assert "(s.geoid IS NULL AND CAST(s.geoid5 AS STRING) = '09110')" in sql
    old = ct.sod_predicate(["09003"], "s")
    assert "STARTS_WITH(LPAD(CAST(s.geoid AS STRING), 11, '0'), '09003')" in old


# ---------------------------------------------------------------------------
# CRA small business years
# ---------------------------------------------------------------------------

def test_sb_years_split_at_the_planning_region_switch():
    window = list(range(ct.SB_PLANNING_REGION_FIRST_YEAR - 3, ct.SB_PLANNING_REGION_FIRST_YEAR + 2))
    first = ct.SB_PLANNING_REGION_FIRST_YEAR
    assert ct.sb_years("09003", window) == [y for y in window if y < first]
    assert ct.sb_years("09110", window) == [y for y in window if y >= first]
    assert ct.sb_years("24031", window) == window


def test_ct_sb_note_names_both_windows():
    first = ct.SB_PLANNING_REGION_FIRST_YEAR
    note = ct.ct_sb_note(range(first - 3, first + 2))
    assert f"through {first - 1}" in note and f"from {first}" in note
    assert f"cover {first - 3} to {first - 1}" in note and f"cover {first} to {first + 1}" in note


def test_bizsight_config_reads_the_switch_year():
    from justdata.apps.bizsight.config import BizSightConfig
    assert BizSightConfig.CT_PLANNING_REGION_FIRST_YEAR == ct.SB_PLANNING_REGION_FIRST_YEAR


# ---------------------------------------------------------------------------
# Census tract fallback
# ---------------------------------------------------------------------------

HEADER = ["NAME", "B01003_001E", "B19013_001E", "B01003_001M", "state", "county", "tract"]


def _tract_rows():
    return [HEADER,
            ["t", "100", "50000", "9", "09", "110", "528100"],   # Tolland County, Capitol
            ["t", "200", "60000", "9", "09", "110", "400101"],   # Hartford County, Capitol
            ["t", "300", "70000", "9", "09", "120", "061000"]]   # Greater Bridgeport


def test_aggregate_adds_counts_and_drops_medians_and_margins():
    county, region = ct.tract_geographies("09110400101")
    rows = ct_census.aggregate_tract_rows(_tract_rows(), county, tracts_2010=False)
    assert rows[0] == ["NAME", "B01003_001E", "B19013_001E", "B01003_001M", "state", "county"]
    assert rows[1][0] == ct.county_state(county)
    assert rows[1][1] == "200" and rows[1][2] is None and rows[1][3] is None
    capitol = ct_census.aggregate_tract_rows(_tract_rows(), "09110", tracts_2010=False)
    assert capitol[1][1] == "300" and capitol[1][4:] == ["09", "110"]


def test_aggregate_refuses_an_unplaced_populated_tract():
    rows = _tract_rows() + [["t", "50", "1", "1", "09", "001", "999998"]]
    assert ct_census.aggregate_tract_rows(rows, "09110", tracts_2010=True) is None
    empty = _tract_rows() + [["t", "0", "0", "0", "09", "001", "999998"]]
    assert ct_census.aggregate_tract_rows(empty, "09110", tracts_2010=False) is not None


class _Resp:
    def __init__(self, status, rows=None):
        self.status_code, self._rows = status, rows

    def json(self):
        if self._rows is None:
            raise ValueError("no content")
        return self._rows


def test_census_get_falls_back_to_tracts_only_for_missing_ct_geographies(monkeypatch):
    calls = []

    def fake_get(url, params=None, timeout=None, **kw):
        calls.append(dict(params))
        if params["for"] == "tract:*":
            return _Resp(200, _tract_rows())
        if params["for"] == "county:110":
            return _Resp(204)
        return _Resp(200, [["NAME", "B01003_001E", "state", "county"], ["x", "5", "24", "031"]])

    monkeypatch.setattr(ct_census.requests, "get", fake_get)
    url = "https://api.census.gov/data/2021/acs/acs5"
    out = ct_census.census_get(url, params={"get": "NAME,B01003_001E", "for": "county:110", "in": "state:09"})
    assert out.status_code == 200 and out.json()[1][1] == "300"
    assert calls[-1]["for"] == "tract:*"
    calls.clear()
    md = ct_census.census_get(url, params={"get": "NAME", "for": "county:031", "in": "state:24"})
    assert md.status_code == 200 and len(calls) == 1      # other states: one plain request


def test_census_lib_get_returns_dicts(monkeypatch):
    monkeypatch.setattr(ct_census.requests, "get",
                        lambda url, params=None, timeout=None, **kw: _Resp(200, [["NAME", "B01003_001E"], ["X", "7"]]))
    assert ct_census.census_lib_get("k", "acs/acs5", ["NAME", "B01003_001E"],
                                    {"for": "county:003", "in": "state:09"}, 2021) == [{"NAME": "X", "B01003_001E": "7"}]


def test_census_readers_go_through_the_fallback():
    for rel in ("justdata/shared/utils/census_historical_utils.py",
                "justdata/shared/utils/census_adult_demographics.py",
                "justdata/shared/utils/census_demographic_analysis.py",
                "justdata/apps/lendsight/census_utils.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "requests.get(" not in text, rel
        assert "census_get(" in text, rel
    assert "c.acs5.get(" not in (ROOT / "justdata/apps/lendsight/census_utils.py").read_text(encoding="utf-8")


def test_tract_populations_are_keyed_both_ways():
    d = ct.with_both_codings({"09110528100": {"p": 1}, "24031700101": {"p": 2}})
    assert d["09013528100"] == d["09110528100"] == {"p": 1}
    assert d["24031700101"] == {"p": 2} and len(d) == 3


def test_lendsight_tract_population_lookup_reads_ct_regions_for_an_old_county(monkeypatch):
    import pandas as pd
    from justdata.apps.lendsight.report_builder.sections import income_tracts
    import justdata.shared.utils.bigquery_client as bq
    seen = {}

    class Row:   # a planning-region-coded tract inside New Haven County (09003)
        geoid, total_persons, minority_population = "09110400101", 1000, 20.0

    class Outside(Row):   # a tract of another old county: not in the area, left out
        geoid = "09110528100"

    class Client:
        def query(self, sql, job_config=None):
            seen["counties"] = job_config.query_parameters[0].values
            return type("J", (), {"result": lambda self: [Row(), Outside()]})()
    monkeypatch.setattr(bq, "get_bigquery_client", lambda *a, **k: Client())
    out = income_tracts.get_tract_population_data_for_counties(pd.DataFrame({"geoid5": ["09003"]}))
    assert set(ct.CT_PLANNING_REGIONS) <= set(seen["counties"]) and "09003" in seen["counties"]
    assert out["09003400101"]["total_population"] == 1000.0   # keyed under the old-county coding too
    assert out["09110400101"]["total_population"] == 1000.0
    assert "09110528100" not in out
