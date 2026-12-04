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
          "    THEN COALESCE(ct_xwalk.planning_region_geoid5, CAST(h.county_code AS STRING))\n"
          "    ELSE CAST(h.county_code AS STRING)\n  END")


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
