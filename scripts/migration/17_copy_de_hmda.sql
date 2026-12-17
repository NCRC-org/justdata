-- Migration Script 17: Copy de_hmda to justdata-ncrc
-- Source: hdma1-242116.justdata.de_hmda (~50M rows)
-- Destination: justdata-ncrc.shared.de_hmda
-- Type: Full copy (derived table - original source is hmda.hmda with joins)
-- Note: This is a large table, expect long execution time

-- Guard (2026-12-03): copy only a de_hmda with one row per source row and no
-- Connecticut loan outside Connecticut. A suffix-only tract join once copied
-- each legacy Connecticut loan into foreign counties, 2018-2023 (L5 "de_hmda
-- Connecticut duplication 2018-2023").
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

-- Create or replace the table with full copy from existing derived table
CREATE OR REPLACE TABLE `justdata-ncrc.shared.de_hmda` AS
SELECT *
FROM `hdma1-242116.justdata.de_hmda`;

-- Verify row count
SELECT 'de_hmda' as table_name, COUNT(*) as row_count
FROM `justdata-ncrc.shared.de_hmda`;
