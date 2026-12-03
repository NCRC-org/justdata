-- Copy raw de_hmda table to dataexplorer dataset for edge cases
-- This is a fallback for queries that need loan-level detail
-- Run this in BigQuery Console connected to justdata project

-- =============================================================================
-- Copy de_hmda (loan-level HMDA data)
-- WARNING: This is a large table (~50M rows). Only copy if needed.
-- =============================================================================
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

CREATE OR REPLACE TABLE `justdata-ncrc.dataexplorer.de_hmda`
PARTITION BY RANGE_BUCKET(activity_year, GENERATE_ARRAY(2018, 2030, 1))
CLUSTER BY geoid5, lei, loan_purpose
OPTIONS(
    description="Loan-level HMDA data for DataExplorer edge cases. Use summary tables when possible to reduce costs."
)
AS
SELECT *
FROM `hdma1-242116.justdata.de_hmda`;

-- =============================================================================
-- Verification
-- =============================================================================

-- Row counts by year
SELECT 
    activity_year as year,
    COUNT(*) as row_count
FROM `justdata-ncrc.dataexplorer.de_hmda`
GROUP BY year
ORDER BY year;

-- Compare totals
SELECT 
    'dataexplorer.de_hmda' as source,
    COUNT(*) as total_rows
FROM `justdata-ncrc.dataexplorer.de_hmda`
UNION ALL
SELECT 
    'source.de_hmda' as source,
    COUNT(*) as total_rows
FROM `hdma1-242116.justdata.de_hmda`;

-- Table size
SELECT 
    table_id,
    ROUND(size_bytes / (1024*1024*1024), 2) as size_gb,
    row_count
FROM `justdata-ncrc.dataexplorer.__TABLES__`
WHERE table_id = 'de_hmda';
