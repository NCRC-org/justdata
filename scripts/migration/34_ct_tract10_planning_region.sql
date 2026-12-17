-- Migration Script 34: Connecticut 2010 census tract -> planning region
-- Source: justdata-ncrc.shared.ct_tract_rel_2020_2010 (Census Bureau 2020-to-2010
--         tract relationship file for Connecticut, loaded unchanged from
--         https://www2.census.gov/geo/docs/maps-data/data/rel2020/tract/tab20_tract20_tract10_st09.txt
--         on 2026-12-07; the same file is in hdma1-242116.geo.ct_tract_rel_2020_2010)
--         + justdata-ncrc.shared.ct_tract_crosswalk (2020 tract -> planning region)
-- Destination: justdata-ncrc.shared.ct_tract10_planning_region
-- Monday: Workflow 13707689360 (approved by Jay 2026-12-03).
--
-- Rule (no thresholds): a 2010 tract gets a planning region only when EVERY
-- 2020 tract it intersects (any land or water overlap in the relationship file)
-- is in ct_tract_crosswalk and all of them are in the same planning region.
-- Otherwise it gets no row, and the de_hmda builders leave the loan under its
-- legacy county code.
--
-- The de_hmda builders use this table only as a fallback, after the full-tract
-- match to ct_tract_crosswalk, for legacy Connecticut rows (county 09001-09015)
-- that the 2020 crosswalk does not place (2010 tracts, HMDA 2018-2021).
--
-- Built 2026-12-07: 839 2010 tracts in the file; 825 get a region. 8 span two
-- regions; 6 touch a water-only 2020 tract that the crosswalk does not list.

CREATE TABLE `justdata-ncrc.shared.ct_tract10_planning_region`
OPTIONS (description = 'Connecticut 2010 census tract to 2022 planning region (ce_fips_2022). A 2010 tract is listed only when every 2020 tract it intersects (Census 2020-to-2010 relationship file, shared.ct_tract_rel_2020_2010) is in shared.ct_tract_crosswalk and all are in one planning region. Fallback for legacy Connecticut HMDA rows on 2010 tracts in de_hmda. Built by scripts/migration/34_ct_tract10_planning_region.sql, 2026-12-07.')
AS
WITH xwalk AS (
  SELECT LPAD(CAST(tract_fips_2020 AS STRING), 11, '0') AS tract_fips_2020,
         ANY_VALUE(LPAD(CAST(ce_fips_2022 AS STRING), 5, '0')) AS planning_region_geoid5
  FROM `justdata-ncrc.shared.ct_tract_crosswalk`
  GROUP BY 1
  HAVING COUNT(DISTINCT ce_fips_2022) = 1
),
rel AS (
  SELECT r.GEOID_TRACT_10 AS tract_fips_2010, x.planning_region_geoid5 AS region
  FROM `justdata-ncrc.shared.ct_tract_rel_2020_2010` r
  LEFT JOIN xwalk x ON x.tract_fips_2020 = r.GEOID_TRACT_20
)
SELECT tract_fips_2010,
       ANY_VALUE(region) AS planning_region_geoid5,
       COUNT(*) AS tracts_2020_intersected
FROM rel
GROUP BY tract_fips_2010
HAVING COUNTIF(region IS NULL) = 0
   AND COUNT(DISTINCT region) = 1;
