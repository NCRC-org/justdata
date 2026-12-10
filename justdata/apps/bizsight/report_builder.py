 #!/usr/bin/env python3
"""
BizSight Report Builder
Creates formatted tables for BizSight reports.
"""

import pandas as pd

from justdata.apps.bizsight.config import BizSightConfig
from justdata.shared.reporting.lender_identity import display_names, place
from justdata.shared.utils.lender_names import proper_case
from typing import List, Dict, Optional
import numpy as np

from justdata.shared.utils.name_utils import strip_trailing_punctuation
from justdata.apps.bizsight.share_change import share_pp_changes
import re

# A bank's charter suffix at the end of a CRA name: ", N.A.", " NA", ", N A",
# ", National Association", or "NA" run onto "CO." ("TRUST CO.NA").
_CHARTER_SUFFIX = re.compile(r'(?:,?\s+(?:N\.?\s?A\.?|NATIONAL ASSOCIATION)|(?<=\.)NA)\s*$', re.IGNORECASE)


def safe_int(value, default=0):
    """Safely convert value to int, handling pd.NA and None."""
    if pd.isna(value) or value is None:
        return default
    try:
        return int(float(value))
    except (ValueError, TypeError):
        return default


def safe_float(value, default=0.0):
    """Safely convert value to float, handling pd.NA and None."""
    if pd.isna(value) or value is None:
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def classified_totals(df: pd.DataFrame):
    """Loans and amount with a tract income classification (low, moderate, or
    middle-or-upper). Every tract income share divides by these, matching the
    state and national benchmarks; loans with no classification are left out."""
    def total(col, cast):
        return cast(df[col].fillna(0).sum()) if col in df.columns else cast(0)
    loans = sum(total(c, safe_int) for c in ('low_income_loans', 'moderate_income_loans', 'midu_income_loans'))
    amount = sum(total(c, safe_float) for c in ('low_income_amount', 'moderate_income_amount', 'midu_income_amount'))
    return loans, amount


def create_county_summary_table(df: pd.DataFrame, years: List[int]) -> pd.DataFrame:
    """
    Create county-level summary table for Section 2 (every year of the run).
    
    Shows aggregate data for the whole county across all years.
    
    Args:
        df: DataFrame from aggregate table query (tract-level data)
        years: List of years to aggregate
    
    Returns:
        DataFrame with one row per variable showing county totals by year
    """
    if df.empty:
        return pd.DataFrame()
    
    # Filter to specified years - handle both string and int year values
    if 'year' in df.columns:
        # Convert year column to string for consistent comparison
        df_year_str = df['year'].astype(str)
        year_df = df[df_year_str.isin([str(y) for y in years])].copy()
    else:
        year_df = pd.DataFrame()
    
    if year_df.empty:
        print(f"DEBUG: create_county_summary_table: No data for years {years}")
        return pd.DataFrame()
    
    # Create table rows - one row per variable, with columns for each year
    table_rows = []
    year_data_dict = {}  # Use local dict instead of function attribute
    
    for year in sorted(years):
        # Handle both string and int year values
        year_str = str(year)
        if df['year'].dtype in ['int64', 'int32', 'int']:
            year_data = year_df[year_df['year'] == year].copy()
        else:
            year_df_year_str = year_df['year'].astype(str)
            year_data = year_df[year_df_year_str == year_str].copy()
        
        if year_data.empty:
            print(f"DEBUG: create_county_summary_table: No data for year {year}")
            continue
        
        # Sum numeric fields for this year
        num_under_100k = safe_int(year_data.get('num_under_100k', pd.Series([0])).sum())
        num_100k_250k = safe_int(year_data.get('num_100k_250k', pd.Series([0])).sum())
        num_250k_1m = safe_int(year_data.get('num_250k_1m', pd.Series([0])).sum())
        
        amt_under_100k = safe_float(year_data.get('amt_under_100k', pd.Series([0.0])).sum())
        amt_100k_250k = safe_float(year_data.get('amt_100k_250k', pd.Series([0.0])).sum())
        amt_250k_1m = safe_float(year_data.get('amt_250k_1m', pd.Series([0.0])).sum())
        
        numsb_col = 'numsbrev_under_1m' if 'numsbrev_under_1m' in year_data.columns else 'numsb_under_1m'
        amtsb_col = 'amtsbrev_under_1m' if 'amtsbrev_under_1m' in year_data.columns else 'amtsb_under_1m'
        numsbrev_under_1m = safe_int(year_data.get(numsb_col, pd.Series([0])).sum())
        amtsbrev_under_1m = safe_float(year_data.get(amtsb_col, pd.Series([0.0])).sum())
        
        # Calculate totals
        num_total = num_under_100k + num_100k_250k + num_250k_1m
        amt_total = amt_under_100k + amt_100k_250k + amt_250k_1m
        
        # Calculate LMI Tract percentage from pre-computed columns (low + moderate)
        if 'low_income_loans' in year_data.columns:
            lmi_tract_loans = safe_int(year_data['low_income_loans'].fillna(0).sum()) + safe_int(year_data['moderate_income_loans'].fillna(0).sum() if 'moderate_income_loans' in year_data.columns else 0)
        else:
            lmi_tract_loans = 0
        if 'lmi_tract_amount' in year_data.columns:
            lmi_tract_amount = safe_float(year_data['lmi_tract_amount'].fillna(0).sum())
        elif 'low_income_amount' in year_data.columns:
            lmi_tract_amount = safe_float(year_data['low_income_amount'].fillna(0).sum()) + safe_float(year_data['moderate_income_amount'].fillna(0).sum() if 'moderate_income_amount' in year_data.columns else 0)
        else:
            lmi_tract_amount = 0.0
        
        classified_num, classified_amt = classified_totals(year_data)
        lmi_tract_pct = (lmi_tract_loans / classified_num * 100) if classified_num > 0 else None
        amt_lmi_tract_pct = (lmi_tract_amount / classified_amt * 100) if classified_amt > 0 else None
        
        # Calculate percentages
        num_under_100k_pct = (num_under_100k / num_total * 100) if num_total > 0 else None
        num_100k_250k_pct = (num_100k_250k / num_total * 100) if num_total > 0 else None
        num_250k_1m_pct = (num_250k_1m / num_total * 100) if num_total > 0 else None
        numsb_under_1m_pct = (numsbrev_under_1m / num_total * 100) if num_total > 0 else None
        
        amt_under_100k_pct = (amt_under_100k / amt_total * 100) if amt_total > 0 else None
        amt_100k_250k_pct = (amt_100k_250k / amt_total * 100) if amt_total > 0 else None
        amt_250k_1m_pct = (amt_250k_1m / amt_total * 100) if amt_total > 0 else None
        amtsb_under_1m_pct = (amtsbrev_under_1m / amt_total * 100) if amt_total > 0 else None
        
        # Store year data in local dict
        year_data_dict[year] = {
            'num_total': num_total,
            'num_under_100k': num_under_100k,
            'num_100k_250k': num_100k_250k,
            'num_250k_1m': num_250k_1m,
            'numsb_under_1m': numsbrev_under_1m,
            'lmi_tract_pct': lmi_tract_pct,
            'amt_total': amt_total,
            'lmi_tract_amount': lmi_tract_amount,
            'amt_under_100k': amt_under_100k,
            'amt_100k_250k': amt_100k_250k,
            'amt_250k_1m': amt_250k_1m,
            'amtsb_under_1m': amtsbrev_under_1m,
            'num_under_100k_pct': num_under_100k_pct,
            'num_100k_250k_pct': num_100k_250k_pct,
            'num_250k_1m_pct': num_250k_1m_pct,
            'numsb_under_1m_pct': numsb_under_1m_pct,
            'amt_under_100k_pct': amt_under_100k_pct,
            'amt_100k_250k_pct': amt_100k_250k_pct,
            'amt_250k_1m_pct': amt_250k_1m_pct,
            'amtsb_under_1m_pct': amtsb_under_1m_pct,
            'amt_lmi_tract_pct': amt_lmi_tract_pct
        }
    
    # Build table rows
    variables = [
        ('Total Loans', 'num_total', False),
        ('Loans Under $100K (% of Total)', 'num_under_100k_pct', True),
        ('Loans $100K-$250K (% of Total)', 'num_100k_250k_pct', True),
        ('Loans $250K-$1M (% of Total)', 'num_250k_1m_pct', True),
        ('Loans to Businesses Under $1M Revenue (% of Total)', 'numsb_under_1m_pct', True),
        ('Loans to LMI Tracts (% of Classified Loans)', 'lmi_tract_pct', True),
        ('Total loan amount', 'amt_total', False),
        ('Amount Under $100K (% of Total)', 'amt_under_100k_pct', True),
        ('Amount $100K-$250K (% of Total)', 'amt_100k_250k_pct', True),
        ('Amount $250K-$1M (% of Total)', 'amt_250k_1m_pct', True),
        ('Amount to Businesses Under $1M Revenue (% of Total)', 'amtsb_under_1m_pct', True),
        ('Amount to LMI Tracts (% of Classified Amount)', 'amt_lmi_tract_pct', True),
        # The header card's LMI figure is this row (BZ-031).
        ('Amount to LMI Tracts', 'lmi_tract_amount', False)
    ]
    
    for var_name, var_key, is_pct in variables:
        row = {'Variable': var_name}
        for year in sorted(years):
            if year in year_data_dict:
                value = year_data_dict[year].get(var_key, 0)
                row[str(year)] = value
            else:
                # A missing year is a gap, never 0 (no-data decision, 2026-11-17)
                row[str(year)] = None
        table_rows.append(row)
    
    result_df = pd.DataFrame(table_rows)
    print(f"DEBUG: create_county_summary_table: Created {len(result_df)} rows, {len(result_df.columns)} columns")
    if not result_df.empty:
        print(f"DEBUG: create_county_summary_table: First row: {result_df.iloc[0].to_dict()}")
    return result_df


def comparison_wording(dc: bool, metro: Optional[Dict], place_text: str = 'the county') -> Dict[str, str]:
    """Section 3 title, the areas it compares with, the metro column label and
    the note naming the metro (Jay, 2026-12-10). The page script mirrors this."""
    kind = (metro or {}).get('kind')
    label = 'Micro area' if kind == 'micro' else 'Metro'
    parts = ['DC' if dc else 'County'] + (['Micro Area' if kind == 'micro' else 'Metro'] if metro else []) + \
            ([] if dc else ['State']) + ['National']
    # NCRC style: no Oxford comma.
    title = 'Section 3: ' + ', '.join(parts[:-1]) + ' and ' + parts[-1] + ' Comparison'
    areas = ([f"the rest of its {'micropolitan' if kind == 'micro' else 'metro'} area"] if metro else []) + \
            ([] if dc else ['the state']) + ['the nation']
    areas_text = areas[0] if len(areas) == 1 else ', '.join(areas[:-1]) + ' and ' + areas[-1]
    note = ''
    if metro:
        n = metro.get('other_counties') or 0
        others = 'the one other county' if n == 1 else f'the other {n} counties'
        area = 'micropolitan area' if kind == 'micro' else 'metro area'
        note = f"{label}: {others} of the {metro.get('name')} {area}, not counting {place_text}."
    return {'title': title, 'areas': areas_text, 'metro_label': label, 'metro_note': note}


# Comparison metric -> benchmark dict key, for the metro column.
METRO_BENCHMARK_KEYS = {
    'Total Loans': 'total_loans',
    'Loans Under $100K (% of Total)': 'pct_loans_under_100k',
    'Loans $100K-$250K (% of Total)': 'pct_loans_100k_250k',
    'Loans $250K-$1M (% of Total)': 'pct_loans_250k_1m',
    'Loans to Businesses Under $1M Revenue (% of Total)': 'pct_loans_sb_under_1m',
    'Loans to Low Income Tracts (% of Classified Loans)': 'pct_loans_low_income',
    'Loans to Moderate Income Tracts (% of Classified Loans)': 'pct_loans_moderate_income',
    'Loans to Middle- or Upper-Income Tracts (% of Classified Loans)': 'pct_loans_upper_income',
    'Total loan amount': 'total_amount',
    'Amount Under $100K (% of Total)': 'pct_amount_under_100k',
    'Amount $100K-$250K (% of Total)': 'pct_amount_100k_250k',
    'Amount $250K-$1M (% of Total)': 'pct_amount_250k_1m',
    'Amount to Businesses Under $1M Revenue (% of Total)': 'pct_amount_sb_under_1m',
    'Amount to Low Income Tracts (% of Classified Amount)': 'pct_amount_low_income',
    'Amount to Moderate Income Tracts (% of Classified Amount)': 'pct_amount_moderate_income',
    'Amount to Middle- or Upper-Income Tracts (% of Classified Amount)': 'pct_amount_upper_income',
}


def benchmarks_from_row(row) -> Dict:
    """Benchmark shares from one row of BigQuery sums, with the state
    benchmark's denominators: sizes over all loans, tract income shares over
    loans with a tract income classification."""
    g = lambda k: float(row.get(k) or 0)
    tot, amt = g('total_loans'), g('total_amount')
    cls = g('low_income_loans') + g('moderate_income_loans') + g('upper_income_loans')
    cls_amt = g('low_income_amount') + g('moderate_income_amount') + g('upper_income_amount')
    pct = lambda a, b: (a / b * 100) if b > 0 else None
    return {
        'total_loans': int(tot), 'total_amount': amt,
        'pct_loans_under_100k': pct(g('num_under_100k'), tot), 'pct_loans_100k_250k': pct(g('num_100k_250k'), tot),
        'pct_loans_250k_1m': pct(g('num_250k_1m'), tot), 'pct_loans_sb_under_1m': pct(g('numsb_under_1m'), tot),
        'pct_loans_low_income': pct(g('low_income_loans'), cls), 'pct_loans_moderate_income': pct(g('moderate_income_loans'), cls),
        'pct_loans_upper_income': pct(g('upper_income_loans'), cls),
        'pct_amount_under_100k': pct(g('amt_under_100k'), amt), 'pct_amount_100k_250k': pct(g('amt_100k_250k'), amt),
        'pct_amount_250k_1m': pct(g('amt_250k_1m'), amt), 'pct_amount_sb_under_1m': pct(g('amtsb_under_1m'), amt),
        'pct_amount_low_income': pct(g('low_income_amount'), cls_amt), 'pct_amount_moderate_income': pct(g('moderate_income_amount'), cls_amt),
        'pct_amount_upper_income': pct(g('upper_income_amount'), cls_amt),
    }


def create_comparison_table(county_df: pd.DataFrame, state_benchmarks: Dict, national_benchmarks: Dict,
                           county_baseline_data: Optional[Dict] = None, year: Optional[int] = None,
                           baseline_year: Optional[int] = None, include_state: bool = True,
                           metro_benchmarks: Optional[Dict] = None) -> pd.DataFrame:
    """
    Create County, State, and National Comparison table for Section 3.

    Args:
        county_df: DataFrame with county data for all years (from aggregate table)
        state_benchmarks: Dictionary with state-level benchmark data for `year`
        national_benchmarks: Dictionary with national-level benchmark data for `year`
        county_baseline_data: Optional county figures for `baseline_year`, for the % change column
        year: the report's latest year (default: the newest year in county_df)
        baseline_year: the first year of the window (default: config.SB_YEARS[0])

    Returns:
        DataFrame with metrics as rows and County/State/National/% Change as columns,
        named for the years, e.g. "County (<year>)" and "% Change Since <baseline_year>"
    """
    if county_df.empty:
        print("DEBUG: create_comparison_table: county_df is empty")
        return pd.DataFrame()
    
    # Check if benchmarks are provided - use empty dict defaults if missing
    if not state_benchmarks:
        print("DEBUG: create_comparison_table: WARNING - state_benchmarks is empty or None, using defaults")
        state_benchmarks = {}
    if not national_benchmarks:
        print("DEBUG: create_comparison_table: WARNING - national_benchmarks is empty or None, using defaults")
        national_benchmarks = {}
    
    if year is None:
        year = int(pd.to_numeric(county_df['year'], errors='coerce').max()) if 'year' in county_df.columns else BizSightConfig.SB_LATEST_YEAR
    if baseline_year is None:
        baseline_year = BizSightConfig.SB_YEARS[0]
    county_col, state_col, national_col = f'County ({year})', f'State ({year})', f'National ({year})'
    change_col = f'% Change Since {baseline_year}'

    # Filter to the report's latest year (string or int year values)
    if 'year' in county_df.columns:
        county_latest = county_df[county_df['year'].astype(str) == str(year)].copy()
        print(f"DEBUG: Filtered to {year} data: {len(county_latest)} rows from {len(county_df)} total rows")
        
        print(f"DEBUG: Year column type: {county_df['year'].dtype}, unique values: {county_df['year'].unique()}")
        print(f"DEBUG: Year column sample values: {county_df['year'].head(10).tolist()}")
    else:
        county_latest = county_df.copy()
        print("DEBUG: No 'year' column in county_df, using all data")
        print(f"DEBUG: county_df columns: {county_df.columns.tolist()}")
    
    if county_latest.empty:
        print(f"DEBUG: No {year} data in county_df for comparison table")
        print(f"DEBUG: county_df shape: {county_df.shape}, columns: {county_df.columns.tolist()}")
        if 'year' in county_df.columns:
            print(f"DEBUG: Available years: {county_df['year'].unique()}")
            print(f"DEBUG: Year value types: {[type(v).__name__ for v in county_df['year'].unique()[:5]]}")
        return pd.DataFrame()
    
    # Calculate county metrics for the latest year
    num_under_100k = safe_int(county_latest.get('num_under_100k', pd.Series([0])).sum())
    num_100k_250k = safe_int(county_latest.get('num_100k_250k', pd.Series([0])).sum())
    num_250k_1m = safe_int(county_latest.get('num_250k_1m', pd.Series([0])).sum())
    
    amt_under_100k = safe_float(county_latest.get('amt_under_100k', pd.Series([0.0])).sum())
    amt_100k_250k = safe_float(county_latest.get('amt_100k_250k', pd.Series([0.0])).sum())
    amt_250k_1m = safe_float(county_latest.get('amt_250k_1m', pd.Series([0.0])).sum())
    
    numsb_col = 'numsbrev_under_1m' if 'numsbrev_under_1m' in county_latest.columns else 'numsb_under_1m'
    amtsb_col = 'amtsbrev_under_1m' if 'amtsbrev_under_1m' in county_latest.columns else 'amtsb_under_1m'
    numsb_under_1m = safe_int(county_latest.get(numsb_col, pd.Series([0])).sum())
    amtsb_under_1m = safe_float(county_latest.get(amtsb_col, pd.Series([0.0])).sum())
    
    # Calculate totals
    num_total = num_under_100k + num_100k_250k + num_250k_1m
    amt_total = amt_under_100k + amt_100k_250k + amt_250k_1m
    
    # Calculate LMI tract loans from pre-computed columns (low + moderate)
    if 'low_income_loans' in county_latest.columns:
        lmi_tract_loans = safe_int(county_latest['low_income_loans'].fillna(0).sum()) + safe_int(county_latest['moderate_income_loans'].fillna(0).sum() if 'moderate_income_loans' in county_latest.columns else 0)
    else:
        lmi_tract_loans = 0
    
    # Calculate income category breakdowns for the county's latest year from pre-computed columns
    county_low_income_loans = 0
    county_moderate_income_loans = 0
    county_middle_income_loans = 0
    county_upper_income_loans = 0
    county_low_income_amount = 0.0
    county_moderate_income_amount = 0.0
    county_middle_income_amount = 0.0
    county_upper_income_amount = 0.0

    if 'low_income_loans' in county_latest.columns:
        county_low_income_loans = int(county_latest['low_income_loans'].fillna(0).sum())
        county_moderate_income_loans = int(county_latest['moderate_income_loans'].fillna(0).sum()) if 'moderate_income_loans' in county_latest.columns else 0
        county_middle_income_loans = 0
        county_upper_income_loans = int(county_latest['midu_income_loans'].fillna(0).sum()) if 'midu_income_loans' in county_latest.columns else 0
    if 'low_income_amount' in county_latest.columns:
        county_low_income_amount = float(county_latest['low_income_amount'].fillna(0).sum())
        county_moderate_income_amount = float(county_latest['moderate_income_amount'].fillna(0).sum()) if 'moderate_income_amount' in county_latest.columns else 0.0
        county_middle_income_amount = 0.0
        county_upper_income_amount = float(county_latest['midu_income_amount'].fillna(0).sum()) if 'midu_income_amount' in county_latest.columns else 0.0
    
    # Calculate percentages
    county_pct_under_100k = (num_under_100k / num_total * 100) if num_total > 0 else None
    county_pct_100k_250k = (num_100k_250k / num_total * 100) if num_total > 0 else None
    county_pct_250k_1m = (num_250k_1m / num_total * 100) if num_total > 0 else None
    county_pct_sb_under_1m = (numsb_under_1m / num_total * 100) if num_total > 0 else None
    classified_num, classified_amt = classified_totals(county_latest)
    county_pct_lmi_tract = (lmi_tract_loans / classified_num * 100) if classified_num > 0 else None
    
    county_pct_amt_under_100k = (amt_under_100k / amt_total * 100) if amt_total > 0 else None
    county_pct_amt_100k_250k = (amt_100k_250k / amt_total * 100) if amt_total > 0 else None
    county_pct_amt_250k_1m = (amt_250k_1m / amt_total * 100) if amt_total > 0 else None
    county_pct_amt_sb_under_1m = (amtsb_under_1m / amt_total * 100) if amt_total > 0 else None
    
    county_pct_loans_low_income = (county_low_income_loans / classified_num * 100) if classified_num > 0 else None
    county_pct_loans_moderate_income = (county_moderate_income_loans / classified_num * 100) if classified_num > 0 else None
    county_pct_loans_middle_income = (county_middle_income_loans / classified_num * 100) if classified_num > 0 else None
    county_pct_loans_upper_income = (county_upper_income_loans / classified_num * 100) if classified_num > 0 else None
    
    county_pct_amount_low_income = (county_low_income_amount / classified_amt * 100) if classified_amt > 0 else None
    county_pct_amount_moderate_income = (county_moderate_income_amount / classified_amt * 100) if classified_amt > 0 else None
    county_pct_amount_middle_income = (county_middle_income_amount / classified_amt * 100) if classified_amt > 0 else None
    county_pct_amount_upper_income = (county_upper_income_amount / classified_amt * 100) if classified_amt > 0 else None
    
    # Get state and national values (with defaults). The source reports middle
    # and upper income tracts together (midu): the benchmark files hold that
    # share as pct_*_middle_upper_income, the BigQuery fallback as
    # pct_*_upper_income, and the county "upper" variables hold midu.
    state_total = state_benchmarks.get('total_loans', 0)
    state_amount = state_benchmarks.get('total_amount', 0.0)
    state_pct_under_100k = state_benchmarks.get('pct_loans_under_100k', None)
    state_pct_100k_250k = state_benchmarks.get('pct_loans_100k_250k', None)
    state_pct_250k_1m = state_benchmarks.get('pct_loans_250k_1m', None)
    state_pct_sb_under_1m = state_benchmarks.get('pct_loans_sb_under_1m', None)
    state_pct_lmi_tract = state_benchmarks.get('pct_loans_lmi_tract', None)
    state_pct_amt_under_100k = state_benchmarks.get('pct_amount_under_100k', None)
    state_pct_amt_100k_250k = state_benchmarks.get('pct_amount_100k_250k', None)
    state_pct_amt_250k_1m = state_benchmarks.get('pct_amount_250k_1m', None)
    state_pct_amt_sb_under_1m = state_benchmarks.get('pct_amount_sb_under_1m', None)
    state_pct_loans_low_income = state_benchmarks.get('pct_loans_low_income', None)
    state_pct_loans_moderate_income = state_benchmarks.get('pct_loans_moderate_income', None)
    state_pct_loans_middle_income = state_benchmarks.get('pct_loans_middle_income', None)
    state_pct_loans_upper_income = state_benchmarks.get('pct_loans_middle_upper_income', state_benchmarks.get('pct_loans_upper_income', None))
    state_pct_amount_low_income = state_benchmarks.get('pct_amount_low_income', None)
    state_pct_amount_moderate_income = state_benchmarks.get('pct_amount_moderate_income', None)
    state_pct_amount_middle_income = state_benchmarks.get('pct_amount_middle_income', None)
    state_pct_amount_upper_income = state_benchmarks.get('pct_amount_middle_upper_income', state_benchmarks.get('pct_amount_upper_income', None))
    
    national_total = national_benchmarks.get('total_loans', 0)
    national_amount = national_benchmarks.get('total_amount', 0.0)
    national_pct_under_100k = national_benchmarks.get('pct_loans_under_100k', None)
    national_pct_100k_250k = national_benchmarks.get('pct_loans_100k_250k', None)
    national_pct_250k_1m = national_benchmarks.get('pct_loans_250k_1m', None)
    national_pct_sb_under_1m = national_benchmarks.get('pct_loans_sb_under_1m', None)
    national_pct_lmi_tract = national_benchmarks.get('pct_loans_lmi_tract', None)
    national_pct_amt_under_100k = national_benchmarks.get('pct_amount_under_100k', None)
    national_pct_amt_100k_250k = national_benchmarks.get('pct_amount_100k_250k', None)
    national_pct_amt_250k_1m = national_benchmarks.get('pct_amount_250k_1m', None)
    national_pct_amt_sb_under_1m = national_benchmarks.get('pct_amount_sb_under_1m', None)
    national_pct_loans_low_income = national_benchmarks.get('pct_loans_low_income', None)
    national_pct_loans_moderate_income = national_benchmarks.get('pct_loans_moderate_income', None)
    national_pct_loans_middle_income = national_benchmarks.get('pct_loans_middle_income', None)
    national_pct_loans_upper_income = national_benchmarks.get('pct_loans_middle_upper_income', national_benchmarks.get('pct_loans_upper_income', None))
    national_pct_amount_low_income = national_benchmarks.get('pct_amount_low_income', None)
    national_pct_amount_moderate_income = national_benchmarks.get('pct_amount_moderate_income', None)
    national_pct_amount_middle_income = national_benchmarks.get('pct_amount_middle_income', None)
    national_pct_amount_upper_income = national_benchmarks.get('pct_amount_middle_upper_income', national_benchmarks.get('pct_amount_upper_income', None))
    
    # Calculate % change since the baseline year
    def calc_pct_change(current, base):
        if base is None or base == 0:
            return None
        try:
            base_val = float(base)
            current_val = float(current)
            if base_val > 0:
                return ((current_val - base_val) / base_val) * 100
        except (ValueError, TypeError):
            pass
        return None
    
    pct_change_total_loans = calc_pct_change(num_total, county_baseline_data.get('total_loans', 0) if county_baseline_data else 0)
    pct_change_total_amount = calc_pct_change(amt_total, county_baseline_data.get('total_amount', 0.0) if county_baseline_data else 0.0)
    pct_change_num_under_100k = calc_pct_change(num_under_100k, county_baseline_data.get('num_under_100k', 0) if county_baseline_data else 0)
    pct_change_num_100k_250k = calc_pct_change(num_100k_250k, county_baseline_data.get('num_100k_250k', 0) if county_baseline_data else 0)
    pct_change_num_250k_1m = calc_pct_change(num_250k_1m, county_baseline_data.get('num_250k_1m', 0) if county_baseline_data else 0)
    pct_change_numsb_under_1m = calc_pct_change(numsb_under_1m, county_baseline_data.get('numsb_under_1m', 0) if county_baseline_data else 0)
    pct_change_lmi_tract_loans = calc_pct_change(lmi_tract_loans, county_baseline_data.get('lmi_tract_loans', 0) if county_baseline_data else 0)
    pct_change_amt_under_100k = calc_pct_change(amt_under_100k, county_baseline_data.get('amt_under_100k', 0.0) if county_baseline_data else 0.0)
    pct_change_amt_100k_250k = calc_pct_change(amt_100k_250k, county_baseline_data.get('amt_100k_250k', 0.0) if county_baseline_data else 0.0)
    pct_change_amt_250k_1m = calc_pct_change(amt_250k_1m, county_baseline_data.get('amt_250k_1m', 0.0) if county_baseline_data else 0.0)
    pct_change_amtsb_under_1m = calc_pct_change(amtsb_under_1m, county_baseline_data.get('amtsb_under_1m', 0.0) if county_baseline_data else 0.0)
    pct_change_low_income_loans = calc_pct_change(county_low_income_loans, county_baseline_data.get('low_income_loans', 0) if county_baseline_data else 0)
    pct_change_moderate_income_loans = calc_pct_change(county_moderate_income_loans, county_baseline_data.get('moderate_income_loans', 0) if county_baseline_data else 0)
    pct_change_middle_income_loans = calc_pct_change(county_middle_income_loans, county_baseline_data.get('middle_income_loans', 0) if county_baseline_data else 0)
    pct_change_upper_income_loans = calc_pct_change(county_upper_income_loans, county_baseline_data.get('upper_income_loans', 0) if county_baseline_data else 0)
    pct_change_low_income_amount = calc_pct_change(county_low_income_amount, county_baseline_data.get('low_income_amount', 0.0) if county_baseline_data else 0.0)
    pct_change_moderate_income_amount = calc_pct_change(county_moderate_income_amount, county_baseline_data.get('moderate_income_amount', 0.0) if county_baseline_data else 0.0)
    pct_change_middle_income_amount = calc_pct_change(county_middle_income_amount, county_baseline_data.get('middle_income_amount', 0.0) if county_baseline_data else 0.0)
    pct_change_upper_income_amount = calc_pct_change(county_upper_income_amount, county_baseline_data.get('upper_income_amount', 0.0) if county_baseline_data else 0.0)
    
    # Build comparison data rows
    comparison_data = [
        {
            'Metric': 'Total Loans',
            county_col: num_total,
            state_col: state_total,
            national_col: national_total,
            change_col: pct_change_total_loans
        },
        {
            'Metric': 'Loans Under $100K (% of Total)',
            county_col: county_pct_under_100k,
            state_col: state_pct_under_100k,
            national_col: national_pct_under_100k,
            change_col: pct_change_num_under_100k
        },
        {
            'Metric': 'Loans $100K-$250K (% of Total)',
            county_col: county_pct_100k_250k,
            state_col: state_pct_100k_250k,
            national_col: national_pct_100k_250k,
            change_col: pct_change_num_100k_250k
        },
        {
            'Metric': 'Loans $250K-$1M (% of Total)',
            county_col: county_pct_250k_1m,
            state_col: state_pct_250k_1m,
            national_col: national_pct_250k_1m,
            change_col: pct_change_num_250k_1m
        },
        {
            'Metric': 'Loans to Businesses Under $1M Revenue (% of Total)',
            county_col: county_pct_sb_under_1m,
            state_col: state_pct_sb_under_1m,
            national_col: national_pct_sb_under_1m,
            change_col: pct_change_numsb_under_1m
        },
        {
            'Metric': 'Loans to Low Income Tracts (% of Classified Loans)',
            county_col: county_pct_loans_low_income,
            state_col: state_pct_loans_low_income,
            national_col: national_pct_loans_low_income,
            change_col: pct_change_low_income_loans
        },
        {
            'Metric': 'Loans to Moderate Income Tracts (% of Classified Loans)',
            county_col: county_pct_loans_moderate_income,
            state_col: state_pct_loans_moderate_income,
            national_col: national_pct_loans_moderate_income,
            change_col: pct_change_moderate_income_loans
        },
        {
            'Metric': 'Loans to Middle- or Upper-Income Tracts (% of Classified Loans)',
            county_col: county_pct_loans_upper_income,
            state_col: state_pct_loans_upper_income,
            national_col: national_pct_loans_upper_income,
            change_col: pct_change_upper_income_loans
        },
        {
            'Metric': 'Total loan amount',
            county_col: amt_total,
            state_col: state_amount,
            national_col: national_amount,
            change_col: pct_change_total_amount
        },
        {
            'Metric': 'Amount Under $100K (% of Total)',
            county_col: county_pct_amt_under_100k,
            state_col: state_pct_amt_under_100k,
            national_col: national_pct_amt_under_100k,
            change_col: pct_change_amt_under_100k
        },
        {
            'Metric': 'Amount $100K-$250K (% of Total)',
            county_col: county_pct_amt_100k_250k,
            state_col: state_pct_amt_100k_250k,
            national_col: national_pct_amt_100k_250k,
            change_col: pct_change_amt_100k_250k
        },
        {
            'Metric': 'Amount $250K-$1M (% of Total)',
            county_col: county_pct_amt_250k_1m,
            state_col: state_pct_amt_250k_1m,
            national_col: national_pct_amt_250k_1m,
            change_col: pct_change_amt_250k_1m
        },
        {
            'Metric': 'Amount to Businesses Under $1M Revenue (% of Total)',
            county_col: county_pct_amt_sb_under_1m,
            state_col: state_pct_amt_sb_under_1m,
            national_col: national_pct_amt_sb_under_1m,
            change_col: pct_change_amtsb_under_1m
        },
        {
            'Metric': 'Amount to Low Income Tracts (% of Classified Amount)',
            county_col: county_pct_amount_low_income,
            state_col: state_pct_amount_low_income,
            national_col: national_pct_amount_low_income,
            change_col: pct_change_low_income_amount
        },
        {
            'Metric': 'Amount to Moderate Income Tracts (% of Classified Amount)',
            county_col: county_pct_amount_moderate_income,
            state_col: state_pct_amount_moderate_income,
            national_col: national_pct_amount_moderate_income,
            change_col: pct_change_moderate_income_amount
        },
        {
            'Metric': 'Amount to Middle- or Upper-Income Tracts (% of Classified Amount)',
            county_col: county_pct_amount_upper_income,
            state_col: state_pct_amount_upper_income,
            national_col: national_pct_amount_upper_income,
            change_col: pct_change_upper_income_amount
        }
    ]
    
    # Share rows: the change is in percentage points of the share, as on the
    # page (a share that fell from 40% to 35% is -5.0pp), not the relative
    # change of the counts or dollars behind it.
    share_change = share_pp_changes(county_baseline_data, {
        'Loans Under $100K (% of Total)': county_pct_under_100k,
        'Loans $100K-$250K (% of Total)': county_pct_100k_250k,
        'Loans $250K-$1M (% of Total)': county_pct_250k_1m,
        'Loans to Businesses Under $1M Revenue (% of Total)': county_pct_sb_under_1m,
        'Loans to Low Income Tracts (% of Classified Loans)': county_pct_loans_low_income,
        'Loans to Moderate Income Tracts (% of Classified Loans)': county_pct_loans_moderate_income,
        'Loans to Middle- or Upper-Income Tracts (% of Classified Loans)': county_pct_loans_upper_income,
        'Amount Under $100K (% of Total)': county_pct_amt_under_100k,
        'Amount $100K-$250K (% of Total)': county_pct_amt_100k_250k,
        'Amount $250K-$1M (% of Total)': county_pct_amt_250k_1m,
        'Amount to Businesses Under $1M Revenue (% of Total)': county_pct_amt_sb_under_1m,
        'Amount to Low Income Tracts (% of Classified Amount)': county_pct_amount_low_income,
        'Amount to Moderate Income Tracts (% of Classified Amount)': county_pct_amount_moderate_income,
        'Amount to Middle- or Upper-Income Tracts (% of Classified Amount)': county_pct_amount_upper_income,
    })
    for row in comparison_data:
        if row['Metric'] in share_change:
            row[change_col] = share_change[row['Metric']]

    # Rest of the metro (Jay, 2026-12-10), from BigQuery sums; no column when
    # the county is outside a metro or micro area or is its area's only county.
    metro_col = f'Metro ({year})'
    if metro_benchmarks and metro_benchmarks.get('total_loans'):
        for row in comparison_data:
            key = METRO_BENCHMARK_KEYS.get(row['Metric'])
            if key:
                row[metro_col] = metro_benchmarks.get(key)

    print(f"DEBUG: create_comparison_table: Built {len(comparison_data)} rows of comparison data")
    if comparison_data:
        print(f"DEBUG: create_comparison_table: First row sample: {comparison_data[0]}")
    
    result_df = pd.DataFrame(comparison_data)
    # Column order (Jay, 2026-12-10): change, then the subject county, then the
    # wider areas from nearest to farthest. DC is its own state, so it has no
    # State column (include_state=False).
    if not result_df.empty:
        order = ['Metric', change_col, county_col, metro_col] + ([state_col] if include_state else []) + [national_col]
        result_df = result_df[[c for c in order if c in result_df.columns]]
    print(f"DEBUG: create_comparison_table: Returning DataFrame with {len(result_df)} rows, {len(result_df.columns)} columns")
    if not result_df.empty:
        print(f"DEBUG: create_comparison_table: DataFrame columns: {result_df.columns.tolist()}")
    return result_df


def clean_lender_name(name: str) -> str:
    """
    Clean and abbreviate lender names.
    
    Args:
        name: Raw lender name
    
    Returns:
        Cleaned lender name
    """
    if not name or not isinstance(name, str):
        return str(name) if name else ''
    
    # Abbreviate common bank name suffixes
    name = name.strip()
    
    # American Express National Bank -> American Express
    if 'AMERICAN EXPRESS NATIONAL BANK' in name.upper():
        return 'American Express'
    
    # Drop the charter suffix: N.A., NA, "N A", National Association, and the
    # CRA spelling "CO.NA". "National Bank" is part of the name and stays:
    # "Old National Bank" is not "Old" (2026-12-06).
    name = _CHARTER_SUFFIX.sub('', name)

    # Strip trailing commas/periods from FFIEC source data; CRA names arrive in
    # capitals and are shown in proper case (2026-12-06).
    name = strip_trailing_punctuation(name)
    return proper_case(name, force=True)


def lender_key(df: pd.DataFrame) -> str:
    """The column that identifies a lender: agency code plus respondent ID
    (`lender_key`), never the name. A respondent ID is unique only within its
    agency; eight IDs belong to two lenders each (2026-12-01)."""
    for col in ('lender_key', 'respondent_id', 'lender_name'):
        if col in df.columns:
            return col
    return 'lender_name'


def _roster_headquarters(df: pd.DataFrame):
    """A headquarters lookup for display_names from the roster columns the
    disclosure query carries (hq_city, hq_state)."""
    if not {'lender_key', 'hq_city', 'hq_state'} <= set(df.columns):
        return None
    rows = df.drop_duplicates('lender_key')
    hq = {str(k): place(c, s) for k, c, s in zip(rows['lender_key'], rows['hq_city'], rows['hq_state'])}
    return lambda keys: {k: hq[k] for k in keys if hq.get(k)}


# CRA agency codes in the FFIEC disclosure files.
CRA_AGENCIES = {'1': 'OCC', '2': 'Federal Reserve', '3': 'FDIC', '4': 'OTS'}


def unnamed_lender_label(key) -> str:
    """The name shown for a lender the CRA roster has no row for: its agency
    and respondent ID, never "Unknown" (2026-12-03)."""
    agency, _, resid = str(key).partition('-')
    regulator = CRA_AGENCIES.get(agency.lstrip('0') or agency)
    agency_text = f"agency {agency}, {regulator}" if regulator else f"agency {agency}"
    return f"Lender without a roster name ({agency_text}; respondent ID {resid})"


def _has_no_name(name) -> bool:
    return not isinstance(name, str) or not name.strip() or name.strip().casefold() == 'unknown'


def apply_lender_names(*frames: pd.DataFrame) -> None:
    """Give every lender one name across the given frames, keyed by agency
    code plus respondent ID: the latest name, with headquarters city and state
    where two lenders in the report share a name (the CRA ID when the roster
    has no city). Names are decided on all frames together, so the latest-year table
    and the year-by-year figures agree. Changes the frames in place."""
    frames = [f for f in frames if f is not None and not f.empty and 'lender_key' in f.columns]
    if not frames:
        return
    combined = pd.concat(frames, ignore_index=True)
    # Shortened first ("... National Bank" -> "..."), so names that become
    # the same after shortening are told apart too.
    combined['lender_name'] = combined['lender_name'].map(lambda n: n if _has_no_name(n) else clean_lender_name(n))
    unnamed = combined['lender_name'].map(_has_no_name)
    combined.loc[unnamed, 'lender_name'] = combined.loc[unnamed, 'lender_key'].map(unnamed_lender_label)
    names = display_names(combined, 'lender_key', headquarters=_roster_headquarters(combined), id_label='CRA ID')
    for f in frames:
        f['lender_name'] = f['lender_key'].astype(str).map(names).fillna(f['lender_name'])


def create_top_lenders_table(df: pd.DataFrame, year: int = BizSightConfig.SB_LATEST_YEAR) -> pd.DataFrame:
    """
    Create top lenders table for Section 4 (one year, the report's latest).

    Shows top lenders by number of loans in that year with income category breakdowns.

    Args:
        df: DataFrame from disclosure table query (must include lender_name and all SB fields)
        year: Year to use for the table (core.py passes the run's latest year)
    
    Returns:
        DataFrame with lenders sorted by Num Total descending
    """
    if df.empty:
        return pd.DataFrame()
    
    # Filter to specified year (handle both string and int)
    print(f"DEBUG: create_top_lenders_table: Filtering to year {year}")
    print(f"DEBUG: create_top_lenders_table: Input df has {len(df)} rows")
    print(f"DEBUG: create_top_lenders_table: Available years in df: {df['year'].unique() if 'year' in df.columns else 'no year column'}")
    
    if 'year' in df.columns:
        if df['year'].dtype in ['int64', 'int32', 'int']:
            year_df = df[df['year'] == year].copy()
        else:
            year_df_str = df['year'].astype(str)
            year_df = df[year_df_str == str(year)].copy()
    else:
        print(f"DEBUG: WARNING - No 'year' column in disclosure_df, using all data (this may be wrong!)")
        year_df = df.copy()
    
    print(f"DEBUG: create_top_lenders_table: After filtering to {year}, year_df has {len(year_df)} rows")
    if not year_df.empty:
        print(f"DEBUG: create_top_lenders_table: Years in filtered df: {year_df['year'].unique() if 'year' in year_df.columns else 'no year column'}")
    
    if year_df.empty:
        print(f"DEBUG: WARNING - No data for year {year} in disclosure_df")
        return pd.DataFrame()
    
    # Map field names (handle variations)
    field_map = {
        'num_under_100k': ['num_under_100k', 'Num_Under_100K', 'NUM_UNDER_100K'],
        'num_100k_250k': ['num_100k_250k', 'Num_100K_250K', 'NUM_100K_250K'],
        'num_250k_1m': ['num_250k_1m', 'Num_250K_1M', 'NUM_250K_1M'],
        'amt_under_100k': ['amt_under_100k', 'Amt_Under_100K', 'AMT_UNDER_100K'],
        'amt_100k_250k': ['amt_100k_250k', 'Amt_100K_250K', 'AMT_100K_250K'],
        'amt_250k_1m': ['amt_250k_1m', 'Amt_250K_1M', 'AMT_250K_1M'],
        'numsbrev_under_1m': ['numsbrev_under_1m', 'NumsbRev_Under_1M', 'NUMSBREV_UNDER_1M', 'numsb_under_1m'],
        'amtsbrev_under_1m': ['amtsbrev_under_1m', 'AmtsbRev_Under_1M', 'AMTSBREV_UNDER_1M', 'amtsb_under_1m'],
        'income_group_total': ['income_group_total', 'Income_Group_Total', 'INCOME_GROUP_TOTAL']
    }
    
    # Find actual column names
    available_cols = year_df.columns.tolist()
    actual_fields = {}
    for key, possible_names in field_map.items():
        found = False
        for name in possible_names:
            if name in available_cols:
                actual_fields[key] = name
                found = True
                break
        if not found:
            actual_fields[key] = key
    
    # Aggregate by lender
    lender_data = []
    
    # Verify we only have data for the specified year
    if 'year' in year_df.columns:
        unique_years = year_df['year'].unique()
        if len(unique_years) > 1 or (len(unique_years) == 1 and unique_years[0] != year):
            print(f"DEBUG: WARNING - year_df contains data for years {unique_years}, expected only {year}")
        else:
            print(f"DEBUG: Verified year_df contains only year {year} data")
    
    key = lender_key(year_df)
    for _, lender_df in year_df.groupby(key, sort=False):
        lender_name = lender_df['lender_name'].iloc[0]
        
        # Debug: Check if this lender has multiple rows (which is expected for different income groups/loan sizes)
        if len(lender_df) > 1:
            print(f"DEBUG: Lender {lender_name} has {len(lender_df)} rows (expected for different income groups/loan sizes)")
        
        # Sum numeric fields
        num_under_100k = safe_int(lender_df[actual_fields['num_under_100k']].sum()) if actual_fields['num_under_100k'] in lender_df.columns else 0
        num_100k_250k = safe_int(lender_df[actual_fields['num_100k_250k']].sum()) if actual_fields['num_100k_250k'] in lender_df.columns else 0
        num_250k_1m = safe_int(lender_df[actual_fields['num_250k_1m']].sum()) if actual_fields['num_250k_1m'] in lender_df.columns else 0
        
        amt_under_100k = safe_float(lender_df[actual_fields['amt_under_100k']].sum()) if actual_fields['amt_under_100k'] in lender_df.columns else 0.0
        amt_100k_250k = safe_float(lender_df[actual_fields['amt_100k_250k']].sum()) if actual_fields['amt_100k_250k'] in lender_df.columns else 0.0
        amt_250k_1m = safe_float(lender_df[actual_fields['amt_250k_1m']].sum()) if actual_fields['amt_250k_1m'] in lender_df.columns else 0.0
        
        numsb_col = actual_fields['numsbrev_under_1m']
        amtsb_col = actual_fields['amtsbrev_under_1m']
        numsbrev_under_1m = safe_int(lender_df[numsb_col].sum()) if numsb_col in lender_df.columns else 0
        amtsbrev_under_1m = safe_float(lender_df[amtsb_col].sum()) if amtsb_col in lender_df.columns else 0.0
        
        # Calculate totals
        num_total = num_under_100k + num_100k_250k + num_250k_1m
        amt_total = amt_under_100k + amt_100k_250k + amt_250k_1m
        
        # Calculate LMI and income category breakdowns from pre-computed columns
        lmi_tract_pct = 0.0
        lmi_tract_amt_pct = 0.0
        low_income_num = 0
        moderate_income_num = 0
        middle_income_num = 0
        upper_income_num = 0
        low_income_amt = 0.0
        moderate_income_amt = 0.0
        middle_income_amt = 0.0
        upper_income_amt = 0.0

        classified_num, classified_amt = classified_totals(lender_df)
        if 'low_income_loans' in lender_df.columns:
            low_income_num = safe_int(lender_df['low_income_loans'].fillna(0).sum())
            moderate_income_num = safe_int(lender_df['moderate_income_loans'].fillna(0).sum()) if 'moderate_income_loans' in lender_df.columns else 0
            middle_income_num = 0
            upper_income_num = safe_int(lender_df['midu_income_loans'].fillna(0).sum()) if 'midu_income_loans' in lender_df.columns else 0
            lmi_num = low_income_num + moderate_income_num
            lmi_tract_pct = (lmi_num / classified_num * 100) if classified_num > 0 else None
        if 'low_income_amount' in lender_df.columns:
            low_income_amt = safe_float(lender_df['low_income_amount'].fillna(0).sum())
            moderate_income_amt = safe_float(lender_df['moderate_income_amount'].fillna(0).sum()) if 'moderate_income_amount' in lender_df.columns else 0.0
            middle_income_amt = 0.0
            upper_income_amt = safe_float(lender_df['midu_income_amount'].fillna(0).sum()) if 'midu_income_amount' in lender_df.columns else 0.0
            lmi_amt = low_income_amt + moderate_income_amt
            lmi_tract_amt_pct = (lmi_amt / classified_amt * 100) if classified_amt > 0 else None
        
        # Calculate percentages
        num_under_100k_pct = (num_under_100k / num_total * 100) if num_total > 0 else None
        num_100k_250k_pct = (num_100k_250k / num_total * 100) if num_total > 0 else None
        num_250k_1m_pct = (num_250k_1m / num_total * 100) if num_total > 0 else None
        numsb_under_1m_pct = (numsbrev_under_1m / num_total * 100) if num_total > 0 else None
        
        amt_under_100k_pct = (amt_under_100k / amt_total * 100) if amt_total > 0 else None
        amt_100k_250k_pct = (amt_100k_250k / amt_total * 100) if amt_total > 0 else None
        amt_250k_1m_pct = (amt_250k_1m / amt_total * 100) if amt_total > 0 else None
        amtsb_under_1m_pct = (amtsbrev_under_1m / amt_total * 100) if amt_total > 0 else None
        
        low_income_pct = (low_income_num / classified_num * 100) if classified_num > 0 else None
        moderate_income_pct = (moderate_income_num / classified_num * 100) if classified_num > 0 else None
        middle_income_pct = (middle_income_num / classified_num * 100) if classified_num > 0 else None
        upper_income_pct = (upper_income_num / classified_num * 100) if classified_num > 0 else None
        
        low_income_amt_pct = (low_income_amt / classified_amt * 100) if classified_amt > 0 else None
        moderate_income_amt_pct = (moderate_income_amt / classified_amt * 100) if classified_amt > 0 else None
        middle_income_amt_pct = (middle_income_amt / classified_amt * 100) if classified_amt > 0 else None
        upper_income_amt_pct = (upper_income_amt / classified_amt * 100) if classified_amt > 0 else None
        
        # Clean lender name (abbreviate common suffixes); names keyed by
        # lender_key were already cleaned and told apart by apply_lender_names.
        cleaned_lender_name = lender_name if key == 'lender_key' else clean_lender_name(lender_name)
        
        lender_row = {
            'Lender Name': proper_case(cleaned_lender_name) if isinstance(cleaned_lender_name, str) else str(cleaned_lender_name),
            'Num Total': num_total,
            'Num Under 100K': num_under_100k,
            'Num Under 100K %': num_under_100k_pct,
            'Num 100K 250K': num_100k_250k,
            'Num 100K 250K %': num_100k_250k_pct,
            'Num 250K 1M': num_250k_1m,
            'Num 250K 1M %': num_250k_1m_pct,
            'Numsb Under 1M': numsbrev_under_1m,
            'Numsb Under 1M %': numsb_under_1m_pct,
            'Lmi Tract': lmi_tract_pct,
            'Low Income %': low_income_pct,
            'Moderate Income %': moderate_income_pct,
            'Middle or Upper Income %': upper_income_pct,
            'Amt Total': amt_total,
            'Amt Under 100K': amt_under_100k,
            'Amt Under 100K %': amt_under_100k_pct,
            'Amt 100K 250K': amt_100k_250k,
            'Amt 100K 250K %': amt_100k_250k_pct,
            'Amt 250K 1M': amt_250k_1m,
            'Amt 250K 1M %': amt_250k_1m_pct,
            'Amtsb Under 1M': amtsbrev_under_1m,
            'Amtsb Under 1M %': amtsb_under_1m_pct,
            'Amount to LMI Tracts': lmi_tract_amt_pct,
            'Low Income Amt %': low_income_amt_pct,
            'Moderate Income Amt %': moderate_income_amt_pct,
            'Middle or Upper Income Amt %': upper_income_amt_pct
        }
        
        lender_data.append(lender_row)
    
    # Sort by Num Total descending
    lender_data.sort(key=lambda x: x['Num Total'], reverse=True)
    
    if not lender_data:
        return pd.DataFrame()
    
    result_df = pd.DataFrame(lender_data)
    
    # Debug: Verify totals and year filtering
    if not result_df.empty:
        total_loans_all_lenders = result_df['Num Total'].sum()
        total_amount_all_lenders = result_df['Amt Total'].sum()
        print(f"DEBUG: create_top_lenders_table: Total loans across all lenders: {total_loans_all_lenders:,}")
        print(f"DEBUG: create_top_lenders_table: Total amount across all lenders (thousands): {total_amount_all_lenders:,.0f}")
        print(f"DEBUG: create_top_lenders_table: Number of unique lenders: {len(result_df)}")
        if len(result_df) > 0:
            top_lender = result_df.iloc[0]
            print(f"DEBUG: create_top_lenders_table: Top lender: {top_lender['Lender Name']}, Loans: {top_lender['Num Total']:,}, Amount: ${top_lender['Amt Total']:,.0f}")
    
    return result_df


def calculate_hhi_for_lenders(disclosure_df: pd.DataFrame, year: int = BizSightConfig.SB_LATEST_YEAR) -> Optional[float]:
    """
    Calculate HHI for a specific year from disclosure data.
    
    Args:
        disclosure_df: DataFrame with disclosure data
        year: Year to calculate HHI for
    
    Returns:
        HHI value (0-10,000 scale) or None if calculation fails
    """
    if disclosure_df.empty or 'year' not in disclosure_df.columns:
        return None
    
    # Filter to year data
    if disclosure_df['year'].dtype in ['int64', 'int32', 'int']:
        year_df = disclosure_df[disclosure_df['year'] == year].copy()
    else:
        year_df_str = disclosure_df['year'].astype(str)
        year_df = disclosure_df[year_df_str == str(year)].copy()
    
    if year_df.empty or 'lender_name' not in year_df.columns:
        return None

    # One row per lender per county and year (agency code plus respondent ID).
    key = lender_key(year_df)
    dedupe = [c for c in ('geoid5', key) if c in year_df.columns]
    year_df = year_df.drop_duplicates(subset=dedupe, keep='first')

    # Sum all amount fields for each lender
    amt_fields = ['amt_under_100k', 'amt_100k_250k', 'amt_250k_1m']
    lender_amounts = {}
    for lender_name, lender_df in year_df.groupby(key, sort=False):
        total_amt = 0.0
        for field in amt_fields:
            if field in lender_df.columns:
                amt_sum = lender_df[field].sum()
                total_amt += float(amt_sum) if pd.notna(amt_sum) else 0.0
        if total_amt > 0:
            lender_amounts[lender_name] = total_amt
    
    return hhi_from_amounts(lender_amounts)


def hhi_from_amounts(lender_amounts: Dict[str, float]) -> Optional[float]:
    """HHI (0 to 10,000) from each lender's total amount: the sum of squared
    percentage market shares. Used for the county and the statewide figure."""
    lender_amounts = {k: v for k, v in (lender_amounts or {}).items() if v and v > 0}
    if not lender_amounts:
        return None
    total_amount = sum(lender_amounts.values())
    if total_amount <= 0:
        return None
    hhi = sum(((amt / total_amount) * 100) ** 2 for amt in lender_amounts.values())
    return round(hhi, 2)


def statewide_hhi_by_year(rows, years: List[int]) -> List[Dict]:
    """Statewide HHI per year from get_state_lender_amounts rows
    (year, lender_key, lender_name, amt), with hhi_from_amounts as for the
    county. Lenders are summed by key, never by name."""
    by_year: Dict[int, Dict[str, float]] = {}
    for row in rows or []:
        amounts = by_year.setdefault(int(row['year']), {})
        ident = row.get('lender_key') or row['lender_name']
        amounts[ident] = amounts.get(ident, 0.0) + float(row['amt'] or 0)
    return [{'year': y, 'hhi_value': hhi_from_amounts(by_year.get(int(y), {}))} for y in years]


def calculate_hhi_by_year(disclosure_df: pd.DataFrame, years: List[int]) -> List[Dict]:
    """
    Calculate HHI for each year in `years`.
    
    Args:
        disclosure_df: DataFrame with disclosure data for all years
        years: List of years to calculate HHI for
        
    Returns:
        List of dictionaries with year, hhi_value, and concentration_level
    """
    hhi_by_year = []
    
    if disclosure_df.empty or 'year' not in disclosure_df.columns:
        return hhi_by_year
    
    for year in years:
        hhi_value = calculate_hhi_for_lenders(disclosure_df, year)
        
        if hhi_value is not None:
            # Determine concentration level
            if hhi_value < 1500:
                concentration = 'Low concentration (competitive market)'
            elif hhi_value < 2500:
                concentration = 'Moderate concentration'
            else:
                concentration = 'High concentration'
            
            hhi_by_year.append({
                'year': year,
                'hhi_value': hhi_value,
                'concentration_level': concentration
            })
        else:
            hhi_by_year.append({
                'year': year,
                'hhi_value': None,
                'concentration_level': 'Data not available'
            })
    
    return hhi_by_year
