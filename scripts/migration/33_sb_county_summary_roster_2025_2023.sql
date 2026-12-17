-- Migration Script 33: sb_county_summary lender names after the 2025 and 2023 roster load
-- Source: hdma1-242116.sb.disclosure + sb.lenders
-- Destination: justdata-ncrc.bizsight.sb_county_summary
-- Run 2026-12-07 on Jad's instruction (Monday 13688884387).
--
-- The FFIEC CRA transmittal rosters for 2025 (720 lenders) and 2023 (721) were
-- appended to hdma1-242116.sb.lenders and justdata-ncrc.bizsight.sb_lenders
-- (sb_resid padded to 10, sb_rssd without leading zeros, as in 2016-2022).
-- This rebuilds the summary with migration 32's query UNCHANGED, so names come
-- from each lender's latest roster row (now 2025 where a lender filed in 2025).
-- Loans, dollars and keys do not change; only lender_name can.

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

-- Step 2: see the run record below.
