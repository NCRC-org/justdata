"""Minority quartiles and Population Share come from EVERY tract of the area, not
only the tracts that appear in the loan rows (published methods, 2026-12-11)."""
import pandas as pd
import pytest

from justdata.apps.lendsight.report_builder.sections import minority_tracts, tract_universe
from justdata.apps.lendsight.report_builder.sections.income_indicators import calculate_minority_quartiles
from justdata.apps.lendsight.report_builder.sections.income_tracts import (
    minority_population_shares, tract_income_population_shares,
)

# Eight populated tracts of a made-up CBSA; loans exist in only two of them.
MINORITY = [5.0, 10.0, 20.0, 30.0, 50.0, 60.0, 80.0, 90.0]
UNIVERSE = {f"24031{i:06d}": {"geoid": f"24031{i:06d}", "total_population": 1000.0 * (i + 1),
                              "minority_percentage": m, "income_level": 1 + i // 2}
            for i, m in enumerate(MINORITY)}


@pytest.fixture(autouse=True)
def _fresh_cache():
    tract_universe.clear_tract_universe_cache()


def _loans():
    return pd.DataFrame({"year": [2025, 2025], "geoid5": ["24031", "24031"],
                         "tract_code": ["24031000006", "24031000007"],
                         "tract_minority_population_percent": [80.0, 90.0],
                         "total_originations": [10, 10], "mmct_originations": [10, 10]})


def test_quartiles_come_from_all_tracts_including_tracts_with_no_loans():
    df = _loans()
    # Old behavior: only the two tracts with loans (80 and 90).
    assert calculate_minority_quartiles(df) == {"q25": 82.5, "q50": 85.0, "q75": 87.5}
    # Methods: percentiles across all eight tracts of the area.
    assert calculate_minority_quartiles(df, UNIVERSE) == {"q25": 17.5, "q50": 40.0, "q75": 65.0}


def test_same_tract_code_in_two_counties_stays_two_tracts():
    rows = pd.DataFrame({"geoid5": ["24031", "24033"], "tract_code": ["000100", "000100"],
                         "state_fips": [24, 24], "county_fips": [31, 33],
                         "tract_minority_population_percent": [10.0, 90.0]})
    # Collapsed into one tract (10) the median would be 10; two tracts give 50.
    assert calculate_minority_quartiles(rows)["q50"] == 50.0
    both = {"24031000100": {"geoid": "24031000100", "minority_percentage": 10.0, "total_population": 1.0},
            "24033000100": {"geoid": "24033000100", "minority_percentage": 90.0, "total_population": 1.0}}
    assert calculate_minority_quartiles(rows, both)["q50"] == 50.0


def test_population_shares_include_populated_tracts_with_no_loans():
    df = _loans()
    pops = [1000.0 * (i + 1) for i in range(8)]   # 1,000 ... 8,000, total 36,000
    q = calculate_minority_quartiles(df, UNIVERSE)   # 17.5 / 40 / 65
    s = minority_population_shares(df, UNIVERSE, q)
    # low (<=17.5): 5, 10 -> 3,000; moderate (<=40): 20, 30 -> 7,000;
    # middle (<=65): 50, 60 -> 11,000; high: 80, 90 -> 15,000; mmct (>=50): 11,000 + 15,000.
    assert s == pytest.approx({"low": 3000 / 360, "moderate": 7000 / 360, "middle": 11000 / 360,
                               "high": 15000 / 360, "mmct": 26000 / 360})
    assert sum(pops) == 36000
    # Loan-only tracts (6 and 7, 7,000 + 8,000 people) would have given 100% to "high".
    inc = tract_income_population_shares(df, UNIVERSE)   # income_level 1,1,2,2,3,3,4,4
    assert inc == pytest.approx({"low": 3000 / 360, "moderate": 7000 / 360, "lmict": 10000 / 360,
                                 "middle": 11000 / 360, "upper": 15000 / 360})


def test_minority_table_uses_area_cutoffs_and_population(monkeypatch):
    monkeypatch.setattr(minority_tracts, "get_tract_population_data_for_counties", lambda df: UNIVERSE)
    table = minority_tracts.create_minority_tracts_table(_loans(), [2025])
    metrics = table["Metric"].tolist()
    assert any("(0-17.5%)" in m for m in metrics) and any("(65.0%-100%)" in m for m in metrics)
    shares = dict(zip(table["Metric"], table["Population Share (%)"]))
    assert shares[next(m for m in metrics if m.startswith("High Minority"))] == "41.7%"


class _Job:
    def __init__(self, rows):
        self.rows = rows

    def result(self):
        return self.rows


class _Row:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _Client:
    def __init__(self):
        self.sql = []

    def query(self, sql, job_config=None):
        self.sql.append((sql, {p.name: getattr(p, "values", getattr(p, "value", None))
                               for p in job_config.query_parameters}))
        if "cbsa_to_county" in sql:
            return _Job([_Row(geoid5="24031"), _Row(geoid5="24033")])
        return _Job([_Row(geoid="24033000100", total_persons=500, minority_population=40.0, income_level=2)])


def _patch_client(monkeypatch):
    import justdata.shared.utils.bigquery_client as bq
    client = _Client()
    monkeypatch.setattr(bq, "get_bigquery_client", lambda *a, **k: client)
    return client


def test_lendsight_universe_is_the_cbsa_and_the_year_picks_the_vintage(monkeypatch):
    client = _patch_client(monkeypatch)
    df = pd.DataFrame({"year": [2023, 2025], "geoid5": ["24031", "24031"]})
    out = tract_universe.get_tract_population_data_for_counties(df)
    members_sql, tract_sql = client.sql[0], client.sql[1]
    assert "cbsa_to_county" in members_sql[0] and members_sql[1]["counties"] == ["24031"]
    assert tract_sql[1]["counties"] == ["24031", "24033"] and tract_sql[1]["year"] == 2025
    assert "shared.census_legacy" in tract_sql[0]          # 2025 is read from the legacy table
    assert out["24033000100"]["income_level"] == 2


def test_dataexplorer_universe_is_exactly_the_selected_counties(monkeypatch):
    client = _patch_client(monkeypatch)
    token = tract_universe.set_tract_scope(["24031"], app_name="dataexplorer", expand_cbsa=False)
    try:
        tract_universe.get_tract_population_data_for_counties(pd.DataFrame({"year": [2026], "geoid5": ["24033"]}))
    finally:
        tract_universe.reset_tract_scope(token)
    assert len(client.sql) == 1 and client.sql[0][1]["counties"] == ["24031"]
    assert "shared.census_legacy" not in client.sql[0][0]    # 2026 is in the current table
