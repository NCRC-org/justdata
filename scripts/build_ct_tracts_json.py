"""Rebuild justdata/shared/data/ct_tracts.json from BigQuery (read-only).

The file is the Connecticut tract lookup the apps use to put a record in an old
county (09001-09015) or a planning region (09110-09190). Tract geography is
fixed, so it only needs rebuilding if the two source tables change:

- justdata-ncrc.shared.ct_tract_crosswalk: 879 2020 tracts, each coded both ways
  (tract_fips_2020 = old-county code, Tract_fips_2022 = planning-region code,
  same last six digits), one old county and one region each.
- justdata-ncrc.shared.ct_tract10_planning_region: 2010 tract -> region, only
  where every 2020 tract it touches is in one region (825 of 839, migration 34).
  A 2010 tract's old county is its first five digits, so it needs no table.
- towns: the 169 towns, each in one old county and one region (from the
  crosswalk's town_name).

Usage: python -I scripts/build_ct_tracts_json.py
"""
import json
from pathlib import Path

from google.cloud import bigquery

OUT = Path(__file__).resolve().parents[1] / "justdata" / "shared" / "data" / "ct_tracts.json"


def main():
    client = bigquery.Client(project="hdma1-242116")
    rows = client.query("""
        SELECT LPAD(CAST(tract_fips_2020 AS STRING), 11, '0') AS t20,
               LPAD(CAST(Tract_fips_2022 AS STRING), 11, '0') AS t22,
               LPAD(CAST(county_fips_2020 AS STRING), 5, '0') AS county,
               LPAD(CAST(ce_fips_2022 AS STRING), 5, '0') AS region
        FROM `justdata-ncrc.shared.ct_tract_crosswalk`
        GROUP BY 1, 2, 3, 4
        ORDER BY 1
    """).result()
    tracts_2020 = {}
    for r in rows:
        tracts_2020[r.t20] = [r.county, r.region]
        tracts_2020[r.t22] = [r.county, r.region]
    rows10 = client.query("""
        SELECT tract_fips_2010, planning_region_geoid5
        FROM `justdata-ncrc.shared.ct_tract10_planning_region`
        ORDER BY 1
    """).result()
    tracts_2010 = {r.tract_fips_2010: r.planning_region_geoid5 for r in rows10}
    rows_t = client.query("""
        SELECT town_name,
               ANY_VALUE(LPAD(CAST(county_fips_2020 AS STRING), 5, '0')) AS county,
               ANY_VALUE(LPAD(CAST(ce_fips_2022 AS STRING), 5, '0')) AS region
        FROM `justdata-ncrc.shared.ct_tract_crosswalk`
        GROUP BY town_name
        HAVING COUNT(DISTINCT county_fips_2020) = 1 AND COUNT(DISTINCT ce_fips_2022) = 1
        ORDER BY 1
    """).result()
    towns = {r.town_name: [r.county, r.region] for r in rows_t}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "_source": "scripts/build_ct_tracts_json.py from justdata-ncrc.shared.ct_tract_crosswalk "
                   "and justdata-ncrc.shared.ct_tract10_planning_region",
        "tracts_2020": tracts_2020,
        "tracts_2010": tracts_2010,
        "towns": towns,
    }, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {OUT}: {len(tracts_2020)} 2020 tract codes, {len(tracts_2010)} 2010 tracts, "
          f"{len(towns)} towns")


if __name__ == "__main__":
    main()
