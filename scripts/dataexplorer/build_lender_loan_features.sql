-- Build justdata-ncrc.dataexplorer.lender_loan_features
-- One row per HMDA activity year, LEI and loan purpose. Counts only, no loan-level data.
-- Source: hdma1-242116.hmda.hmda (FFIEC HMDA LAR, read only).
-- Used by the DataExplorer Lender Report "Loan Features" table (Tier 1 lender background).
-- Rebuild after each annual HMDA load: run this whole statement again (CREATE OR REPLACE).
--
-- Field conventions (HMDA LAR codes):
--   1 = yes, 2 = no, 1111 = exempt (partial exemption reporters).
--   Adjustable rate = an introductory rate period is reported (not NA or Exempt).
--   Prepayment penalty = prepayment penalty term reported and greater than 0.
--   High rate spread = rate spread above 1.5 points (first lien) or 3.5 points (subordinate lien),
--   the same thresholds LendingPatterns and the CFPB use for higher-priced loans.

CREATE OR REPLACE TABLE `justdata-ncrc.dataexplorer.lender_loan_features`
CLUSTER BY lei AS
WITH base AS (
  SELECT
    SAFE_CAST(activity_year AS INT64) AS activity_year,
    lei,
    CAST(loan_purpose AS STRING) AS loan_purpose,
    CAST(action_taken AS STRING) AS action_taken,
    CAST(open_end_line_of_credit AS STRING) AS open_end,
    CAST(interest_only_payment AS STRING) AS interest_only,
    CAST(balloon_payment AS STRING) AS balloon,
    CAST(negative_amortization AS STRING) AS neg_amort,
    CAST(other_nonamortizing_features AS STRING) AS other_nonamort,
    prepayment_penalty_term,
    intro_rate_period,
    SAFE_CAST(loan_term AS INT64) AS loan_term_months,
    CAST(lien_status AS STRING) AS lien_status,
    CAST(loan_type AS STRING) AS loan_type,
    CAST(occupancy_type AS STRING) AS occupancy_type,
    SAFE_CAST(total_units AS INT64) AS total_units_int,
    CAST(total_units AS STRING) AS total_units_text,  -- 1-4 as digits; 5+ as bands '5-24', '25-49', '50-99', '100-149', '>149'
    CAST(construction_method AS STRING) AS construction_method,
    CAST(business_or_commercial_purpose AS STRING) AS business_purpose,
    CAST(reverse_mortgage AS STRING) AS reverse_mortgage,
    CAST(hoepa_status AS STRING) AS hoepa_status,
    rate_spread,
    SAFE_CAST(loan_amount AS FLOAT64) AS loan_amount
  FROM `hdma1-242116.hmda.hmda`
)
SELECT
  activity_year,
  lei,
  loan_purpose,
  -- Application outcomes (applications = actions 1 to 5, excludes purchased loans and preapproval requests)
  COUNTIF(action_taken IN ('1','2','3','4','5')) AS applications,
  COUNTIF(action_taken = '1') AS originations,
  COUNTIF(action_taken = '2') AS approved_not_accepted,
  COUNTIF(action_taken = '3') AS denied,
  COUNTIF(action_taken = '4') AS withdrawn,
  COUNTIF(action_taken = '5') AS incomplete,
  COUNTIF(action_taken = '6') AS purchased,
  -- Loan features, originations only
  SUM(IF(action_taken = '1', loan_amount, 0)) AS orig_loan_amount,
  COUNTIF(action_taken = '1' AND open_end = '1111') AS orig_exempt,
  COUNTIF(action_taken = '1' AND open_end = '1') AS orig_open_end,
  COUNTIF(action_taken = '1' AND interest_only = '1') AS orig_interest_only,
  COUNTIF(action_taken = '1' AND balloon = '1') AS orig_balloon,
  COUNTIF(action_taken = '1' AND neg_amort = '1') AS orig_negative_amortization,
  COUNTIF(action_taken = '1' AND other_nonamort = '1') AS orig_other_nonamortizing,
  COUNTIF(action_taken = '1' AND SAFE_CAST(prepayment_penalty_term AS INT64) > 0) AS orig_prepayment_penalty,
  COUNTIF(action_taken = '1' AND intro_rate_period IS NOT NULL
          AND intro_rate_period NOT IN ('NA', 'Exempt', '')) AS orig_adjustable_rate,
  COUNTIF(action_taken = '1' AND lien_status = '1') AS orig_first_lien,
  COUNTIF(action_taken = '1' AND lien_status = '2') AS orig_subordinate_lien,
  COUNTIF(action_taken = '1' AND loan_type = '1') AS orig_conventional,
  COUNTIF(action_taken = '1' AND loan_type = '2') AS orig_fha,
  COUNTIF(action_taken = '1' AND loan_type = '3') AS orig_va,
  COUNTIF(action_taken = '1' AND loan_type = '4') AS orig_usda,
  COUNTIF(action_taken = '1' AND loan_term_months <= 120) AS orig_term_10yr_or_less,
  COUNTIF(action_taken = '1' AND loan_term_months BETWEEN 121 AND 180) AS orig_term_11_15yr,
  COUNTIF(action_taken = '1' AND loan_term_months BETWEEN 181 AND 240) AS orig_term_16_20yr,
  COUNTIF(action_taken = '1' AND loan_term_months BETWEEN 241 AND 360) AS orig_term_21_30yr,
  COUNTIF(action_taken = '1' AND loan_term_months > 360) AS orig_term_over_30yr,
  COUNTIF(action_taken = '1' AND occupancy_type = '1') AS orig_principal_residence,
  COUNTIF(action_taken = '1' AND occupancy_type = '2') AS orig_second_residence,
  COUNTIF(action_taken = '1' AND occupancy_type = '3') AS orig_investment_property,
  COUNTIF(action_taken = '1' AND total_units_int BETWEEN 1 AND 4) AS orig_1_to_4_units,
  COUNTIF(action_taken = '1' AND total_units_text IN ('5-24', '25-49', '50-99', '100-149', '>149')) AS orig_5plus_units,
  COUNTIF(action_taken = '1' AND construction_method = '2') AS orig_manufactured,
  COUNTIF(action_taken = '1' AND business_purpose = '1') AS orig_business_purpose,
  COUNTIF(action_taken = '1' AND reverse_mortgage = '1') AS orig_reverse_mortgage,
  COUNTIF(action_taken = '1' AND hoepa_status = '1') AS orig_high_cost_hoepa,
  COUNTIF(action_taken = '1' AND rate_spread IS NOT NULL) AS orig_rate_spread_reported,
  COUNTIF(action_taken = '1' AND (
          (lien_status = '1' AND rate_spread > 1.5) OR
          (lien_status = '2' AND rate_spread > 3.5))) AS orig_high_rate_spread
FROM base
WHERE activity_year IS NOT NULL AND lei IS NOT NULL
GROUP BY activity_year, lei, loan_purpose;
