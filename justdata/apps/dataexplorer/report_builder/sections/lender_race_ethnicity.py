"""Lender race/ethnicity section table."""
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


RACE_COLUMNS = ['White (%)', 'Hispanic (%)', 'Black (%)', 'Asian (%)', 'Native American (%)',
                'Hawaiian/Pacific Islander (%)', 'Multi-Racial (non-Hispanic and two or more races) (%)']
_RACE_SOURCE = ['white_originations', 'hispanic_originations', 'black_originations', 'asian_originations',
                'native_american_originations', 'hopi_originations', 'multi_racial_originations']


def shown_race_groups(df: pd.DataFrame) -> set:
    """The race columns a lender table shows for these loans: every group that is at least 1% of all the
    loans in df (the page rule). Used to give every loan purpose the same columns (Jay, 2026-12-13)."""
    if df.empty or 'total_originations' not in df.columns:
        return set()
    total = int(df['total_originations'].sum())
    if total <= 0:
        return set()
    return {col for col, src in zip(RACE_COLUMNS, _RACE_SOURCE)
            if src in df.columns and int(df[src].sum()) / total * 100 >= 1.0}


_POPULATION_SOURCE = ['white_percentage', 'hispanic_percentage', 'black_percentage', 'asian_percentage',
                      'native_american_percentage', 'hopi_percentage', 'multi_racial_percentage']


def population_race_groups(census_data: Optional[Dict]) -> Optional[set]:
    """The race columns a lender table shows by the area's population (Jay, 2026-12-13): a group is a column when
    it is at least 1% of the area's people. The same census figures as the Population Share column (ACS, else the
    2020 Census, else the older layout), weighted by each county's population. None when there are no census
    figures, so the caller falls back to the loans."""
    total, by_group = 0.0, [0.0] * len(_POPULATION_SOURCE)
    for county_census in (census_data or {}).values():
        periods = (county_census or {}).get('time_periods')
        if periods is not None:
            demographics = ((periods.get('acs') or {}).get('demographics')
                            or (periods.get('census2020') or {}).get('demographics'))
        else:
            demographics = (county_census or {}).get('demographics')
        pop = (demographics or {}).get('total_population') or 0
        if not demographics or pop <= 0:
            continue
        total += pop
        for i, key in enumerate(_POPULATION_SOURCE):
            by_group[i] += (demographics.get(key) or 0) / 100 * pop
    if total <= 0:
        return None
    return {col for col, n in zip(RACE_COLUMNS, by_group) if n / total * 100 >= 1.0}


def create_lender_race_ethnicity_table(df: pd.DataFrame, years: List[int], census_data: Dict = None,
                                       all_groups: bool = False, groups=None) -> pd.DataFrame:
    """
    Create loans by race and ethnicity table with lenders as rows.
    
    Structure: Rows = Lenders, Columns = Race/Ethnicity percentages
    Only includes race/ethnicity categories that are >= 1% of total loans across all lenders
    (the web page rule). With all_groups=True every group is included, however small: the
    Excel download uses that.
    """
    if df.empty or 'lender_name' not in df.columns:
        return pd.DataFrame()
    
    # First, calculate total loans across all lenders to determine which races are >= 1%
    # Threshold uses total_originations (which contains applications when action_taken includes 1-5,
    # or originations when action_taken is just '1')
    total_all_loans = int(df['total_originations'].sum())
    
    # Calculate total for each race category across all lenders
    total_hispanic = int(df['hispanic_originations'].sum())
    total_black = int(df['black_originations'].sum())
    total_white = int(df['white_originations'].sum())
    total_asian = int(df['asian_originations'].sum())
    total_native_american = int(df['native_american_originations'].sum())
    total_hopi = int(df['hopi_originations'].sum())
    total_multi_racial = int(df['multi_racial_originations'].sum()) if 'multi_racial_originations' in df.columns else 0
    
    # Calculate percentages for threshold check (1% of all applications/originations)
    race_percentages = {
        'White (%)': (total_white / total_all_loans * 100) if total_all_loans > 0 else 0,
        'Hispanic (%)': (total_hispanic / total_all_loans * 100) if total_all_loans > 0 else 0,
        'Black (%)': (total_black / total_all_loans * 100) if total_all_loans > 0 else 0,
        'Asian (%)': (total_asian / total_all_loans * 100) if total_all_loans > 0 else 0,
        'Native American (%)': (total_native_american / total_all_loans * 100) if total_all_loans > 0 else 0,
        'Hawaiian/Pacific Islander (%)': (total_hopi / total_all_loans * 100) if total_all_loans > 0 else 0,
        'Multi-Racial (non-Hispanic and two or more races) (%)': (total_multi_racial / total_all_loans * 100) if total_all_loans > 0 else 0
    }
    
    # Filter to only include races >= 1%
    # groups: the columns to show, decided once for every loan purpose so they do not change when the reader
    # flips between purposes (Jay, 2026-12-13). Without it the 1% rule is applied to these loans alone.
    included_races = {k: v for k, v in race_percentages.items()
                      if all_groups or (k in groups if groups is not None else v >= 1.0)}
    
    # Aggregate across all years for each lender
    lender_data = []
    # One pass over the data (groupby), not one filter per lender: the Excel
    # export runs these over every lender in the area (2026-12-03).
    for lender_name, lender_df in df.groupby('lender_name', sort=False):
        
        total = int(lender_df['total_originations'].sum())
        loans_with_demo = int(lender_df['loans_with_demographic_data'].sum()) if 'loans_with_demographic_data' in lender_df.columns else total
        
        hispanic = int(lender_df['hispanic_originations'].sum())
        black = int(lender_df['black_originations'].sum())
        white = int(lender_df['white_originations'].sum())
        asian = int(lender_df['asian_originations'].sum())
        native_american = int(lender_df['native_american_originations'].sum())
        hopi = int(lender_df['hopi_originations'].sum())
        multi_racial = int(lender_df['multi_racial_originations'].sum()) if 'multi_racial_originations' in lender_df.columns else 0
        
        # Shares are of loans with race and ethnicity data. With none, the shares are
        # unknown (N/A), not 0%.
        denominator = loans_with_demo
        
        # Get lender type if available
        # One type per LEI, from canonicalize_lenders(); shown as Bank or Affiliate,
        # Credit Union or Mortgage Company (lender_identity.py).
        from justdata.apps.dataexplorer.report_builder.lender_identity import display_lender_type
        lender_type = display_lender_type(lender_df)
        
        # Build lender row with only included races
        lender_row = {
            'Lender': lender_name,
            'Total Loans': f"{total:,}",
            'Lender Type': lender_type,
            '_share_base': denominator,  # loans with race and ethnicity data, for the page's small-number rule
            # False when the rows carry no with-data count (the base above is then all loans)
            '_has_race_count': 'loans_with_demographic_data' in lender_df.columns,
        }
        
        # Add only races that are >= 1% of total loans
        if 'White (%)' in included_races:
            lender_row['White (%)'] = (f"{white / denominator * 100:.1f}" if denominator > 0 else 'N/A')
        if 'Hispanic (%)' in included_races:
            lender_row['Hispanic (%)'] = (f"{hispanic / denominator * 100:.1f}" if denominator > 0 else 'N/A')
        if 'Black (%)' in included_races:
            lender_row['Black (%)'] = (f"{black / denominator * 100:.1f}" if denominator > 0 else 'N/A')
        if 'Asian (%)' in included_races:
            lender_row['Asian (%)'] = (f"{asian / denominator * 100:.1f}" if denominator > 0 else 'N/A')
        if 'Native American (%)' in included_races:
            lender_row['Native American (%)'] = (f"{native_american / denominator * 100:.1f}" if denominator > 0 else 'N/A')
        if 'Hawaiian/Pacific Islander (%)' in included_races:
            lender_row['Hawaiian/Pacific Islander (%)'] = (f"{hopi / denominator * 100:.1f}" if denominator > 0 else 'N/A')
        if 'Multi-Racial (non-Hispanic and two or more races) (%)' in included_races:
            lender_row['Multi-Racial (non-Hispanic and two or more races) (%)'] = (f"{multi_racial / denominator * 100:.1f}" if denominator > 0 else 'N/A')
        
        # The loan count behind each share, in hidden _n: columns, for the hover and the Excel numbers sheet (Jay, 2026-12-13).
        _counts = {'White (%)': white, 'Hispanic (%)': hispanic, 'Black (%)': black, 'Asian (%)': asian,
                   'Native American (%)': native_american, 'Hawaiian/Pacific Islander (%)': hopi,
                   'Multi-Racial (non-Hispanic and two or more races) (%)': multi_racial}
        lender_row.update({'_n:' + k: _counts[k] for k in included_races})
        lender_data.append(lender_row)
    
    # Sort by total loans descending
    lender_data.sort(key=lambda x: int(x['Total Loans'].replace(',', '')), reverse=True)
    
    return pd.DataFrame(lender_data)


