-- Migration Script 30: sb_county_summary keyed on agency code plus respondent ID
-- Source: hdma1-242116.sb.disclosure + sb.lenders
-- Destination: justdata-ncrc.bizsight.sb_county_summary
-- Run: 2026-12-01 (Jad's approval). Methodology: L5 "CRA Small Business Lending --
-- BigQuery Access and Methodology (canonical)", 2026-12-01 section.
--
-- Migration 29's query with agency_code in the grouping and in the sb.lenders
-- match. A respondent ID is unique only within its agency; matching on the ID
-- and year alone wrote every county row of the eight shared IDs twice
-- (95,160 loans and $11.5B overcounted, 2016-2024). Years stop at 2024; 2025
-- is its own staged change (Workflow 13688884387). scripts/sync/main.py runs
-- the same query.

-- Step 1: build staging, then validate against sb.disclosure (totals by year,
-- no duplicate (year, geoid5, respondent_id, agency_code) rows).
CREATE TABLE `justdata-ncrc.bizsight.sb_county_summary_stg` AS
SELECT
    CAST(d.year AS INT64) as year,
    d.geoid5,
    d.respondent_id,
    d.agency_code,
    COALESCE(l.sb_lender, 'Unknown') as lender_name,
    SUM(d.num_under_100k) as num_under_100k,
    SUM(d.num_100k_250k) as num_100k_250k,
    SUM(d.num_250k_1m) as num_250k_1m,
    SUM(d.num_under_100k + d.num_100k_250k + d.num_250k_1m) as total_loans,
    SUM(d.amt_under_100k) as amt_under_100k,
    SUM(d.amt_100k_250k) as amt_100k_250k,
    SUM(d.amt_250k_1m) as amt_250k_1m,
    SUM(d.numsbrev_under_1m) as numsbrev_under_1m,
    SUM(d.amtsbrev_under_1m) as amtsbrev_under_1m,
    SUM(CASE WHEN d.income_group_total IN ('1','2','001','002','003','004','005','006','007','008','5','6','7','8','101','102')
        THEN d.num_under_100k + d.num_100k_250k + d.num_250k_1m ELSE 0 END) as lmi_tract_loans,
    SUM(CASE WHEN d.income_group_total IN ('1','001','002','003','004','005','5','101')
        THEN d.num_under_100k + d.num_100k_250k + d.num_250k_1m ELSE 0 END) as low_income_loans,
    SUM(CASE WHEN d.income_group_total IN ('2','006','007','008','6','7','8','102')
        THEN d.num_under_100k + d.num_100k_250k + d.num_250k_1m ELSE 0 END) as moderate_income_loans,
    SUM(CASE WHEN d.income_group_total IN ('3','4','009','010','011','012','013','9','10','11','12','13','103','104')
        THEN d.num_under_100k + d.num_100k_250k + d.num_250k_1m ELSE 0 END) as midu_income_loans,
    SUM(CASE WHEN d.income_group_total IN ('14','15','014','015','105','106')
        THEN d.num_under_100k + d.num_100k_250k + d.num_250k_1m ELSE 0 END) as unknown_income_loans,
    SUM(CASE WHEN d.income_group_total IN ('1','2','001','002','003','004','005','006','007','008','5','6','7','8','101','102')
        THEN d.amt_under_100k + d.amt_100k_250k + d.amt_250k_1m ELSE 0 END) as lmi_tract_amount,
    SUM(CASE WHEN d.income_group_total IN ('1','001','002','003','004','005','5','101')
        THEN d.amt_under_100k + d.amt_100k_250k + d.amt_250k_1m ELSE 0 END) as low_income_amount,
    SUM(CASE WHEN d.income_group_total IN ('2','006','007','008','6','7','8','102')
        THEN d.amt_under_100k + d.amt_100k_250k + d.amt_250k_1m ELSE 0 END) as moderate_income_amount,
    SUM(CASE WHEN d.income_group_total IN ('3','4','009','010','011','012','013','9','10','11','12','13','103','104')
        THEN d.amt_under_100k + d.amt_100k_250k + d.amt_250k_1m ELSE 0 END) as midu_income_amount,
    SUM(CASE WHEN d.income_group_total IN ('14','15','014','015','105','106')
        THEN d.amt_under_100k + d.amt_100k_250k + d.amt_250k_1m ELSE 0 END) as unknown_income_amount
FROM `hdma1-242116.sb.disclosure` d
LEFT JOIN `hdma1-242116.sb.lenders` l
    ON d.respondent_id = l.sb_resid AND d.agency_code = l.sb_agency AND d.year = l.sb_year
WHERE d.geoid5 IS NOT NULL
  AND CAST(d.year AS INT64) <= 2024
GROUP BY d.year, d.geoid5, d.respondent_id, d.agency_code, l.sb_lender
    ;

-- Step 2 (after approval). BigQuery allows no DDL in a transaction, so these
-- run in order as one script that stops at the first error.
CREATE TABLE `justdata-ncrc.bizsight.sb_county_summary_pre_agency_fix`
  COPY `justdata-ncrc.bizsight.sb_county_summary`
  OPTIONS (expiration_timestamp = TIMESTAMP '2026-12-31 00:00:00+00',
           description = 'sb_county_summary before the agency-code lender key fix (2026-12-01). Kept 30 days.');
ASSERT (SELECT COUNT(*) FROM `justdata-ncrc.bizsight.sb_county_summary_pre_agency_fix`) = 1777932 AS 'backup row count';
CREATE OR REPLACE TABLE `justdata-ncrc.bizsight.sb_county_summary` AS SELECT * FROM `justdata-ncrc.bizsight.sb_county_summary_stg`;
ASSERT (SELECT COUNT(*) FROM `justdata-ncrc.bizsight.sb_county_summary`) = 1775012 AS 'live row count after replace';
DROP TABLE `justdata-ncrc.bizsight.sb_county_summary_stg`;
