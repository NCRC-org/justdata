"""Top-lenders detailed section table."""
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import numpy as np

from justdata.apps.lendsight.report_builder.formatting import lender_key, lender_type_label
from justdata.apps.lendsight.report_builder.sections.demographics import peak_matched_year_share
from justdata.apps.lendsight.report_builder.income_base import MIN_INCOME_BASE, income_base
from justdata.shared.utils.no_data import NO_DATA

def create_top_lenders_detailed_table(df: pd.DataFrame, years: List[int]) -> pd.DataFrame:
    """
    Create detailed table showing top lenders by total loans in most recent year.
    
    For each lender, shows:
    - Lender Type (Bank or Affiliate, Mortgage Company, or Credit Union)
    - Total loans/applications (most recent year)
    - Share to each race/ethnic group (using same methodology as demographic overview)
    - Share to income and neighborhood indicators (LMIB, LMICT, MMCT)
    
    Lenders are sorted in descending order by total loans in the most recent year.
    All lenders are included; JavaScript handles showing/hiding rows beyond the first 10.
    """
    if not years:
        return pd.DataFrame()
    
    # Check required columns
    required_columns = ['lender_name', 'total_originations', 'hispanic_originations', 
                       'black_originations', 'white_originations', 'asian_originations',
                       'native_american_originations', 'hopi_originations', 'multi_racial_originations',
                       'lmib_originations', 'lmict_originations', 'mmct_originations',
                       'loans_with_demographic_data']
    
    missing_cols = [col for col in required_columns if col not in df.columns]
    if missing_cols:
        return pd.DataFrame()
    
    # FIRST: Calculate overall percentages across ALL YEARS (same logic as Section 1)
    # to determine which columns to include
    yearly_totals = []
    for year in sorted(years):
        year_df = df[df['year'] == year].copy()
        if not year_df.empty:
            total_originations = int(year_df['total_originations'].sum())
            hispanic = int(year_df['hispanic_originations'].sum())
            black = int(year_df['black_originations'].sum())
            white = int(year_df['white_originations'].sum())
            asian = int(year_df['asian_originations'].sum())
            native_american = int(year_df['native_american_originations'].sum())
            hopi = int(year_df['hopi_originations'].sum())
            multi_racial = int(year_df['multi_racial_originations'].sum()) if 'multi_racial_originations' in year_df.columns else 0
            
            if 'loans_with_demographic_data' in year_df.columns:
                loans_with_demographics = int(year_df['loans_with_demographic_data'].sum())
            else:
                loans_with_demographics = hispanic + black + white + asian + native_american + hopi
            
            yearly_totals.append({
                'year': year,
                'total_originations': total_originations,
                'hispanic': hispanic,
                'black': black,
                'white': white,
                'asian': asian,
                'native_american': native_american,
                'hopi': hopi,
                'multi_racial': multi_racial,
                'loans_with_demographics': loans_with_demographics
            })
    
    # Same rule as Section 1: a group is shown if it is at least 1% of that
    # year's loans with race and ethnicity data in any year (matched years).
    # The rule is the same for every group, Multi-Racial included.
    shown = {g: peak_matched_year_share(yearly_totals, g) >= 1.0
             for g in ['white', 'hispanic', 'black', 'asian', 'native_american', 'hopi', 'multi_racial']}
    include_white = shown['white']
    include_hispanic = shown['hispanic']
    include_black = shown['black']
    include_asian = shown['asian']
    include_native_american = shown['native_american']
    include_hopi = shown['hopi']
    include_multi_racial = shown['multi_racial']
    
    # NOW: Get most recent year data for the actual table
    latest_year = max(years)
    latest_year_df = df[df['year'] == latest_year].copy()
    
    if latest_year_df.empty:
        return pd.DataFrame()
    
    # Aggregate by lender (using latest year data only for the table)
    lender_data = []
    key = lender_key(latest_year_df)
    for _, lender_df in latest_year_df.groupby(key, sort=False):
        lender_name = lender_df['lender_name'].iloc[0]
        
        total = int(lender_df['total_originations'].sum())
        loans_with_demo = int(lender_df['loans_with_demographic_data'].sum()) if 'loans_with_demographic_data' in lender_df.columns else total
        
        # Get lender type (if available)
        lender_type = None
        if 'lender_type' in lender_df.columns:
            lender_types = lender_df['lender_type'].dropna().unique()
            if len(lender_types) > 0:
                lender_type = lender_types[0]  # Use the first non-null type
        
        # Race/ethnicity originations
        white = int(lender_df['white_originations'].sum())
        hispanic = int(lender_df['hispanic_originations'].sum())
        black = int(lender_df['black_originations'].sum())
        asian = int(lender_df['asian_originations'].sum())
        native_american = int(lender_df['native_american_originations'].sum())
        hopi = int(lender_df['hopi_originations'].sum())
        multi_racial = int(lender_df['multi_racial_originations'].sum()) if 'multi_racial_originations' in lender_df.columns else 0
        
        # Income and neighborhood indicators
        lmib = int(lender_df['lmib_originations'].sum())
        lmib_base = income_base(lender_df)
        lmict = int(lender_df['lmict_originations'].sum())
        mmct = int(lender_df['mmct_originations'].sum())
        
        lender_data.append({
            'lender_name': lender_name,
            'lender_type': lender_type,  # Include lender type
            'total_loans': total,
            'loans_with_demographic_data': loans_with_demo,
            'white': white,
            'hispanic': hispanic,
            'black': black,
            'asian': asian,
            'native_american': native_american,
            'hopi': hopi,
            'multi_racial': multi_racial,
            'lmib': lmib,
            'lmib_base': lmib_base,
            'lmict': lmict,
            'mmct': mmct
        })
    
    # Sort by total loans descending
    lender_data.sort(key=lambda x: x['total_loans'], reverse=True)
    
    # Return all lenders - JavaScript will handle showing/hiding rows beyond the first 10
    # This allows the table to work for communities with fewer than 10 lenders
    if not lender_data:
        return pd.DataFrame()
    
    # Build result table
    result_rows = []
    
    for lender in lender_data:
        lender_name = lender['lender_name']  # Already uppercase from clean_mortgage_data
        total = lender['total_loans']
        loans_with_demo = lender['loans_with_demographic_data']
        
        # Calculate percentages for race/ethnicity (denominator = loans with demographic data)
        # No loan with race data: no value (a dash), never 0%.
        denominator_demo = loans_with_demo
        
        # Lender type display label (Bank or Affiliate, Mortgage Company, Credit Union)
        mapped_lender_type = lender_type_label(lender['lender_type']) if lender['lender_type'] else ''
        
        # Calculate percentages for income/neighborhood (denominator = total loans)
        row_data = {
            'Lender Name': lender_name,  # Proper case from clean_mortgage_data
            'Lender Type': mapped_lender_type,
            'Total Loans': f"{total:,}"
        }
        
        # Race/ethnicity percentages - only include columns that are >= 1% overall
        # Order: White, Hispanic, Black, Asian, Native American, HoPI, Multi-Racial
        if include_white:
            white_pct = (lender['white'] / denominator_demo * 100) if denominator_demo > 0 else None
            row_data['White (%)'] = f"{white_pct:.1f}" if white_pct is not None else NO_DATA
        
        if include_hispanic:
            hispanic_pct = (lender['hispanic'] / denominator_demo * 100) if denominator_demo > 0 else None
            row_data['Hispanic (%)'] = f"{hispanic_pct:.1f}" if hispanic_pct is not None else NO_DATA
        
        if include_black:
            black_pct = (lender['black'] / denominator_demo * 100) if denominator_demo > 0 else None
            row_data['Black (%)'] = f"{black_pct:.1f}" if black_pct is not None else NO_DATA
        
        if include_asian:
            asian_pct = (lender['asian'] / denominator_demo * 100) if denominator_demo > 0 else None
            row_data['Asian (%)'] = f"{asian_pct:.1f}" if asian_pct is not None else NO_DATA
        
        if include_native_american:
            native_american_pct = (lender['native_american'] / denominator_demo * 100) if denominator_demo > 0 else None
            row_data['Native American (%)'] = f"{native_american_pct:.1f}" if native_american_pct is not None else NO_DATA
        
        if include_hopi:
            hopi_pct = (lender['hopi'] / denominator_demo * 100) if denominator_demo > 0 else None
            row_data['Hawaiian/Pacific Islander (%)'] = f"{hopi_pct:.1f}" if hopi_pct is not None else NO_DATA
        
        if include_multi_racial:
            multi_racial_pct = (lender['multi_racial'] / denominator_demo * 100) if denominator_demo > 0 else None
            row_data['Multi-Racial (%)'] = f"{multi_racial_pct:.1f}" if multi_racial_pct is not None else NO_DATA
        
        # Income and neighborhood indicator percentages (denominator = total loans)
        # Over the lender's loans with reported income (2026-12-07).
        lmib_pct = (lender['lmib'] / lender['lmib_base'] * 100) if lender['lmib_base'] > 0 else 0.0
        lmict_pct = (lender['lmict'] / total * 100) if total > 0 else 0.0
        mmct_pct = (lender['mmct'] / total * 100) if total > 0 else 0.0
        
        # No LMIB share on fewer than 30 loans with reported income: a lender
        # whose loans nearly all have no reported income would otherwise
        # show a share of a handful of loans (Gardner Financial, Bexar County,
        # 2025: 6 of 528) (2026-12-07).
        row_data['LMIB (%)'] = f"{lmib_pct:.1f}" if lender['lmib_base'] >= MIN_INCOME_BASE else NO_DATA
        row_data['LMICT (%)'] = f"{lmict_pct:.1f}"
        row_data['MMCT (%)'] = f"{mmct_pct:.1f}"
        
        # Note: "No Data (%)" column removed per user request

        # The loan count behind each share, in hidden fields, for the hover and the Excel block under the table
        # (Jay, 2026-12-13): the same loans the share is taken over.
        _counts = {'White (%)': lender['white'], 'Hispanic (%)': lender['hispanic'], 'Black (%)': lender['black'],
                   'Asian (%)': lender['asian'], 'Native American (%)': lender['native_american'],
                   'Hawaiian/Pacific Islander (%)': lender['hopi'], 'Multi-Racial (%)': lender['multi_racial'],
                   'LMIB (%)': lender['lmib'], 'LMICT (%)': lender['lmict'], 'MMCT (%)': lender['mmct']}
        row_data.update({'_n:' + k: v for k, v in _counts.items() if k in row_data})
        row_data['_race_base'] = loans_with_demo
        row_data['_income_base'] = lender['lmib_base']

        result_rows.append(row_data)
    
    result = pd.DataFrame(result_rows)
    return result


