#!/usr/bin/env python3
"""
Lender Analysis Report Builder
Builds report data structures for lender analysis reports.
Shows last 3 years with Subject/Peer/Difference columns for each year.
"""

from justdata.shared.utils.geo_data import place_label
import pandas as pd
import numpy as np
import logging
from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime

from justdata.shared.utils.name_utils import strip_trailing_punctuation

logger = logging.getLogger(__name__)

# Optional import for chi-squared testing
try:
    from scipy.stats import chi2_contingency
    SCIPY_AVAILABLE = True
except ImportError:
    SCIPY_AVAILABLE = False
    logger.warning("scipy not available. Chi-squared testing will be disabled.")

# Import LendSight's proven table building functions
from justdata.apps.lendsight.report_builder import (
    create_demographic_overview_table,
    create_income_borrowers_table,
    create_income_tracts_table,
    create_minority_tracts_table,
)
from justdata.apps.lendsight.hud_processor import get_hud_data_for_counties
from justdata.shared.utils.race_disclosure import (
    disclosure as race_disclosure,
    excluded_clause,
    totals as race_totals,
    year_rows as race_year_rows,
)


# A gap is only tested when there are enough loans to support a claim (Jay,
# 2026-12-02): "If there aren't enough loans to test, then we don't make claims
# about it." The lender needs MIN_LOANS_FOR_TEST loans in the year, and every
# expected cell must be at least 5 (the chi-squared validity rule). Otherwise the
# test returns None ("not tested"), never False ("not significant").
MIN_LOANS_FOR_TEST = 30
MIN_EXPECTED_CELL = 5



def _signed_dollars(value: float) -> str:
    """A dollar gap with its sign first: "+$1,234" or "-$59,929" (not "$-59,929")."""
    whole = round(value)
    return ('-' if whole < 0 else '+') + f"${abs(whole):,.0f}"

def chi_squared_test_significant(
    subject_with: int,
    subject_total: int,
    peer_with: int,
    peer_total: int,
    alpha: float = 0.05
):
    """
    Perform chi-squared test to determine if the difference between subject and peer is statistically significant.
    
    Args:
        subject_with: Count of subject loans with the characteristic
        subject_total: Total count of subject loans
        peer_with: Count of peer loans with the characteristic
        peer_total: Total count of peer loans
        alpha: Significance level (default 0.05)
        
    Returns:
        True if significant, False if tested and not significant, None if there
        were too few loans to test (no claim is made either way)
    """
    if subject_total < MIN_LOANS_FOR_TEST or peer_total == 0:
        return None
    
    # Create 2x2 contingency table
    # Row 1: Subject (with, without)
    # Row 2: Peer (with, without)
    subject_without = subject_total - subject_with
    peer_without = peer_total - peer_with
    
    contingency_table = np.array([
        [subject_with, subject_without],
        [peer_with, peer_without]
    ])
    
    # Check if any cell has expected frequency < 5 (chi-squared assumption)
    # If so, we might want to use Fisher's exact test, but for now we'll proceed
    # with a warning if expected frequencies are too low
    
    if not SCIPY_AVAILABLE:
        # If scipy is not available, nothing is tested
        logger.debug(f"Chi-squared test skipped: scipy not available. Would test: subject={subject_with}/{subject_total}, peer={peer_with}/{peer_total}")
        return None
    
    try:
        chi2, p_value, dof, expected = chi2_contingency(contingency_table)
        if np.any(expected < MIN_EXPECTED_CELL):
            return None  # too few loans for a valid test: make no claim
        return bool(p_value < alpha)
    except Exception as e:
        logger.warning(f"Error in chi-squared test: {e}")
        return None


def calculate_peer_average(df: pd.DataFrame, metric_col: str, total_col: str = 'total_originations') -> float:
    """
    Calculate weighted average for a metric across all peer lenders.
    
    Args:
        df: DataFrame with peer lender data
        metric_col: Column name for the metric (e.g., 'hispanic_originations')
        total_col: Column name for total loans (for weighting)
        
    Returns:
        Weighted average percentage
    """
    if df.empty or metric_col not in df.columns:
        return 0.0
    
    total_metric = df[metric_col].sum()
    total_loans = df[total_col].sum() if total_col in df.columns else len(df)
    
    if total_loans > 0:
        return (total_metric / total_loans) * 100
    return 0.0



def _cost_averages(year_df: pd.DataFrame):
    """Loan cost averages for one set of rows. Each average counts only the loans that
    report that value, and down payment or equity only loans that report both property
    value and loan amount. Missing values come back as 0.0, as before."""
    from justdata.apps.dataexplorer.report_builder.sections.loan_costs import (
        _wmean, cost_weights, weighted_downpayment)

    def mean(field):
        value = _wmean(year_df[f'avg_{field}'], cost_weights(year_df, field))
        return 0.0 if pd.isna(value) else float(value)

    downpayment = weighted_downpayment(year_df)
    return (mean('property_value'), mean('loan_amount'), 0.0 if pd.isna(downpayment) else float(downpayment),
            mean('interest_rate'), mean('total_loan_costs'), mean('origination_charges'))


def create_lender_comparison_table(
    subject_df: pd.DataFrame,
    peer_df: pd.DataFrame,
    years: List[int],
    metric_configs: List[tuple],
    format_type: str = 'percentage'
) -> pd.DataFrame:
    """
    Create a comparison table with Subject/Peer/Diff columns for each year.
    Years are shown in a note row above the header.
    
    Args:
        subject_df: DataFrame with subject lender data
        peer_df: DataFrame with peer lender data (aggregated)
        years: List of years (should be last 3 years)
        metric_configs: List of (metric_name, metric_key, format_type) tuples
        format_type: 'percentage', 'currency', or 'count'
        
    Returns:
        DataFrame with Metric column and Subject/Peer/Diff columns for each year.
        Also includes a 'year_labels' key in the metadata for the year header row.
    """
    if subject_df.empty:
        return pd.DataFrame()
    
    # The years the caller chose (build_lender_report passes the page's 3 or the Excel download's 5)
    recent_years = sorted(years)
    
    rows = []
    for metric_name, metric_key, metric_format in metric_configs:
        row = {'Metric': metric_name}
        
        for year in recent_years:
            # Filter to this year
            subject_year_df = subject_df[subject_df['year'] == year] if 'year' in subject_df.columns else pd.DataFrame()
            peer_year_df = peer_df[peer_df['year'] == year] if 'year' in peer_df.columns else pd.DataFrame()
            
            if subject_year_df.empty:
                row[f'{year}_Subject'] = 'N/A'
                row[f'{year}_Peer'] = 'N/A'
                row[f'{year}_Diff'] = 'N/A'
                continue
            
            # Calculate subject value
            if metric_key in subject_year_df.columns:
                if metric_format == 'percentage':
                    # Calculate percentage
                    # For race/ethnicity metrics, use loans_with_demographic_data as denominator
                    # For other metrics, use total_originations
                    is_race_metric = metric_key in ['hispanic_originations', 'black_originations', 'white_originations',
                                                     'asian_originations', 'native_american_originations', 'hopi_originations',
                                                     'multi_racial_originations']
                    
                    if is_race_metric and 'loans_with_demographic_data' in subject_year_df.columns:
                        subject_total = subject_year_df['loans_with_demographic_data'].sum()
                        if subject_total == 0:
                            # Fallback to total_originations if loans_with_demographic_data is 0
                            subject_total = subject_year_df['total_originations'].sum() if 'total_originations' in subject_year_df.columns else 0
                    else:
                        subject_total = subject_year_df['total_originations'].sum() if 'total_originations' in subject_year_df.columns else 0
                    
                    if subject_total > 0:
                        subject_metric = subject_year_df[metric_key].sum()
                        subject_value = (subject_metric / subject_total * 100)
                    else:
                        subject_value = 0.0
                elif metric_format == 'currency':
                    # Average currency value
                    subject_value = subject_year_df[metric_key].mean() if metric_key in subject_year_df.columns else 0.0
                else:  # count
                    subject_value = float(subject_year_df[metric_key].sum())
            else:
                subject_value = 0.0
            
            # Calculate peer average. With no peer rows (or a zero peer denominator)
            # there is nothing to compare, so the peer cell and difference show N/A.
            peer_missing = peer_year_df.empty or metric_key not in peer_year_df.columns
            if not peer_missing and metric_format == 'percentage':
                peer_den = peer_year_df['total_originations'].sum() if 'total_originations' in peer_year_df.columns else 0
                if not peer_den or pd.isna(peer_den):
                    peer_missing = True
            if not peer_missing:
                if metric_format == 'percentage':
                    # For race/ethnicity metrics, use loans_with_demographic_data as denominator
                    is_race_metric = metric_key in ['hispanic_originations', 'black_originations', 'white_originations',
                                                     'asian_originations', 'native_american_originations', 'hopi_originations',
                                                     'multi_racial_originations']
                    if is_race_metric and 'loans_with_demographic_data' in peer_year_df.columns:
                        # Calculate weighted average using loans_with_demographic_data as denominator
                        total_metric = peer_year_df[metric_key].sum()
                        total_with_demo = peer_year_df['loans_with_demographic_data'].sum()
                        if total_with_demo > 0:
                            peer_value = (total_metric / total_with_demo) * 100
                        else:
                            # Fallback to calculate_peer_average if loans_with_demographic_data is 0
                            peer_value = calculate_peer_average(peer_year_df, metric_key)
                    else:
                        peer_value = calculate_peer_average(peer_year_df, metric_key)
                elif metric_format == 'currency':
                    peer_value = float(peer_year_df[metric_key].mean()) if len(peer_year_df) > 0 else 0.0
                else:  # count
                    peer_value = float(peer_year_df[metric_key].sum())
            else:
                peer_value = 0.0
                logger.debug(f"No peer data for {metric_key} in year {year}")
            
            # Calculate raw counts for chi-squared test (for percentage metrics)
            subject_with_count = 0
            subject_total_count = 0
            peer_with_count = 0
            peer_total_count = 0
            is_significant = None
            
            if metric_format == 'percentage':
                # Get raw counts for chi-squared test
                # For race metrics, use loans_with_demographic_data as total
                is_race_metric = metric_key in ['hispanic_originations', 'black_originations', 'white_originations',
                                                 'asian_originations', 'native_american_originations', 'hopi_originations',
                                                 'multi_racial_originations']
                
                if metric_key in subject_year_df.columns:
                    subject_with_count = int(subject_year_df[metric_key].sum())
                    if is_race_metric and 'loans_with_demographic_data' in subject_year_df.columns:
                        subject_total_count = int(subject_year_df['loans_with_demographic_data'].sum())
                        if subject_total_count == 0:
                            subject_total_count = int(subject_year_df['total_originations'].sum()) if 'total_originations' in subject_year_df.columns else 0
                    else:
                        subject_total_count = int(subject_year_df['total_originations'].sum()) if 'total_originations' in subject_year_df.columns else 0
                else:
                    subject_with_count = 0
                    subject_total_count = 0
                
                if not peer_year_df.empty and metric_key in peer_year_df.columns:
                    peer_with_count = int(peer_year_df[metric_key].sum())
                    if is_race_metric and 'loans_with_demographic_data' in peer_year_df.columns:
                        peer_total_count = int(peer_year_df['loans_with_demographic_data'].sum())
                        if peer_total_count == 0:
                            peer_total_count = int(peer_year_df['total_originations'].sum()) if 'total_originations' in peer_year_df.columns else 0
                    else:
                        peer_total_count = int(peer_year_df['total_originations'].sum()) if 'total_originations' in peer_year_df.columns else 0
                else:
                    peer_with_count = 0
                    peer_total_count = 0
                
                # Perform chi-squared test
                if subject_total_count > 0 and peer_total_count > 0:
                    is_significant = chi_squared_test_significant(
                        subject_with_count,
                        subject_total_count,
                        peer_with_count,
                        peer_total_count
                    )
            
            # Format values
            if metric_format == 'percentage':
                subject_str = f"{subject_value:.1f}%"
                peer_str = f"{peer_value:.1f}%"
                # Calculate difference in percentage points
                difference = float(subject_value) - float(peer_value)
                if pd.isna(difference) or not isinstance(difference, (int, float)):
                    diff_str = 'N/A'
                    is_significant = None
                else:
                    diff_str = f"{difference:+.1f}pp"
                    # Add asterisk if significant and negative
                    if is_significant and difference < 0:
                        diff_str += '*'
            elif metric_format == 'currency':
                subject_str = f"${subject_value:,.0f}"
                peer_str = f"${peer_value:,.0f}"
                difference = float(subject_value) - float(peer_value)
                if pd.isna(difference) or not isinstance(difference, (int, float)):
                    diff_str = 'N/A'
                else:
                    diff_str = _signed_dollars(difference)
            else:  # count
                subject_str = f"{int(subject_value):,}"
                peer_str = f"{int(peer_value):,}"
                difference = float(subject_value) - float(peer_value)
                if pd.isna(difference) or not isinstance(difference, (int, float)):
                    diff_str = 'N/A'
                else:
                    diff_str = f"{int(difference):+,}"

            if peer_missing:
                peer_str = 'N/A'
                diff_str = 'N/A'
                difference = float('nan')
                is_significant = None
            
            row[f'{year}_Subject'] = subject_str
            row[f'{year}_Peer'] = peer_str
            # Don't calculate diff for Total Loans
            if metric_name == 'Total Loans':
                row[f'{year}_Diff'] = '—'  # Use em dash to indicate no diff
                row[f'{year}_Diff_Significant'] = False
                row[f'{year}_Diff_IsNegative'] = False
            else:
                row[f'{year}_Diff'] = diff_str
                row[f'{year}_Diff_Significant'] = is_significant
                row[f'{year}_Diff_Tested'] = is_significant is not None
                row[f'{year}_Diff_IsNegative'] = difference < 0 if isinstance(difference, (int, float)) and not pd.isna(difference) else False
                # Debug logging
                if not peer_missing and (diff_str == 'N/A' or diff_str == ''):
                    logger.warning(f"Diff calculation issue for {metric_name} in year {year}: subject={subject_value}, peer={peer_value}, diff_str={diff_str}")
        
        rows.append(row)
    
    result_df = pd.DataFrame(rows)
    return result_df


def create_lender_race_ethnicity_comparison_table(
    subject_df: pd.DataFrame,
    peer_df: pd.DataFrame,
    years: List[int],
    census_data: Dict = None
) -> pd.DataFrame:
    """
    Create loans by race and ethnicity comparison table.
    
    Structure: Metric | 2022 Subject | 2022 Peer | 2022 Difference | 2023 Subject | ...
    """
    if subject_df.empty:
        return pd.DataFrame()
    
    # Get race columns
    race_columns = ['hispanic_originations', 'black_originations', 'white_originations', 
                   'asian_originations', 'native_american_originations', 'hopi_originations',
                   'multi_racial_originations']
    
    # Check which race columns exist
    available_races = [col for col in race_columns if col in subject_df.columns]
    if not available_races:
        logger.warning("No race/ethnicity columns found in subject data")
        return pd.DataFrame()
    
    # Every race and ethnicity group is always shown, in a fixed order, even at 0%: a lender
    # with almost no Black or Hispanic borrowers is itself the finding, so no row is dropped.
    race_names = {
        'hispanic_originations': 'Hispanic (%)',
        'black_originations': 'Black (%)',
        'white_originations': 'White (%)',
        'asian_originations': 'Asian (%)',
        'native_american_originations': 'Native American (%)',
        'hopi_originations': 'Hawaiian/Pacific Islander (%)',
        'multi_racial_originations': 'Multi-Racial (non-Hispanic and two or more races) (%)'
    }
    included_races = [(race_names[c], c, 'percentage') for c in race_columns if c in available_races]

    # Add Total Loans row
    metric_configs = [('Total Loans', 'total_originations', 'count')] + included_races
    
    return create_lender_comparison_table(subject_df, peer_df, years, metric_configs, format_type='percentage')


def create_lender_borrower_income_comparison_table(
    subject_df: pd.DataFrame,
    peer_df: pd.DataFrame,
    years: List[int],
    hud_data: Dict = None
) -> pd.DataFrame:
    """
    Create loans by borrower income comparison table.
    """
    if subject_df.empty:
        return pd.DataFrame()
    
    required_cols = ['total_originations', 'lmib_originations', 
                     'low_income_borrower_originations', 'moderate_income_borrower_originations',
                     'middle_income_borrower_originations', 'upper_income_borrower_originations']
    
    if not all(col in subject_df.columns for col in required_cols):
        logger.warning("Missing required income columns")
        return pd.DataFrame()
    
    metric_configs = [
        ('Total Loans', 'total_originations', 'count'),
        ('Low to Moderate Income Borrowers (%) (≤80% of AMFI)', 'lmib_originations', 'percentage'),
        ('Low Income Borrowers (%) (≤50% of AMFI)', 'low_income_borrower_originations', 'percentage'),
        ('Moderate Income Borrowers (%) (>50% and ≤80% of AMFI)', 'moderate_income_borrower_originations', 'percentage'),
        ('Middle Income Borrowers (%) (>80% and ≤120% of AMFI)', 'middle_income_borrower_originations', 'percentage'),
        ('Upper Income Borrowers (%) (>120% of AMFI)', 'upper_income_borrower_originations', 'percentage')
    ]
    
    return create_lender_comparison_table(subject_df, peer_df, years, metric_configs, format_type='percentage')


def create_lender_neighborhood_income_comparison_table(
    subject_df: pd.DataFrame,
    peer_df: pd.DataFrame,
    years: List[int],
    hud_data: Dict = None,
    census_data: Dict = None
) -> pd.DataFrame:
    """
    Create loans by neighborhood income comparison table.
    """
    if subject_df.empty:
        return pd.DataFrame()
    
    required_cols = ['total_originations', 'lmict_originations',
                     'low_income_tract_originations', 'moderate_income_tract_originations',
                     'middle_income_tract_originations', 'upper_income_tract_originations']
    
    if not all(col in subject_df.columns for col in required_cols):
        logger.warning("Missing required tract income columns")
        return pd.DataFrame()
    
    metric_configs = [
        ('Total Loans', 'total_originations', 'count'),
        ('Low to Moderate Income Census Tracts (%) (≤80% of AMFI)', 'lmict_originations', 'percentage'),
        ('Low Income Census Tracts (%) (≤50% of AMFI)', 'low_income_tract_originations', 'percentage'),
        ('Moderate Income Census Tracts (%) (>50% and ≤80% of AMFI)', 'moderate_income_tract_originations', 'percentage'),
        ('Middle Income Census Tracts (%) (>80% and ≤120% of AMFI)', 'middle_income_tract_originations', 'percentage'),
        ('Upper Income Census Tracts (%) (>120% of AMFI)', 'upper_income_tract_originations', 'percentage')
    ]
    
    return create_lender_comparison_table(subject_df, peer_df, years, metric_configs, format_type='percentage')


def create_lender_neighborhood_demographics_comparison_table(
    subject_df: pd.DataFrame,
    peer_df: pd.DataFrame,
    years: List[int],
    census_data: Dict = None
) -> pd.DataFrame:
    """
    Create loans by neighborhood demographics comparison table.
    """
    if subject_df.empty:
        return pd.DataFrame()
    
    # tract_code is not read below. Subject rows folded by the database (pushdown.py)
    # carry the minority band instead of a tract, so it is not required.
    required_cols = ['total_originations', 'mmct_originations',
                     'tract_minority_population_percent']
    
    if not all(col in subject_df.columns for col in required_cols):
        logger.warning("Missing required demographics columns")
        return pd.DataFrame()
    
    # Use fixed percentage ranges (not quartiles) because lender analysis may span multiple CBSAs
    # Fixed thresholds ensure consistent categorization across different geographies
    # Fixed thresholds ensure consistent categorization across different geographies
    # High Minority: ≥80%
    # Middle Minority: 50%-<80%
    # Moderate Minority: 20%-<50%
    # Low Minority: <20%
    
    # Build comparison table manually with fixed ranges
    recent_years = sorted(years)
    
    # Create copies for filtering
    subject_df_copy = subject_df.copy()
    peer_df_copy = peer_df.copy()
    
    rows = []
    
    # Total Loans
    total_row = {'Metric': 'Total Loans'}
    for year in recent_years:
        subject_year = subject_df_copy[subject_df_copy['year'] == year] if 'year' in subject_df_copy.columns else pd.DataFrame()
        peer_year = peer_df_copy[peer_df_copy['year'] == year] if 'year' in peer_df_copy.columns else pd.DataFrame()
        
        subject_total = int(subject_year['total_originations'].sum()) if not subject_year.empty else 0
        peer_total = int(peer_year['total_originations'].sum()) if not peer_year.empty else 0
        difference = subject_total - peer_total
        
        total_row[f'{year}_Subject'] = f"{subject_total:,}"
        total_row[f'{year}_Peer'] = f"{peer_total:,}"
        total_row[f'{year}_Diff'] = '—'  # No diff for Total Loans
        total_row[f'{year}_Diff_Significant'] = False
        total_row[f'{year}_Diff_IsNegative'] = False
    rows.append(total_row)
    
    # Majority Minority (light grey background)
    mmct_row = {'Metric': 'Majority Minority (%)'}
    for year in recent_years:
        subject_year = subject_df_copy[subject_df_copy['year'] == year] if 'year' in subject_df_copy.columns else pd.DataFrame()
        peer_year = peer_df_copy[peer_df_copy['year'] == year] if 'year' in peer_df_copy.columns else pd.DataFrame()
        
        if not subject_year.empty:
            subject_mmct = int(subject_year['mmct_originations'].sum())
            subject_total = int(subject_year['total_originations'].sum())
            subject_pct = (subject_mmct / subject_total * 100) if subject_total > 0 else 0.0
        else:
            subject_pct = 0.0
        
        if not peer_year.empty:
            peer_mmct = int(peer_year['mmct_originations'].sum())
            peer_total = int(peer_year['total_originations'].sum())
            peer_pct = (peer_mmct / peer_total * 100) if peer_total > 0 else 0.0
        else:
            peer_pct = 0.0
        
        difference = subject_pct - peer_pct
        
        # Chi-squared test for significance
        subject_mmct_count = int(subject_year['mmct_originations'].sum()) if not subject_year.empty else 0
        subject_total_count = int(subject_year['total_originations'].sum()) if not subject_year.empty else 0
        peer_mmct_count = int(peer_year['mmct_originations'].sum()) if not peer_year.empty else 0
        peer_total_count = int(peer_year['total_originations'].sum()) if not peer_year.empty else 0
        is_significant = None
        if subject_total_count > 0 and peer_total_count > 0:
            is_significant = chi_squared_test_significant(
                subject_mmct_count, subject_total_count,
                peer_mmct_count, peer_total_count
            )
        
        diff_str = f"{difference:+.1f}pp"
        if is_significant and difference < 0:
            diff_str += '*'
        
        mmct_row[f'{year}_Subject'] = f"{subject_pct:.1f}%"
        mmct_row[f'{year}_Peer'] = f"{peer_pct:.1f}%"
        mmct_row[f'{year}_Diff'] = diff_str
        mmct_row[f'{year}_Diff_Significant'] = is_significant
        mmct_row[f'{year}_Diff_Tested'] = is_significant is not None
        mmct_row[f'{year}_Diff_IsNegative'] = difference < 0
    rows.append(mmct_row)
    
    # Fixed percentage ranges (ordered: High, Middle, Moderate, Low)
    # High Minority: ≥80%
    high_row = {'Metric': 'High Minority (≥80%) (%)'}
    for year in recent_years:
        subject_year = subject_df_copy[subject_df_copy['year'] == year] if 'year' in subject_df_copy.columns else pd.DataFrame()
        peer_year = peer_df_copy[peer_df_copy['year'] == year] if 'year' in peer_df_copy.columns else pd.DataFrame()
        
        # Initialize variables
        subject_high = 0
        subject_total = 0
        peer_high = 0
        peer_total = 0
        
        if not subject_year.empty:
            subject_high = int(subject_year[
                (subject_year['tract_minority_population_percent'].notna()) &
                (subject_year['tract_minority_population_percent'] >= 80.0) & 
                (subject_year['tract_minority_population_percent'] <= 100.0)
            ]['total_originations'].sum())
            subject_total = int(subject_year['total_originations'].sum())
            subject_pct = (subject_high / subject_total * 100) if subject_total > 0 else 0.0
        else:
            subject_pct = 0.0
        
        if not peer_year.empty:
            peer_high = int(peer_year[
                (peer_year['tract_minority_population_percent'].notna()) &
                (peer_year['tract_minority_population_percent'] >= 80.0) & 
                (peer_year['tract_minority_population_percent'] <= 100.0)
            ]['total_originations'].sum())
            peer_total = int(peer_year['total_originations'].sum())
            peer_pct = (peer_high / peer_total * 100) if peer_total > 0 else 0.0
        else:
            peer_pct = 0.0
        
        difference = subject_pct - peer_pct
        
        # Chi-squared test for significance
        is_significant = None
        if subject_total > 0 and peer_total > 0:
            is_significant = chi_squared_test_significant(
                subject_high, subject_total,
                peer_high, peer_total
            )
        
        diff_str = f"{difference:+.1f}pp"
        if is_significant and difference < 0:
            diff_str += '*'
        
        high_row[f'{year}_Subject'] = f"{subject_pct:.1f}%"
        high_row[f'{year}_Peer'] = f"{peer_pct:.1f}%"
        high_row[f'{year}_Diff'] = diff_str
        high_row[f'{year}_Diff_Significant'] = is_significant
        high_row[f'{year}_Diff_Tested'] = is_significant is not None
        high_row[f'{year}_Diff_IsNegative'] = difference < 0
    rows.append(high_row)
    
    # Middle Minority: 50%-<80%
    middle_row = {'Metric': 'Middle Minority (50%-<80%) (%)'}
    for year in recent_years:
        subject_year = subject_df_copy[subject_df_copy['year'] == year] if 'year' in subject_df_copy.columns else pd.DataFrame()
        peer_year = peer_df_copy[peer_df_copy['year'] == year] if 'year' in peer_df_copy.columns else pd.DataFrame()
        
        # Initialize variables
        subject_middle = 0
        subject_total = 0
        peer_middle = 0
        peer_total = 0
        
        if not subject_year.empty:
            subject_middle = int(subject_year[
                (subject_year['tract_minority_population_percent'].notna()) &
                (subject_year['tract_minority_population_percent'] >= 50.0) & 
                (subject_year['tract_minority_population_percent'] < 80.0)
            ]['total_originations'].sum())
            subject_total = int(subject_year['total_originations'].sum())
            subject_pct = (subject_middle / subject_total * 100) if subject_total > 0 else 0.0
        else:
            subject_pct = 0.0
        
        if not peer_year.empty:
            peer_middle = int(peer_year[
                (peer_year['tract_minority_population_percent'].notna()) &
                (peer_year['tract_minority_population_percent'] >= 50.0) & 
                (peer_year['tract_minority_population_percent'] < 80.0)
            ]['total_originations'].sum())
            peer_total = int(peer_year['total_originations'].sum())
            peer_pct = (peer_middle / peer_total * 100) if peer_total > 0 else 0.0
        else:
            peer_pct = 0.0
        
        difference = subject_pct - peer_pct
        
        # Chi-squared test for significance
        is_significant = None
        if subject_total > 0 and peer_total > 0:
            is_significant = chi_squared_test_significant(
                subject_middle, subject_total,
                peer_middle, peer_total
            )
        
        diff_str = f"{difference:+.1f}pp"
        if is_significant and difference < 0:
            diff_str += '*'
        
        middle_row[f'{year}_Subject'] = f"{subject_pct:.1f}%"
        middle_row[f'{year}_Peer'] = f"{peer_pct:.1f}%"
        middle_row[f'{year}_Diff'] = diff_str
        middle_row[f'{year}_Diff_Significant'] = is_significant
        middle_row[f'{year}_Diff_Tested'] = is_significant is not None
        middle_row[f'{year}_Diff_IsNegative'] = difference < 0
    rows.append(middle_row)
    
    # Moderate Minority: 20%-<50%
    moderate_row = {'Metric': 'Moderate Minority (20%-<50%) (%)'}
    for year in recent_years:
        subject_year = subject_df_copy[subject_df_copy['year'] == year] if 'year' in subject_df_copy.columns else pd.DataFrame()
        peer_year = peer_df_copy[peer_df_copy['year'] == year] if 'year' in peer_df_copy.columns else pd.DataFrame()
        
        # Initialize variables
        subject_moderate = 0
        subject_total = 0
        peer_moderate = 0
        peer_total = 0
        
        if not subject_year.empty:
            subject_moderate = int(subject_year[
                (subject_year['tract_minority_population_percent'].notna()) &
                (subject_year['tract_minority_population_percent'] >= 20.0) & 
                (subject_year['tract_minority_population_percent'] < 50.0)
            ]['total_originations'].sum())
            subject_total = int(subject_year['total_originations'].sum())
            subject_pct = (subject_moderate / subject_total * 100) if subject_total > 0 else 0.0
        else:
            subject_pct = 0.0
        
        if not peer_year.empty:
            peer_moderate = int(peer_year[
                (peer_year['tract_minority_population_percent'].notna()) &
                (peer_year['tract_minority_population_percent'] >= 20.0) & 
                (peer_year['tract_minority_population_percent'] < 50.0)
            ]['total_originations'].sum())
            peer_total = int(peer_year['total_originations'].sum())
            peer_pct = (peer_moderate / peer_total * 100) if peer_total > 0 else 0.0
        else:
            peer_pct = 0.0
        
        difference = subject_pct - peer_pct
        
        # Chi-squared test for significance
        is_significant = None
        if subject_total > 0 and peer_total > 0:
            is_significant = chi_squared_test_significant(
                subject_moderate, subject_total,
                peer_moderate, peer_total
            )
        
        diff_str = f"{difference:+.1f}pp"
        if is_significant and difference < 0:
            diff_str += '*'
        
        moderate_row[f'{year}_Subject'] = f"{subject_pct:.1f}%"
        moderate_row[f'{year}_Peer'] = f"{peer_pct:.1f}%"
        moderate_row[f'{year}_Diff'] = diff_str
        moderate_row[f'{year}_Diff_Significant'] = is_significant
        moderate_row[f'{year}_Diff_Tested'] = is_significant is not None
        moderate_row[f'{year}_Diff_IsNegative'] = difference < 0
    rows.append(moderate_row)
    
    # Low Minority: <20%
    low_row = {'Metric': 'Low Minority (<20%) (%)'}
    for year in recent_years:
        subject_year = subject_df_copy[subject_df_copy['year'] == year] if 'year' in subject_df_copy.columns else pd.DataFrame()
        peer_year = peer_df_copy[peer_df_copy['year'] == year] if 'year' in peer_df_copy.columns else pd.DataFrame()
        
        # Initialize variables
        subject_low = 0
        subject_total = 0
        peer_low = 0
        peer_total = 0
        
        if not subject_year.empty:
            subject_low = int(subject_year[
                (subject_year['tract_minority_population_percent'].notna()) &
                (subject_year['tract_minority_population_percent'] >= 0.0) & 
                (subject_year['tract_minority_population_percent'] < 20.0)
            ]['total_originations'].sum())
            subject_total = int(subject_year['total_originations'].sum())
            subject_pct = (subject_low / subject_total * 100) if subject_total > 0 else 0.0
        else:
            subject_pct = 0.0
        
        if not peer_year.empty:
            peer_low = int(peer_year[
                (peer_year['tract_minority_population_percent'].notna()) &
                (peer_year['tract_minority_population_percent'] >= 0.0) & 
                (peer_year['tract_minority_population_percent'] < 20.0)
            ]['total_originations'].sum())
            peer_total = int(peer_year['total_originations'].sum())
            peer_pct = (peer_low / peer_total * 100) if peer_total > 0 else 0.0
        else:
            peer_pct = 0.0
        
        difference = subject_pct - peer_pct
        
        # Chi-squared test for significance
        is_significant = None
        if subject_total > 0 and peer_total > 0:
            is_significant = chi_squared_test_significant(
                subject_low, subject_total,
                peer_low, peer_total
            )
        
        diff_str = f"{difference:+.1f}pp"
        if is_significant and difference < 0:
            diff_str += '*'
        
        low_row[f'{year}_Subject'] = f"{subject_pct:.1f}%"
        low_row[f'{year}_Peer'] = f"{peer_pct:.1f}%"
        low_row[f'{year}_Diff'] = diff_str
        low_row[f'{year}_Diff_Significant'] = is_significant
        low_row[f'{year}_Diff_Tested'] = is_significant is not None
        low_row[f'{year}_Diff_IsNegative'] = difference < 0
    rows.append(low_row)

    _blank_years_without_lender(rows, subject_df_copy, recent_years)
    _blank_years_without_peers(rows, peer_df_copy, recent_years)
    
    result_df = pd.DataFrame(rows)
    return result_df


def _blank_years_without_lender(rows: List[Dict], subject_df: pd.DataFrame, years: List[int]) -> None:
    """Years in which the lender made no loans have no lender share to show. Show N/A (a dash on
    the page) in the lender and difference cells, the same as the other Section 2 tables, instead
    of a 0.0% lender value and a gap. The peer cells keep their values."""
    for year in years:
        if subject_df.empty or 'year' not in subject_df.columns or 'total_originations' not in subject_df.columns:
            total = 0
        else:
            total = subject_df.loc[subject_df['year'] == year, 'total_originations'].sum()
        if total and not pd.isna(total):
            continue
        for row in rows:
            row[f'{year}_Subject'] = 'N/A'
            if row.get('Metric') == 'Total Loans':
                continue
            row[f'{year}_Diff'] = 'N/A'
            row[f'{year}_Diff_Significant'] = None
            row[f'{year}_Diff_Tested'] = False
            row[f'{year}_Diff_IsNegative'] = False


def _blank_years_without_peers(rows: List[Dict], peer_df: pd.DataFrame, years: List[int]) -> None:
    """Years with no peer loans have nothing to compare against. Show N/A in the
    peer and difference cells of the share rows instead of a 0% peer value."""
    for year in years:
        if peer_df.empty or 'year' not in peer_df.columns or 'total_originations' not in peer_df.columns:
            peer_total = 0
        else:
            peer_total = peer_df.loc[peer_df['year'] == year, 'total_originations'].sum()
        if peer_total and not pd.isna(peer_total):
            continue
        for row in rows:
            if row.get('Metric') == 'Total Loans':
                continue
            row[f'{year}_Peer'] = 'N/A'
            row[f'{year}_Diff'] = 'N/A'
            row[f'{year}_Diff_Significant'] = None
            row[f'{year}_Diff_Tested'] = False
            row[f'{year}_Diff_IsNegative'] = False


def create_lender_loan_costs_comparison_table(
    subject_df: pd.DataFrame,
    peer_df: pd.DataFrame,
    years: List[int]
) -> pd.DataFrame:
    """
    Create a loan costs comparison table with Subject/Peer/Diff columns for each year.
    
    Metrics (in order):
    - Property Value (average, currency)
    - Loan Amount (average, currency)
    - Downpayment/Equity (average: property_value - loan_amount, currency)
    - Interest Rate (average, percentage)
    - Closing Costs (average: total_loan_costs, currency)
    - Origination Fees (average: origination_charges, currency)
    
    Args:
        subject_df: DataFrame with subject lender data
        peer_df: DataFrame with peer lender data (aggregated)
        years: List of years (should be last 3 years)
        
    Returns:
        DataFrame with Metric column and Subject/Peer/Diff columns for each year.
    """
    if subject_df.empty:
        return pd.DataFrame()
    
    # The years the caller chose (build_lender_report passes the page's 3 or the Excel download's 5)
    recent_years = sorted(years)
    
    # Required columns
    required_cols = ['year', 'avg_property_value', 'avg_loan_amount', 'avg_interest_rate', 
                     'avg_total_loan_costs', 'avg_origination_charges', 'total_originations']
    missing_subject = [col for col in required_cols if col not in subject_df.columns]
    if missing_subject:
        logger.warning(f"[DEBUG] Missing columns for loan costs table (subject): {missing_subject}")
        return pd.DataFrame()
    
    rows = []
    
    # Define metrics in order: (metric_name, subject_calc_func, peer_calc_func, format_type)
    # For weighted averages, we need to calculate them per year
    for year in recent_years:
        subject_year_df = subject_df[subject_df['year'] == year].copy()
        peer_year_df = peer_df[peer_df['year'] == year].copy() if not peer_df.empty else pd.DataFrame()
        
        if subject_year_df.empty:
            continue
        
        # Calculate subject weighted averages
        subject_total_loans = subject_year_df['total_originations'].sum()
        if subject_total_loans == 0:
            continue
        
        (subject_property_value, subject_loan_amount, subject_downpayment_equity,
         subject_interest_rate, subject_closing_costs, subject_origination_fees) = _cost_averages(subject_year_df)
        
        # Calculate peer weighted averages
        if not peer_year_df.empty and 'total_originations' in peer_year_df.columns:
            peer_total_loans = peer_year_df['total_originations'].sum()
            if peer_total_loans > 0:
                (peer_property_value, peer_loan_amount, peer_downpayment_equity,
                 peer_interest_rate, peer_closing_costs, peer_origination_fees) = _cost_averages(peer_year_df)
            else:
                peer_property_value = peer_loan_amount = peer_downpayment_equity = 0.0
                peer_interest_rate = peer_closing_costs = peer_origination_fees = 0.0
        else:
            peer_property_value = peer_loan_amount = peer_downpayment_equity = 0.0
            peer_interest_rate = peer_closing_costs = peer_origination_fees = 0.0
        
        # Define metrics in order
        metrics = [
            ('Property Value', subject_property_value, peer_property_value, 'currency'),
            ('Loan Amount', subject_loan_amount, peer_loan_amount, 'currency'),
            ('Downpayment/Equity', subject_downpayment_equity, peer_downpayment_equity, 'currency'),
            ('Interest Rate', subject_interest_rate, peer_interest_rate, 'percentage'),
            ('Closing Costs', subject_closing_costs, peer_closing_costs, 'currency'),
            ('Origination Fees', subject_origination_fees, peer_origination_fees, 'currency')
        ]
        
        # Create rows for each metric
        for metric_name, subject_val, peer_val, format_type in metrics:
            # Find or create row for this metric
            row = next((r for r in rows if r['Metric'] == metric_name), None)
            if row is None:
                row = {'Metric': metric_name}
                rows.append(row)
            
            # Format and store values
            if format_type == 'currency':
                subject_str = f"${subject_val:,.0f}" if not pd.isna(subject_val) else 'N/A'
                peer_str = f"${peer_val:,.0f}" if not pd.isna(peer_val) else 'N/A'
                difference = float(subject_val) - float(peer_val) if not pd.isna(subject_val) and not pd.isna(peer_val) else None
                if difference is not None:
                    diff_str = _signed_dollars(difference)
                else:
                    diff_str = 'N/A'
            else:  # percentage
                subject_str = f"{subject_val:.2f}%" if not pd.isna(subject_val) else 'N/A'
                peer_str = f"{peer_val:.2f}%" if not pd.isna(peer_val) else 'N/A'
                difference = float(subject_val) - float(peer_val) if not pd.isna(subject_val) and not pd.isna(peer_val) else None
                if difference is not None:
                    diff_str = f"{difference:+.2f}pp"
                else:
                    diff_str = 'N/A'
            
            row[f'{year}_Subject'] = subject_str
            row[f'{year}_Peer'] = peer_str
            row[f'{year}_Diff'] = diff_str
            row[f'{year}_Diff_Significant'] = False  # Loan costs don't use chi-squared
            row[f'{year}_Diff_IsNegative'] = difference < 0 if difference is not None else False
    
    if not rows:
        return pd.DataFrame()
    
    result_df = pd.DataFrame(rows)
    # Ensure metrics are in the correct order
    metric_order = ['Property Value', 'Loan Amount', 'Downpayment/Equity', 'Interest Rate', 'Closing Costs', 'Origination Fees']
    result_df['Metric_Order'] = result_df['Metric'].map({m: i for i, m in enumerate(metric_order)})
    result_df = result_df.sort_values('Metric_Order').drop('Metric_Order', axis=1)
    
    return result_df


def build_lender_report(
    subject_hmda_data: List[Dict[str, Any]],
    peer_hmda_data: List[Dict[str, Any]],
    lender_info: Dict[str, Any],
    years: List[int],
    census_data: Dict = None,
    historical_census_data: Dict = None,
    hud_data: Dict = None,
    progress_tracker=None,
    action_taken: List[str] = None,
    all_metros_data: List[Dict[str, Any]] = None,  # Optional: All metros data for top metros table (not limited to selected geography)
    geography_scope: str = None,  # Optional: Geography scope ('custom', 'loan_cbsas', 'branch_cbsas', 'all_cbsas')
    selected_counties: List[Dict[str, str]] = None,  # Optional: [{'geoid5', 'name'}] for the custom county view
    loan_purposes: List[str] = None,  # Chosen purposes; limits the purpose views that are built
    window: int = 3,  # Most recent years in the comparison tables (the Excel download passes 5)
    geography_tables: bool = True  # False skips the top metros and county tables (the Excel years build)
) -> Dict[str, Any]:
    """
    Build lender analysis report data structure.
    
    Args:
        subject_hmda_data: List of dictionaries from BigQuery for subject lender
        peer_hmda_data: List of dictionaries from BigQuery for peer lenders (aggregated)
        lender_info: Dictionary with lender information (name, lei, rssd, etc.)
        years: List of years
        census_data: Optional census demographics data
        historical_census_data: Optional historical census data
        hud_data: Optional HUD data
        progress_tracker: Optional progress tracker
        action_taken: Optional list of action_taken codes
        
    Returns:
        Dictionary with report data organized by sections
    """
    if not subject_hmda_data:
        raise ValueError("No subject lender data provided")
    
    # Initialize report_data dictionary
    report_data = {}
    
    # Track whether this is applications or originations
    is_applications = action_taken and set(action_taken) != {'1'}
    report_data['data_type'] = 'applications' if is_applications else 'originations'
    report_data['lender_info'] = lender_info
    
    # Convert to DataFrames
    subject_df = pd.DataFrame(subject_hmda_data)
    peer_df = pd.DataFrame(peer_hmda_data) if peer_hmda_data else pd.DataFrame()
    
    # Log what data we received
    logger.info(f"[build_lender_report] Received subject_hmda_data: {len(subject_hmda_data)} rows")
    logger.info(f"[build_lender_report] Received all_metros_data: {len(all_metros_data) if all_metros_data else 0} rows")
    if all_metros_data and len(all_metros_data) > 0:
        # Quick check of total loans in all_metros_data
        metros_df_check = pd.DataFrame(all_metros_data)
        if 'total_originations' in metros_df_check.columns:
            metros_total = int(pd.to_numeric(metros_df_check['total_originations'], errors='coerce').fillna(0).sum())
            logger.info(f"[build_lender_report] all_metros_data contains {metros_total:,} total loans (should be ~61,756 for national)")
    
    # Clean and prepare data - use LendSight's cleaning function
    from justdata.apps.lendsight.report_builder import clean_mortgage_data
    subject_df = clean_mortgage_data(subject_df)
    if not peer_df.empty:
        peer_df = clean_mortgage_data(peer_df)
    
    # Ensure numeric columns are properly typed (in case they come as strings from BigQuery)
    if 'total_originations' in subject_df.columns:
        subject_df['total_originations'] = pd.to_numeric(subject_df['total_originations'], errors='coerce').fillna(0)
    if 'total_originations' in peer_df.columns:
        peer_df['total_originations'] = pd.to_numeric(peer_df['total_originations'], errors='coerce').fillna(0)
    
    # Ensure year is numeric for proper filtering
    if 'year' in subject_df.columns:
        subject_df['year'] = pd.to_numeric(subject_df['year'], errors='coerce')
    if 'year' in peer_df.columns:
        peer_df['year'] = pd.to_numeric(peer_df['year'], errors='coerce')
    
    # The table years: the last `window` years (3 on the page, 5 in the Excel download)
    recent_years = sorted(years)[-window:] if len(years) > window else sorted(years)
    report_data['years'] = recent_years
    
    if progress_tracker:
        progress_tracker.update_progress('building_report', 50, 'Building Section 1 charts...')
    
    # Section 1: Table 1 - Loans by Loan Purpose Over Time (subject lender only)
    # Use all_metros_data if available (national totals), otherwise use subject_df (selected geography)
    # Aggregate loan counts by year and loan purpose
    table1_df = subject_df  # Default to subject_df
    logger.info(f"[Section 1 Table 1] all_metros_data provided: {all_metros_data is not None}, length: {len(all_metros_data) if all_metros_data else 0}")
    # Which Section 1 tables cover the lender nationwide and which cover the selected
    # geography. Table 1 (loan purpose) is nationwide only when nationwide rows exist.
    # Table 2 (loan amounts) always reads the selected geography. The Excel export labels
    # each sheet from this.
    has_national = bool(all_metros_data and len(all_metros_data) > 0)
    report_data['section1_scope'] = {
        'loan_purpose': 'nationwide' if has_national else 'selected_geography',
        'loan_amounts': 'selected_geography',
        'all_metros': 'nationwide' if has_national else None,
    }
    if all_metros_data and len(all_metros_data) > 0:
        # Use all metros data for national totals
        table1_df = pd.DataFrame(all_metros_data)
        # Clean the data
        from justdata.apps.lendsight.report_builder import clean_mortgage_data
        table1_df = clean_mortgage_data(table1_df)
        # Ensure numeric columns
        if 'total_originations' in table1_df.columns:
            table1_df['total_originations'] = pd.to_numeric(table1_df['total_originations'], errors='coerce').fillna(0)
        if 'year' in table1_df.columns:
            table1_df['year'] = pd.to_numeric(table1_df['year'], errors='coerce')
        
        # Log total loans across all years to verify we have national totals
        total_all_years = int(table1_df['total_originations'].sum()) if not table1_df.empty else 0
        logger.info(f"[Section 1 Table 1] Using all_metros_data for national totals ({len(table1_df)} rows, {total_all_years:,} total loans across all years)")
    else:
        # Log what we're using instead
        total_subject = int(subject_df['total_originations'].sum()) if not subject_df.empty and 'total_originations' in subject_df.columns else 0
        logger.warning(f"[Section 1 Table 1] WARNING: Using subject_df (limited to selected geography, {len(table1_df)} rows, {total_subject:,} total loans) - national totals NOT available!")
    
    if 'loan_purpose' in table1_df.columns and 'total_originations' in table1_df.columns and not table1_df.empty:
        # Log total loans by year for debugging
        total_all_years_check = int(table1_df['total_originations'].sum()) if not table1_df.empty else 0
        logger.info(f"[Section 1 Table 1] Total loans across ALL years: {total_all_years_check:,} (should be ~61,756 for national totals)")
        
        for year in sorted(years):
            year_df = table1_df[table1_df['year'] == year]
            if not year_df.empty and 'total_originations' in year_df.columns:
                total_year_loans = int(year_df['total_originations'].sum())
                logger.info(f"[Section 1 Table 1] Year {year}: Total loans = {total_year_loans:,} (from {len(year_df)} aggregated rows)")
        
        loan_purpose_data = []
        for year in sorted(years):
            year_df = table1_df[table1_df['year'] == year]
            
            if not year_df.empty:
                # Map loan purpose codes to readable names
                purpose_map = {
                    '1': 'Home Purchase',
                    '31': 'Refinance',
                    '32': 'Refinance',
                    'purchase': 'Home Purchase',
                    'refinance': 'Refinance',
                    '2': 'Home Equity',
                    '4': 'Home Equity',
                    'equity': 'Home Equity',
                    '3': 'Home Improvement',
                    '33': 'Home Improvement',
                    '34': 'Home Improvement',
                    '5': 'Other',
                    '35': 'Other'
                }
                
                # Group by loan purpose and sum loan counts for subject
                # Note: total_originations is already aggregated at the tract/loan_purpose level from SQL
                # So we sum these aggregations to get the total for each loan purpose
                subject_purpose_counts = {}
                for purpose_code in year_df['loan_purpose'].unique():
                    purpose_df = year_df[year_df['loan_purpose'] == purpose_code]
                    purpose_name = purpose_map.get(str(purpose_code), 'Other')
                    # Sum the total_originations (which are already counts per tract/loan_purpose combination)
                    total_count = int(purpose_df['total_originations'].sum())
                    if purpose_name in subject_purpose_counts:
                        subject_purpose_counts[purpose_name] += total_count
                    else:
                        subject_purpose_counts[purpose_name] = total_count
                
                # Debug logging to help diagnose issues
                logger.debug(f"[Section 1 Table 1] Year {year}: Total rows={len(year_df)}, "
                           f"Purchase={subject_purpose_counts.get('Home Purchase', 0)}, "
                           f"Refinance={subject_purpose_counts.get('Refinance', 0)}, "
                           f"Equity={subject_purpose_counts.get('Home Equity', 0)}")
                
                # Create row for this year (ensure native Python types for JSON serialization)
                year_row = {'year': int(year)}
                year_row['Home Purchase'] = int(subject_purpose_counts.get('Home Purchase', 0))
                year_row['Refinance'] = int(subject_purpose_counts.get('Refinance', 0))
                year_row['Home Equity'] = int(subject_purpose_counts.get('Home Equity', 0))
                loan_purpose_data.append(year_row)
        
        report_data['loan_purpose_over_time'] = loan_purpose_data
    else:
        report_data['loan_purpose_over_time'] = []
    
    # Section 1: Table 2 - Loan Amounts by Loan Purpose Over Time (subject lender only)
    # Aggregate loan amounts by year and loan purpose
    if 'loan_purpose' in subject_df.columns and 'total_loan_amount' in subject_df.columns and not subject_df.empty:
        loan_amount_purpose_data = []
        for year in sorted(years):
            year_df = subject_df[subject_df['year'] == year]
            
            if not year_df.empty:
                # Map loan purpose codes to readable names (same as above)
                purpose_map = {
                    '1': 'Home Purchase',
                    '31': 'Refinance',
                    '32': 'Refinance',
                    'purchase': 'Home Purchase',
                    'refinance': 'Refinance',
                    '2': 'Home Equity',
                    '4': 'Home Equity',
                    'equity': 'Home Equity',
                    '3': 'Home Improvement',
                    '33': 'Home Improvement',
                    '34': 'Home Improvement',
                    '5': 'Other',
                    '35': 'Other'
                }
                
                # Group by loan purpose and sum loan amounts for subject
                subject_purpose_amounts = {}
                for purpose_code in year_df['loan_purpose'].unique():
                    purpose_df = year_df[year_df['loan_purpose'] == purpose_code]
                    purpose_name = purpose_map.get(str(purpose_code), 'Other')
                    total_amount = float(purpose_df['total_loan_amount'].sum())
                    if purpose_name in subject_purpose_amounts:
                        subject_purpose_amounts[purpose_name] += total_amount
                    else:
                        subject_purpose_amounts[purpose_name] = total_amount
                
                # Create row for this year (ensure native Python types for JSON serialization)
                year_row = {'year': int(year)}
                year_row['Home Purchase'] = float(subject_purpose_amounts.get('Home Purchase', 0))
                year_row['Refinance'] = float(subject_purpose_amounts.get('Refinance', 0))
                year_row['Home Equity'] = float(subject_purpose_amounts.get('Home Equity', 0))
                loan_amount_purpose_data.append(year_row)
        
        report_data['loan_amount_purpose_over_time'] = loan_amount_purpose_data
    else:
        report_data['loan_amount_purpose_over_time'] = []
    
    # Section 1: Table 3 - Top Metros (CBSAs) by Loan Purpose
    # Skip this table if custom geography is selected (user selected specific counties, not metros)
    if not geography_tables:
        report_data['top_metros'] = []
    elif geography_scope == 'custom':
        # Single-metro report: break the selected area down by county instead.
        report_data['top_metros'] = []
        try:
            from justdata.apps.dataexplorer.top_metros import build_county_view
            national_total = None
            if all_metros_data:
                national_total = float(pd.DataFrame(all_metros_data)['total_originations'].astype(float).sum())
            report_data['top_counties'] = build_county_view(subject_df, selected_counties or [], national_total)
        except Exception as e:
            logger.error(f"Error building county view: {e}", exc_info=True)
            report_data['top_counties'] = None
    else:
        # Aggregate loans by CBSA and loan purpose
        if progress_tracker:
            progress_tracker.update_progress('building_report', 60, 'Building Section 1 Table 3 (Top Metros)...')
        
        # Look up CBSA information from county codes using BigQuery
        # We need to query shared.cbsa_to_county to get CBSA codes and names
        try:
            from justdata.shared.utils.bigquery_client import get_bigquery_client, execute_query
            import os

            PROJECT_ID = os.getenv('JUSTDATA_PROJECT_ID', 'justdata-ncrc')
            client = get_bigquery_client(PROJECT_ID, app_name='dataexplorer')
            
            # Convert all_metros_data to DataFrame if provided (shows ALL metros, not just selected geography)
            # Otherwise fall back to subject_df (limited to selected geography)
            if all_metros_data and len(all_metros_data) > 0:
                metros_df = pd.DataFrame(all_metros_data)
                # Clean the data using LendSight's cleaning function
                from justdata.apps.lendsight.report_builder import clean_mortgage_data
                metros_df = clean_mortgage_data(metros_df)
            else:
                # Fall back to subject_df if all_metros_data not provided
                logger.warning("all_metros_data not provided, using subject_df for top metros (may be limited to selected geography)")
                metros_df = subject_df.copy()
            
            # Get unique county codes from metros data
            if not metros_df.empty and ('geoid5' in metros_df.columns or 'county_code' in metros_df.columns):
                county_col = 'geoid5' if 'geoid5' in metros_df.columns else 'county_code'
                unique_counties = metros_df[county_col].unique().tolist()
                
                if unique_counties:
                    # Query CBSA information for these counties
                    counties_str = "', '".join([str(c) for c in unique_counties if pd.notna(c)])
                    cbsa_query = f"""
                    SELECT DISTINCT
                        CAST(c.cbsa_code AS STRING) as cbsa_code,
                        c.CBSA as cbsa_name,
                        CAST(c.geoid5 AS STRING) as geoid5
                    FROM `{PROJECT_ID}.shared.cbsa_to_county` c
                    WHERE CAST(c.geoid5 AS STRING) IN ('{counties_str}')
                      AND c.cbsa_code IS NOT NULL
                      AND c.CBSA IS NOT NULL
                      AND c.cbsa_code != '99999'
                      AND c.CBSA NOT LIKE 'Rural%'
                    """
                    
                    cbsa_results = execute_query(client, cbsa_query)
                    cbsa_lookup = {}
                    if cbsa_results:
                        for row in cbsa_results:
                            geoid5 = str(row.get('geoid5', ''))
                            cbsa_code = str(row.get('cbsa_code', ''))
                            cbsa_name = place_label(row.get('cbsa_name', ''))
                            if geoid5 and cbsa_code:
                                if geoid5 not in cbsa_lookup:
                                    cbsa_lookup[geoid5] = []
                                cbsa_lookup[geoid5].append({'code': cbsa_code, 'name': cbsa_name})
                    
                    # Add CBSA information to metros_df
                    def get_cbsa_info(county_code):
                        county_str = str(county_code) if pd.notna(county_code) else ''
                        if county_str in cbsa_lookup and cbsa_lookup[county_str]:
                            # Use first CBSA if multiple (shouldn't happen, but handle it)
                            return cbsa_lookup[county_str][0]
                        return {'code': None, 'name': None}
                    
                    metros_df['cbsa_code'] = metros_df[county_col].apply(lambda x: get_cbsa_info(x)['code'])
                    metros_df['cbsa_name'] = metros_df[county_col].apply(lambda x: get_cbsa_info(x)['name'])
                    
                    # Metros holding at least 1% of the lender's loans (the same rule
                    # as the "Loan CBSAs" geography), up to 10, then one "All other
                    # metros" row and one "Non-metro areas" row so no loans drop out.
                    # The Excel "All Metros" sheet still lists every metro.
                    from justdata.apps.dataexplorer.top_metros import build_top_metros
                    report_data['top_metros'] = build_top_metros(metros_df)
                else:
                    report_data['top_metros'] = []
            else:
                logger.warning("No county code column found in data. Top metros table will be empty.")
                report_data['top_metros'] = []
        except Exception as e:
            logger.error(f"Error building top metros table: {e}", exc_info=True)
            report_data['top_metros'] = []
    
    if progress_tracker:
        progress_tracker.update_progress('building_report', 70, 'Building comparison tables...')
    
    # Section 1: Lender Overview (basic info)
    report_data['lender_overview'] = {
        'lender_name': strip_trailing_punctuation(lender_info.get('name', 'Unknown')),
        'lender_type': lender_info.get('type', 'Unknown'),
        'city': lender_info.get('city', ''),
        'state': lender_info.get('state', ''),
        'total_years': len(recent_years),
        'years': recent_years
    }
    
    # Section 2: Comparison Tables (by loan purpose)
    # Only the views the page will show (see purpose_views), so page, Excel and stored report agree
    from justdata.apps.dataexplorer.shared.filters import purpose_views
    loan_purposes = purpose_views(loan_purposes)
    section2_tables = {}
    
    # Import filter function from area_report_builder
    from justdata.apps.dataexplorer.report_builder import filter_df_by_loan_purpose
    
    for purpose in loan_purposes:
        logger.info(f"[DEBUG] Building Section 2 tables for loan purpose: {purpose}")
        subject_purpose_df = filter_df_by_loan_purpose(subject_df, purpose)
        peer_purpose_df = filter_df_by_loan_purpose(peer_df, purpose) if not peer_df.empty else pd.DataFrame()
        
        if subject_purpose_df.empty:
            logger.warning(f"[DEBUG] No subject lender data for loan purpose: {purpose}")
            section2_tables[purpose] = {
                'loans_by_race_ethnicity': pd.DataFrame(),
                'loans_by_borrower_income': pd.DataFrame(),
                'loans_by_neighborhood_income': pd.DataFrame(),
                'loans_by_neighborhood_demographics': pd.DataFrame()
            }
            continue
        
        # Table 1: Loans by Race and Ethnicity
        loans_by_race_ethnicity = create_lender_race_ethnicity_comparison_table(
            subject_purpose_df,
            peer_purpose_df,
            recent_years,
            census_data=historical_census_data
        )
        
        # Loans with no race and ethnicity data are left out of the race shares: how many, for the
        # lender and for its peers, from the same rows the table uses.
        race_subject_rows = race_year_rows(subject_purpose_df, recent_years)
        race_peer_rows = race_year_rows(peer_purpose_df, recent_years) if not peer_purpose_df.empty else []
        race_note = race_disclosure(race_subject_rows, "the lender's loans", 'in this report')
        _peer_clause = excluded_clause(*race_totals(race_peer_rows), 'peer loans', 'in this report')
        if _peer_clause:
            race_note['text'] += ' ' + _peer_clause
        race_note['peer_rows'] = race_peer_rows

        # Table 2: Loans by Borrower Income
        loans_by_borrower_income = create_lender_borrower_income_comparison_table(
            subject_purpose_df,
            peer_purpose_df,
            recent_years,
            hud_data=hud_data
        )
        
        # Table 3: Loans by Neighborhood Income
        loans_by_neighborhood_income = create_lender_neighborhood_income_comparison_table(
            subject_purpose_df,
            peer_purpose_df,
            recent_years,
            hud_data=hud_data,
            census_data=census_data
        )
        
        # Table 4: Loans by Neighborhood Demographics
        loans_by_neighborhood_demographics = create_lender_neighborhood_demographics_comparison_table(
            subject_purpose_df,
            peer_purpose_df,
            recent_years,
            census_data=census_data
        )
        
        # Table 5: Loan Costs
        loans_by_loan_costs = create_lender_loan_costs_comparison_table(
            subject_purpose_df,
            peer_purpose_df,
            recent_years
        )
        
        section2_tables[purpose] = {
            'loans_by_race_ethnicity': loans_by_race_ethnicity,
            'race_disclosure': race_note,
            'loans_by_borrower_income': loans_by_borrower_income,
            'loans_by_neighborhood_income': loans_by_neighborhood_income,
            'loans_by_neighborhood_demographics': loans_by_neighborhood_demographics,
            'loans_by_loan_costs': loans_by_loan_costs
        }
    
    report_data['section2'] = {
        'years': recent_years,
        'by_purpose': section2_tables
    }
    
    # Convert all DataFrames and numpy types to JSON-serializable format
    def convert_dataframes_to_dicts(obj):
        """Recursively convert DataFrames and pandas/numpy types to JSON-serializable format."""
        if isinstance(obj, pd.DataFrame):
            return obj.to_dict('records') if not obj.empty else []
        elif isinstance(obj, pd.Series):
            return obj.to_dict()
        elif isinstance(obj, dict):
            return {k: convert_dataframes_to_dicts(v) for k, v in obj.items()}
        elif isinstance(obj, (list, tuple)):
            return [convert_dataframes_to_dicts(item) for item in obj]
        elif isinstance(obj, (np.integer, np.int64, np.int32, np.int16, np.int8)):
            return int(obj)
        elif isinstance(obj, (np.floating, np.float64, np.float32, np.float16)):
            return float(obj)
        elif isinstance(obj, np.bool_):
            return bool(obj)
        elif isinstance(obj, np.ndarray):
            return obj.tolist()
        elif pd.isna(obj):
            return None
        else:
            return obj

    report_data = convert_dataframes_to_dicts(report_data)
    
    logger.info(f"[DEBUG] Created lender report with {len(recent_years)} years of comparison data")
    
    return report_data

