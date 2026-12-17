-- Migration Script 31: sb_county_summary lender names from each lender's latest roster row
-- Source: hdma1-242116.sb.disclosure + sb.lenders
-- Destination: justdata-ncrc.bizsight.sb_county_summary
-- Built 2026-12-01; promoted only on Jad's approval.
--
-- Migration 30's query with one change: lender_name comes from the lender's
-- latest sb.lenders row for its agency code and respondent ID, not the roster
-- row for the loan year. The roster has no rows for 2023 or 2007-2015, so
-- those years read "Unknown" under the year match (L5 CRA methodology note,
-- 2026-11-28 section). Counts and amounts do not change: the latest-row join
-- gives exactly one roster row per lender. scripts/sync/main.py runs the same
-- query.

-- Step 1: build staging; validate that only lender_name differs from live.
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
  AND CAST(d.year AS INT64) <= 2024
GROUP BY d.year, d.geoid5, d.respondent_id, d.agency_code, l.sb_lender
    ;

-- Step 2 (after approval), in order, stopping at the first error:
-- CREATE TABLE `justdata-ncrc.bizsight.sb_county_summary_pre_latest_names`
--   COPY `justdata-ncrc.bizsight.sb_county_summary`
--   OPTIONS (expiration_timestamp = <30 days>);
-- CREATE OR REPLACE TABLE `justdata-ncrc.bizsight.sb_county_summary` AS
--   SELECT * FROM `justdata-ncrc.bizsight.sb_county_summary_stg`;
-- DROP TABLE `justdata-ncrc.bizsight.sb_county_summary_stg`;
