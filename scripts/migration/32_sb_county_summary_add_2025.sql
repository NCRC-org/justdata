-- Migration Script 32: add 2025 to sb_county_summary
-- Source: hdma1-242116.sb.disclosure + sb.lenders
-- Destination: justdata-ncrc.bizsight.sb_county_summary
-- Built and promoted 2026-12-03 on Jad's approval (Workflow 13688884387).
--
-- Migration 31's query with the year cap raised from 2024 to 2025. BizSight's
-- window moves to 2021-2025 in the same change (config SB_LATEST_YEAR).
-- scripts/sync/main.py runs the same query.
--
-- Validated before promotion: every year 2007-2025 equals sb.disclosure in
-- loans, dollars and revenue-under-$1M counts; zero duplicate
-- (year, geoid5, respondent_id, agency_code) keys; 2007-2024 identical to the
-- live table row for row. 2025 adds 109,659 rows. Live after promotion:
-- 1,884,671 rows.

-- Step 1: build staging.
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
LEFT JOIN (
    -- Each lender's latest roster row, never matched by year: the
    -- roster has no 2023 (or 2007-2015) rows (L5 CRA methodology note,
    -- 2026-11-28 section).
    SELECT sb_resid, sb_agency, sb_lender
    FROM `hdma1-242116.sb.lenders`
    WHERE TRUE
    QUALIFY ROW_NUMBER() OVER (PARTITION BY sb_agency, sb_resid ORDER BY sb_year DESC) = 1
) l
    ON d.respondent_id = l.sb_resid AND d.agency_code = l.sb_agency
WHERE d.geoid5 IS NOT NULL
  AND CAST(d.year AS INT64) <= 2025
GROUP BY d.year, d.geoid5, d.respondent_id, d.agency_code, l.sb_lender
    ;

-- Step 2, as run on 2026-12-03 (one script; each ASSERT stops it on failure):
-- CREATE TABLE `justdata-ncrc.bizsight.sb_county_summary_pre_2025`
--   COPY `justdata-ncrc.bizsight.sb_county_summary`;   -- expires 2027-01-02
-- ASSERT backup = 1,775,012 rows
-- CREATE OR REPLACE TABLE `justdata-ncrc.bizsight.sb_county_summary`
--   COPY `justdata-ncrc.bizsight.sb_county_summary_stg`;
-- ASSERT live = 1,884,671 rows; 2025 = 109,659 rows; zero duplicate keys;
-- ASSERT 2007-2024 identical to the backup in both directions
-- DROP TABLE `justdata-ncrc.bizsight.sb_county_summary_stg`;
