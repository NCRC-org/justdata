"""de_hmda Connecticut duplication, 2018-2023 (L5 "de_hmda Connecticut
duplication 2018-2023 -- rebuild instructions", 2026-12-02).

Both builders mapped legacy Connecticut county codes to planning regions by
the last six tract digits, which match tracts in every state, so each legacy
loan was copied into foreign counties. They now join the full 11-digit tract
to shared.ct_tract_crosswalk (whose tract ID is an INTEGER, hence the CAST
before LPAD). An unmatched tract keeps its legacy county code. The copies and
the sync refuse a de_hmda that is still contaminated.
"""
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILDERS = [ROOT / "justdata/apps/dataexplorer/create_de_hmda_table.sql",
            ROOT / "justdata/apps/dataexplorer/update_de_hmda_incremental.sql"]
COPIES = [ROOT / "scripts/migration/17_copy_de_hmda.sql", ROOT / "scripts/migration/09_copy_raw_hmda.sql"]
GEOID5 = ("CASE\n    WHEN CAST(h.county_code AS STRING) LIKE '09%'\n"
          "         AND CAST(h.county_code AS STRING) NOT LIKE '091%'\n"
          "    THEN COALESCE(ct_xwalk.planning_region_geoid5, ct_xwalk10.planning_region_geoid5,\n"
          "                  CAST(h.county_code AS STRING))\n"
          "    ELSE CAST(h.county_code AS STRING)\n  END")
TRACT10_MIGRATION = ROOT / "scripts/migration/34_ct_tract10_planning_region.sql"


def _code(path):
    return "\n".join(l for l in path.read_text().splitlines() if not l.strip().startswith("--"))


@pytest.mark.parametrize("path", BUILDERS, ids=lambda p: p.name)
def test_builders_join_the_full_tract_to_the_crosswalk(path):
    sql = _code(path)
    assert "shared.census` ct_tract" not in sql and "ct_tract." not in sql
    assert ", 6, 6)" not in sql, "suffix tract match is back"
    assert "LPAD(CAST(tract_fips_2020 AS STRING), 11, '0')" in sql
    assert "HAVING COUNT(DISTINCT ce_fips_2022) = 1" in sql
    assert "LPAD(CAST(h.census_tract AS STRING), 11, '0') = ct_xwalk.tract_fips_2020" in sql
    # One geoid5 expression, used for the column and for the county_state join;
    # a tract the crosswalk lacks keeps its legacy county code.
    assert sql.count(GEOID5) == 1 and sql.count(GEOID5.replace("\n", "\n  ")) == 1


@pytest.mark.parametrize("path", BUILDERS, ids=lambda p: p.name)
def test_builders_fall_back_to_2010_tracts_only_after_the_2020_crosswalk(path):
    """Workflow 13707689360: legacy Connecticut rows on 2010 tracts (2018-2021)
    that the 2020 crosswalk misses take the planning region of their 2010 tract,
    from shared.ct_tract10_planning_region. The 2020 match stays first."""
    sql = _code(path)
    join = ("LEFT JOIN `justdata-ncrc.shared.ct_tract10_planning_region` ct_xwalk10\n"
            "  ON CAST(h.county_code AS STRING) LIKE '09%'\n"
            "  AND CAST(h.county_code AS STRING) NOT LIKE '091%'\n"
            "  AND LPAD(CAST(h.census_tract AS STRING), 11, '0') = ct_xwalk10.tract_fips_2010")
    assert sql.count(join) == 1
    # Joined after the 2020 crosswalk and before county_state is looked up.
    assert sql.index(") ct_xwalk\n") < sql.index(join) < sql.index("shared.cbsa_to_county` c")
    # In both geoid5 expressions the 2020 match wins, then 2010, then the legacy code.
    assert sql.count("COALESCE(ct_xwalk.planning_region_geoid5, ct_xwalk10.planning_region_geoid5,") == 2
    assert "COALESCE(ct_xwalk10" not in sql
    assert "ct_xwalk10" not in sql.split("shared.cbsa_to_county` c")[1].split("ELSE")[1]


def test_2010_tract_table_has_no_threshold_and_one_row_per_tract():
    """A 2010 tract gets a region only when every 2020 tract it intersects is in
    the crosswalk and all are in one region. No land-area share, no fuzzy rule."""
    sql = _code(TRACT10_MIGRATION)
    assert "ct_tract_rel_2020_2010" in sql and "ct_tract_crosswalk" in sql
    assert "LEFT JOIN xwalk x ON x.tract_fips_2020 = r.GEOID_TRACT_20" in sql
    assert "GROUP BY tract_fips_2010" in sql
    assert "HAVING COUNTIF(region IS NULL) = 0" in sql
    assert "AND COUNT(DISTINCT region) = 1" in sql
    for word in ("AREALAND", "AREAWATER", "0.99", ">=", "SOUNDEX", "LEVENSHTEIN"):
        assert word not in sql


def test_create_script_refuses_a_populated_table():
    sql = _code(BUILDERS[0])
    assert re.search(r"ASSERT \(SELECT COUNT\(\*\) FROM `hdma1-242116\.justdata\.de_hmda`\) = 0", sql)
    assert sql.index("ASSERT") < sql.index("INSERT INTO")


@pytest.mark.parametrize("path", COPIES, ids=lambda p: p.name)
def test_copies_refuse_a_contaminated_source(path):
    sql = _code(path)
    assert sql.index("ASSERT (") < sql.index("CREATE OR REPLACE TABLE")
    assert "LEFT(LPAD(CAST(geoid5 AS STRING), 5, '0'), 2) != '09'" in sql
    assert "one row per source HMDA row" in sql


def test_sync_refuses_a_contaminated_source():
    spec = importlib.util.spec_from_file_location("sync_main", ROOT / "scripts/sync/main.py")
    sync = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(sync)
    except ImportError:
        pytest.skip("sync dependencies not installed")
    sql = sync.SYNC_SQL["de_hmda"]
    assert sql.index("ASSERT (") < sql.index("CREATE OR REPLACE TABLE")
    assert "one row per source HMDA row" in sql and "!= '09'" in sql
