"""LendSight queries for a Connecticut old county (09001-09015).

lendsight.de_hmda_county_summary and de_hmda_tract_summary are keyed by
geoid5, which is the planning region for every Connecticut HMDA row, so an old
county is not in them. These queries build the same rows at query time from
de_hmda, picking the county's loans by census tract
(ct_geography.hmda_old_county_predicate). The aggregations and filters are the
summary builders' (scripts/sync/main.py SYNC_SQL, migrations 05 and 06), so an
old-county report and a region report count loans the same way.

Cost: about 60 MB per year per query on the partitioned copy
(ct_geography.hmda_old_county_table). Planning regions keep using the summaries.
"""

from justdata.shared.utils import ct_geography

# LendSight scope: originations, owner-occupied, 1-4 units, site-built, not reverse,
# first lien for purchase and refinance (home equity keeps all liens).
_SCOPE = """h.action_taken = '1' AND h.occupancy_type = '1' AND h.total_units IN ('1','2','3','4')
          AND h.construction_method = '1' AND (h.reverse_mortgage IS NULL OR h.reverse_mortgage != '1')
          AND (h.loan_purpose IN ('2','4') OR h.lien_status = '1')"""


def county_summary_sql(geoid5: str, year: int, purpose_filter: str) -> str:
    """Rows shaped like de_hmda_county_summary for one old county and year."""
    g = ct_geography.norm(geoid5)
    return f"""
        SELECT
            lei,
            activity_year AS year,
            '{g}' AS geoid5,
            '{ct_geography.county_state(g)}' AS county_state,
            loan_purpose,
            MAX(lender_name) AS lender_name,
            COUNT(*) AS total_originations,
            COUNTIF(is_hispanic) AS hispanic_originations,
            COUNTIF(is_black) AS black_originations,
            COUNTIF(is_asian) AS asian_originations,
            COUNTIF(is_white) AS white_originations,
            COUNTIF(is_native_american) AS native_american_originations,
            COUNTIF(is_hopi) AS hopi_originations,
            COUNTIF(is_multi_racial) AS multi_racial_originations,
            COUNTIF(is_lmib) AS lmib_originations,
            COUNTIF(is_low_income_borrower) AS low_income_borrower_originations,
            COUNTIF(is_moderate_income_borrower) AS moderate_income_borrower_originations,
            COUNTIF(is_middle_income_borrower) AS middle_income_borrower_originations,
            COUNTIF(is_upper_income_borrower) AS upper_income_borrower_originations,
            COUNTIF(is_lmict) AS lmict_originations,
            COUNTIF(is_mmct) AS mmct_originations,
            SUM(loan_amount) AS total_loan_amount,
            AVG(loan_amount) AS avg_loan_amount,
            AVG(SAFE_CAST(property_value AS FLOAT64)) AS avg_property_value,
            AVG(SAFE_CAST(interest_rate AS FLOAT64)) AS avg_interest_rate,
            AVG(SAFE_CAST(total_loan_costs AS FLOAT64)) AS avg_total_loan_costs,
            AVG(SAFE_CAST(origination_charges AS FLOAT64)) AS avg_origination_charges,
            COUNTIF(has_demographic_data) AS loans_with_demographic_data
        FROM `{ct_geography.hmda_old_county_table()}` h
        WHERE h.activity_year = {int(year)}
          AND {ct_geography.hmda_old_county_predicate(g, 'h')}
          AND {_SCOPE}
          AND {purpose_filter}
        GROUP BY lei, year, loan_purpose
        ORDER BY lender_name, year
    """


def tract_summary_sql(geoid5: str, year: int, purpose_filter: str) -> str:
    """Rows shaped like LendSight's tract-summary query (placeholders included)
    for one old county and year."""
    g = ct_geography.norm(geoid5)
    return f"""
        SELECT
            lei,
            activity_year AS year,
            '{g}' AS geoid5,
            '{ct_geography.county_state(g)}' AS county_state,
            tract_code,
            tract_minority_population_percent,
            tract_to_msa_income_percentage,
            loan_purpose,
            MAX(lender_name) AS lender_name,
            COUNT(*) AS total_originations,
            COUNTIF(is_hispanic) AS hispanic_originations,
            COUNTIF(is_black) AS black_originations,
            COUNTIF(is_asian) AS asian_originations,
            COUNTIF(is_white) AS white_originations,
            0 AS native_american_originations,
            0 AS hopi_originations,
            0 AS multi_racial_originations,
            0 AS lmib_originations,
            0 AS low_income_borrower_originations,
            0 AS moderate_income_borrower_originations,
            0 AS middle_income_borrower_originations,
            0 AS upper_income_borrower_originations,
            COUNTIF(is_lmict) AS lmict_originations,
            COUNTIF(is_low_income_tract) AS low_income_tract_originations,
            COUNTIF(is_moderate_income_tract) AS moderate_income_tract_originations,
            COUNTIF(is_middle_income_tract) AS middle_income_tract_originations,
            COUNTIF(is_upper_income_tract) AS upper_income_tract_originations,
            COUNTIF(is_mmct) AS mmct_originations,
            SUM(loan_amount) AS total_loan_amount,
            0.0 AS avg_loan_amount,
            0.0 AS avg_property_value,
            0.0 AS avg_interest_rate,
            0.0 AS avg_total_loan_costs,
            0.0 AS avg_origination_charges,
            0 AS loans_with_demographic_data
        FROM `{ct_geography.hmda_old_county_table()}` h
        WHERE h.activity_year = {int(year)}
          AND {ct_geography.hmda_old_county_predicate(g, 'h')}
          AND {_SCOPE}
          AND {purpose_filter}
        GROUP BY lei, year, tract_code, tract_minority_population_percent,
            tract_to_msa_income_percentage, loan_purpose
        ORDER BY lender_name, tract_code, year
    """
