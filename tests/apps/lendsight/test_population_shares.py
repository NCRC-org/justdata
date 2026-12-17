"""Population Share columns are population, never tract counts (Jay, 2026-12-04).

A tract without a population figure is left out; with none at all, the column
shows a dash. HMDA tract codes are 11-digit GEOIDs and must match the FFIEC tract
populations as they are.
"""
import pandas as pd

from justdata.apps.lendsight.report_builder.sections import income_tracts, minority_tracts
from justdata.apps.lendsight.report_builder.sections.income_tracts import (
    full_tract_geoid, minority_population_shares, tract_income_population_shares,
)
from justdata.shared.utils.no_data import NO_DATA


def test_full_tract_geoid_takes_both_forms():
    assert full_tract_geoid("04027001100") == "04027001100"
    assert full_tract_geoid("001100", 4, 27) == "04027001100"
    assert full_tract_geoid(1100, "04", "027") == "04027001100"
    assert full_tract_geoid("04027001100", 4, 27) == "04027001100"   # never prefixed twice
    assert full_tract_geoid("NA") is None and full_tract_geoid(None) is None
    assert full_tract_geoid("001100") is None                         # 6 digits with no county


POP = {"24031000100": {"total_population": 1000.0},
       "24031000200": {"total_population": 3000.0},
       "24031000300": {"total_population": 6000.0}}


QUARTILES = {"q25": 20.0, "q50": 40.0, "q75": 60.0}


def _tracts(**cols):
    return pd.DataFrame(cols)


def test_minority_shares_are_population_weighted_and_skip_tracts_without_population():
    t = _tracts(tract_code=["24031000100", "24031000200", "24031000300", "24031000400"],
                minority_quartile=["low", "moderate", "high", "high"],
                tract_minority_population_percent=[10.0, 30.0, 70.0, 90.0])
    s = minority_population_shares(t, POP, QUARTILES)
    # The fourth tract has no population figure: left out, not counted as a tract.
    assert s == {"mmct": 60.0, "low": 10.0, "moderate": 30.0, "middle": 0.0, "high": 60.0}


def test_no_population_anywhere_means_no_shares():
    t = _tracts(tract_code=["24031000100"], minority_quartile=["low"], tract_minority_population_percent=[10.0])
    assert minority_population_shares(t, {}, QUARTILES) == {}
    assert minority_population_shares(t, {"99999999999": {"total_population": 5}}, QUARTILES) == {}


def test_income_band_shares_use_population():
    df = _tracts(tract_code=["24031000100", "24031000200", "24031000300"],
                 tract_to_msa_income_percentage=[45.0, 100.0, 150.0])
    s = tract_income_population_shares(df, POP)
    assert s == {"low": 10.0, "moderate": 0.0, "lmict": 10.0, "middle": 30.0, "upper": 60.0}


def _loans():
    rows = []
    for year in (2024, 2025):
        for code, pct in (("24031000100", 10.0), ("24031000200", 30.0), ("24031000300", 70.0), ("24031000400", 90.0)):
            rows.append({"year": year, "tract_code": code, "state_fips": 24, "county_fips": 31,
                         "tract_minority_population_percent": pct, "total_originations": 10,
                         "mmct_originations": 10 if pct >= 50 else 0})
    return pd.DataFrame(rows)


def test_minority_table_shows_population_and_a_dash_without_it(monkeypatch):
    monkeypatch.setattr(minority_tracts, "get_tract_population_data_for_counties", lambda df: POP)
    table = minority_tracts.create_minority_tracts_table(_loans(), [2024, 2025])
    shares = dict(zip(table["Metric"], table["Population Share (%)"]))
    mmct = next(v for k, v in shares.items() if k.startswith("Majority Minority"))
    assert mmct == "60.0%"   # 6,000 of 10,000 people; tract counts would give 50.0%

    monkeypatch.setattr(minority_tracts, "get_tract_population_data_for_counties", lambda df: {})
    table = minority_tracts.create_minority_tracts_table(_loans(), [2024, 2025])
    values = [v for k, v in zip(table["Metric"], table["Population Share (%)"]) if k != "Total Loans"]
    assert values and all(v == NO_DATA for v in values)


def test_no_tract_count_fallback_left_in_the_code():
    import inspect
    from justdata.apps.dataexplorer.report_builder import coordinator
    for mod in (minority_tracts, income_tracts, coordinator):
        src = inspect.getsource(mod)
        assert "/ total_tracts" not in src and "/ total_valid_tracts" not in src, mod.__name__


def test_county_codes_from_lendsight_rows_without_state_and_county_fips():
    """LendSight's HMDA rows carry geoid5 and the 11-digit tract_code only. The
    lookup read state_fips and county_fips, found no county, and every
    Population Share showed a dash on testing (Montgomery County, MD, 2026-12-06)."""
    from justdata.apps.lendsight.report_builder.sections.income_tracts import _county_codes
    lendsight_rows = pd.DataFrame({"geoid5": ["24031", "24031"], "tract_code": ["24031700101", "24031700200"]})
    assert _county_codes(lendsight_rows) == ["24031"]
    tract_only = pd.DataFrame({"tract_code": ["9001010100"]})   # leading zero dropped
    assert _county_codes(tract_only) == ["09001"]
    dataexplorer_rows = pd.DataFrame({"state_fips": [24], "county_fips": [31]})
    assert _county_codes(dataexplorer_rows) == ["24031"]
    assert _county_codes(pd.DataFrame({"year": [2025]})) == []


def test_tract_without_an_income_level_is_not_low_income():
    """HMDA reports a tract income ratio of 0 for a tract with no income data. A 0 must not become 'low'
    (Hamilton County, OH showed 3% too many people in low-income tracts)."""
    from justdata.apps.lendsight.report_builder.sections.income_tracts import income_band
    assert income_band(0) is None and income_band(0.0) is None and income_band(None) is None
    assert income_band(0.1) == 'low' and income_band(50) == 'low' and income_band(50.01) == 'moderate'
    assert income_band(80) == 'moderate' and income_band(120) == 'middle' and income_band(120.01) == 'upper'


def test_income_fallback_reads_only_the_latest_year():
    # The 2021 row carries a 2010-boundary ratio (150, upper) for a tract the latest year reports as 0 (unusable):
    # that tract is left out of the shares, never placed by the older year's ratio.
    df = pd.DataFrame([
        {"year": 2021, "tract_code": "24031000100", "tract_to_msa_income_percentage": 150.0},
        {"year": 2021, "tract_code": "24031000200", "tract_to_msa_income_percentage": 100.0},
        {"year": 2025, "tract_code": "24031000100", "tract_to_msa_income_percentage": 0.0},
        {"year": 2025, "tract_code": "24031000200", "tract_to_msa_income_percentage": 100.0},
        {"year": 2025, "tract_code": "24031000300", "tract_to_msa_income_percentage": 45.0},
    ])
    s = tract_income_population_shares(df, POP)
    # Tract 100 is out; 200 (3,000) is middle, 300 (6,000) is low: shares of 9,000.
    assert round(s["middle"], 1) == 33.3 and round(s["low"], 1) == 66.7 and s["upper"] == 0.0


def test_income_fallback_without_the_latest_year_value_is_left_out():
    df = pd.DataFrame([
        {"year": 2021, "tract_code": "24031000100", "tract_to_msa_income_percentage": 150.0},
        {"year": 2025, "tract_code": "24031000200", "tract_to_msa_income_percentage": None},
    ])
    assert tract_income_population_shares(df, POP) == {}


def test_minority_fallback_reads_only_the_latest_year():
    df = pd.DataFrame([
        {"year": 2021, "tract_code": "24031000100", "tract_minority_population_percent": 90.0},
        {"year": 2025, "tract_code": "24031000100", "tract_minority_population_percent": 10.0},
    ])
    s = minority_population_shares(df, {"24031000100": {"total_population": 100.0}}, QUARTILES)
    assert s["mmct"] == 0.0 and s["low"] == 100.0


def test_loan_values_without_a_year_column_still_reads_every_row():
    df = pd.DataFrame([{"tract_code": "24031000100", "tract_to_msa_income_percentage": 45.0}])
    assert tract_income_population_shares(df, {"24031000100": {"total_population": 10.0}})["low"] == 100.0
