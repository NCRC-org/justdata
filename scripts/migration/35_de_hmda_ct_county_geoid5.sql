-- =============================================================================
-- FOR JAD, NOT RUN. Written 2026-12-07 on feature/ct-counties-and-regions.
-- Nothing in this file has been executed. Review, then run section by section.
-- =============================================================================
-- Migration Script 35: Connecticut old county on every de_hmda row
--
-- Why (Jay, 2026-12-07: "The HMDA data should have both"): de_hmda.geoid5 is
-- the planning region (09110-09190) for every Connecticut row. Users can now
-- also pick an old county (09001-09015). Today the apps find an old county's
-- loans by tract at query time (justdata/shared/utils/ct_geography.py,
-- hmda_old_county_predicate). This migration stores the old county as a
-- second geography column, ct_county_geoid5, so the apps can filter on it.
--
-- Rule (one value per row, never guessed):
--   2018-2023: census_tract carries the old-county prefix, so
--              ct_county_geoid5 = SUBSTR(census_tract, 1, 5).
--   2024-2025: census_tract is region-coded (091..), so ct_county_geoid5 =
--              shared.ct_tract_crosswalk.county_fips_2020 for the row's
--              Tract_fips_2022 (879 tracts, each in one old county; checked
--              2026-12-07: 100% of 2024-2025 Connecticut tracts in de_hmda match).
--   NULL outside Connecticut and where the tract is not a valid Connecticut
--   tract (40 to 116 rows a year, 2018-2025, checked 2026-12-07).
--
-- Checks after running: Hartford County (09003) originations under LendSight's
-- filters must equal the app's query-time numbers (2026-12-07):
--   2021 34,603  2022 19,981  2023 15,018  2024 15,844  2025 17,300
--
-- After this runs on all three copies, the app switch is ONE line:
--   justdata/shared/utils/ct_geography.py
--   HMDA_CT_COUNTY_COLUMN: Optional[str] = None  ->  = 'ct_county_geoid5'
-- That also moves the old-county queries from dataexplorer.de_hmda to
-- shared.de_hmda (which section C makes partitioned and clustered).
--
-- LendSight summaries: no old-county summary table is needed. The query-time
-- old-county rows cost about 30-65 MB per query (dry runs, 2026-12-07); the
-- summaries stay keyed by planning region.
-- =============================================================================

-- Old-county tract codes: 09 + 0 + odd county 001-015 + six tract digits.
-- (09001, 09003, 09005, 09007, 09009, 09011, 09013, 09015)

-- -----------------------------------------------------------------------------
-- A. Source copy: hdma1-242116.justdata.de_hmda (partitioned by activity_year)
-- -----------------------------------------------------------------------------
ALTER TABLE `hdma1-242116.justdata.de_hmda`
  ADD COLUMN IF NOT EXISTS ct_county_geoid5 STRING
  OPTIONS (description = 'Connecticut old county (09001-09015) of the row''s census tract; NULL outside Connecticut or with no valid tract. Migration 35.');

UPDATE `hdma1-242116.justdata.de_hmda`
SET ct_county_geoid5 = SUBSTR(census_tract, 1, 5)
WHERE activity_year BETWEEN 2018 AND 2023
  AND REGEXP_CONTAINS(census_tract, r'^090(0[13579]|1[135])[0-9]{6}$');

UPDATE `hdma1-242116.justdata.de_hmda` d
SET ct_county_geoid5 = x.county_geoid5
FROM (
  SELECT LPAD(CAST(Tract_fips_2022 AS STRING), 11, '0') AS tract_fips_2022,
         ANY_VALUE(LPAD(CAST(county_fips_2020 AS STRING), 5, '0')) AS county_geoid5
  FROM `justdata-ncrc.shared.ct_tract_crosswalk`
  GROUP BY 1
  HAVING COUNT(DISTINCT county_fips_2020) = 1
) x
WHERE d.activity_year >= 2024
  AND d.census_tract = x.tract_fips_2022;

-- -----------------------------------------------------------------------------
-- B. justdata-ncrc.dataexplorer.de_hmda (partitioned, clustered by geoid5).
--    Same rows as A (Connecticut counts and loan totals equal, 2026-12-07).
--    The apps read this copy for old counties until the switch is flipped.
-- -----------------------------------------------------------------------------
ALTER TABLE `justdata-ncrc.dataexplorer.de_hmda`
  ADD COLUMN IF NOT EXISTS ct_county_geoid5 STRING
  OPTIONS (description = 'Connecticut old county (09001-09015) of the row''s census tract; NULL outside Connecticut or with no valid tract. Migration 35.');

UPDATE `justdata-ncrc.dataexplorer.de_hmda`
SET ct_county_geoid5 = SUBSTR(census_tract, 1, 5)
WHERE activity_year BETWEEN 2018 AND 2023
  AND REGEXP_CONTAINS(census_tract, r'^090(0[13579]|1[135])[0-9]{6}$');

UPDATE `justdata-ncrc.dataexplorer.de_hmda` d
SET ct_county_geoid5 = x.county_geoid5
FROM (
  SELECT LPAD(CAST(Tract_fips_2022 AS STRING), 11, '0') AS tract_fips_2022,
         ANY_VALUE(LPAD(CAST(county_fips_2020 AS STRING), 5, '0')) AS county_geoid5
  FROM `justdata-ncrc.shared.ct_tract_crosswalk`
  GROUP BY 1
  HAVING COUNT(DISTINCT county_fips_2020) = 1
) x
WHERE d.activity_year >= 2024
  AND d.census_tract = x.tract_fips_2022;

-- -----------------------------------------------------------------------------
-- C. justdata-ncrc.shared.de_hmda: recopy from A, now partitioned and clustered.
--    Today it is neither (migration 17 and the sync use CREATE OR REPLACE ... AS
--    SELECT *), so any year-filtered query scans the whole table: an old-county
--    year was about 18 GB here against about 60 MB on the partitioned copies.
--    Same guards as migration 17.
-- -----------------------------------------------------------------------------
ASSERT (
  SELECT COUNT(*) FROM `hdma1-242116.justdata.de_hmda`
  WHERE LPAD(CAST(county_code AS STRING), 5, '0') LIKE '09%'
    AND LEFT(LPAD(CAST(geoid5 AS STRING), 5, '0'), 2) != '09'
) = 0 AS 'de_hmda has Connecticut loans placed outside Connecticut: rebuild it with the crosswalk join before copying';
ASSERT NOT EXISTS (
  SELECT 1
  FROM (SELECT SAFE_CAST(activity_year AS INT64) AS y, COUNT(*) AS n FROM `hdma1-242116.hmda.hmda` GROUP BY y) r
  FULL JOIN (SELECT activity_year AS y, COUNT(*) AS n FROM `hdma1-242116.justdata.de_hmda` GROUP BY y) d USING (y)
  WHERE r.y >= 2018 AND IFNULL(r.n, -1) != IFNULL(d.n, -1)
) AS 'de_hmda does not have exactly one row per source HMDA row in every year: do not copy it';
ASSERT (
  SELECT COUNTIF(ct_county_geoid5 IS NULL) FROM `hdma1-242116.justdata.de_hmda`
  WHERE activity_year >= 2024 AND STARTS_WITH(geoid5, '091')
    AND REGEXP_CONTAINS(census_tract, r'^091[1-9]0[0-9]{6}$')
) = 0 AS 'a 2024+ Connecticut row with a region tract has no old county: run section A first';

CREATE OR REPLACE TABLE `justdata-ncrc.shared.de_hmda`
PARTITION BY RANGE_BUCKET(activity_year, GENERATE_ARRAY(2018, 2050, 1))
CLUSTER BY geoid5, lei, loan_purpose
AS SELECT * FROM `hdma1-242116.justdata.de_hmda`;

-- Follow-up in code (not done on this branch): scripts/sync/main.py
-- SYNC_SQL['de_hmda'] and migration 17 recreate shared.de_hmda without
-- PARTITION BY / CLUSTER BY. Add the two lines above to both, or the next sync
-- drops the partitioning (the column itself carries over through SELECT *).

-- -----------------------------------------------------------------------------
-- D. Checks (read-only)
-- -----------------------------------------------------------------------------
-- D1. Every copy has the same Connecticut old-county counts.
SELECT 'hdma1' AS copy, activity_year, ct_county_geoid5, COUNT(*) AS n
FROM `hdma1-242116.justdata.de_hmda` WHERE STARTS_WITH(geoid5, '09') GROUP BY 1, 2, 3
UNION ALL
SELECT 'dataexplorer', activity_year, ct_county_geoid5, COUNT(*)
FROM `justdata-ncrc.dataexplorer.de_hmda` WHERE STARTS_WITH(geoid5, '09') GROUP BY 1, 2, 3
UNION ALL
SELECT 'shared', activity_year, ct_county_geoid5, COUNT(*)
FROM `justdata-ncrc.shared.de_hmda` WHERE STARTS_WITH(geoid5, '09') GROUP BY 1, 2, 3
ORDER BY activity_year, ct_county_geoid5, copy;

-- D2. No old county outside Connecticut.
SELECT COUNT(*) AS should_be_zero FROM `justdata-ncrc.shared.de_hmda`
WHERE ct_county_geoid5 IS NOT NULL AND NOT STARTS_WITH(geoid5, '09');

-- D3. Hartford County under LendSight's filters (compare with the header).
SELECT activity_year, COUNT(*) AS originations
FROM `justdata-ncrc.shared.de_hmda`
WHERE ct_county_geoid5 = '09003' AND activity_year >= 2021
  AND action_taken = '1' AND occupancy_type = '1' AND total_units IN ('1','2','3','4')
  AND construction_method = '1' AND (reverse_mortgage IS NULL OR reverse_mortgage != '1')
GROUP BY 1 ORDER BY 1;

-- =============================================================================
-- E. Builder changes (DataExplorer folder; not edited on this branch because
--    DataExplorer was out of scope). Apply the same three edits to BOTH
--    justdata/apps/dataexplorer/create_de_hmda_table.sql and
--    justdata/apps/dataexplorer/update_de_hmda_incremental.sql so a rebuild
--    keeps the column:
--
-- E1. Table schema (create_de_hmda_table.sql only), after geoid5:
--       ct_county_geoid5 STRING,  -- Connecticut old county of the tract (migration 35)
--
-- E2. INSERT column list: append ct_county_geoid5 after is_mmct.
--
-- E3. SELECT list: append, as the last column,
--       CASE
--         WHEN CAST(h.activity_year AS INT64) BETWEEN 2018 AND 2023
--              AND REGEXP_CONTAINS(LPAD(CAST(h.census_tract AS STRING), 11, '0'),
--                                  r'^090(0[13579]|1[135])[0-9]{6}$')
--         THEN SUBSTR(LPAD(CAST(h.census_tract AS STRING), 11, '0'), 1, 5)
--         WHEN CAST(h.activity_year AS INT64) >= 2024 THEN ct_county22.county_geoid5
--         ELSE NULL
--       END as ct_county_geoid5
--     and add this join next to the ct_xwalk joins (one row per tract, so it
--     never adds rows):
--       LEFT JOIN (
--         SELECT LPAD(CAST(Tract_fips_2022 AS STRING), 11, '0') AS tract_fips_2022,
--                ANY_VALUE(LPAD(CAST(county_fips_2020 AS STRING), 5, '0')) AS county_geoid5
--         FROM `justdata-ncrc.shared.ct_tract_crosswalk`
--         GROUP BY 1
--         HAVING COUNT(DISTINCT county_fips_2020) = 1
--       ) ct_county22
--         ON CAST(h.activity_year AS INT64) >= 2024
--         AND LPAD(CAST(h.census_tract AS STRING), 11, '0') = ct_county22.tract_fips_2022
-- =============================================================================
