"""Lender neighborhood demographics section table."""
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


def create_lender_neighborhood_demographics_table(df: pd.DataFrame, years: List[int], 
                                                  census_data: Dict = None,
                                                  quartiles: Optional[Dict[str, float]] = None) -> pd.DataFrame:
    """
    Create loans by neighborhood demographics table with lenders as rows.
    
    Structure: Rows = Lenders, Columns = Minority quartile percentages (Low/Mod/Middle/High, MMCT)
    """
    if df.empty or 'lender_name' not in df.columns:
        return pd.DataFrame()
    
    required_cols = ['lender_name', 'total_originations', 'mmct_originations',
                     'tract_minority_population_percent', 'tract_code']
    
    if not all(col in df.columns for col in required_cols):
        return pd.DataFrame()
    
    # Calculate minority quartiles (same as create_minority_tracts_table)
    from justdata.apps.lendsight.report_builder import calculate_minority_quartiles, classify_tract_minority_quartile
    
    # Use the area's tract bands when the caller passes them (Section 2's quartiles).
    # Computing them from the top lenders' loans alone gave Section 3 different
    # cutoffs from Section 2 for the same area.
    if not quartiles:
        quartiles = calculate_minority_quartiles(df)
    df = df.copy()
    df['minority_quartile'] = df['tract_minority_population_percent'].apply(
        lambda x: classify_tract_minority_quartile(x, quartiles)
    )
    
    lender_data = []
    # One pass over the data (groupby), not one filter per lender: the Excel
    # export runs these over every lender in the area (2026-12-03).
    for lender_name, lender_df in df.groupby('lender_name', sort=False):
        
        total = int(lender_df['total_originations'].sum())
        mmct = int(lender_df['mmct_originations'].sum())
        
        low_minority = int(lender_df[lender_df['minority_quartile'] == 'low']['total_originations'].sum())
        moderate_minority = int(lender_df[lender_df['minority_quartile'] == 'moderate']['total_originations'].sum())
        middle_minority = int(lender_df[lender_df['minority_quartile'] == 'middle']['total_originations'].sum())
        high_minority = int(lender_df[lender_df['minority_quartile'] == 'high']['total_originations'].sum())
        
        denominator = total if total > 0 else 1
        
        # Format quartile ranges
        q25_str = f"{quartiles['q25']:.1f}%"
        q50_str = f"{quartiles['q50']:.1f}%"
        q75_str = f"{quartiles['q75']:.1f}%"
        
        # Get lender type if available
        # One type per LEI, from canonicalize_lenders(); shown as Bank or Affiliate,
        # Credit Union or Mortgage Company (lender_identity.py).
        from justdata.apps.dataexplorer.report_builder.lender_identity import display_lender_type
        lender_type = display_lender_type(lender_df)
        
        # Order: Majority Minority first, then Low, Moderate, Middle, High Minority
        # Remove "Census Tracts" from column names (will be added as grouped header in frontend)
        lender_data.append({
            'Lender': lender_name,
            'Total Loans': f"{total:,}",
            'Lender Type': lender_type,
            'Majority Minority (%)': f"{(mmct / denominator * 100):.1f}",
            f'Low Minority (0-{q25_str}) (%)': f"{(low_minority / denominator * 100):.1f}",
            f'Moderate Minority ({q25_str}-{q50_str}) (%)': f"{(moderate_minority / denominator * 100):.1f}",
            f'Middle Minority ({q50_str}-{q75_str}) (%)': f"{(middle_minority / denominator * 100):.1f}",
            f'High Minority ({q75_str}-100%) (%)': f"{(high_minority / denominator * 100):.1f}"
        })
        # The loan count behind each share, in hidden _n: columns, for the hover and the Excel numbers sheet (Jay, 2026-12-13).
        lender_data[-1].update({
            '_n:Majority Minority (%)': mmct,
            f'_n:Low Minority (0-{q25_str}) (%)': low_minority,
            f'_n:Moderate Minority ({q25_str}-{q50_str}) (%)': moderate_minority,
            f'_n:Middle Minority ({q50_str}-{q75_str}) (%)': middle_minority,
            f'_n:High Minority ({q75_str}-100%) (%)': high_minority,
        })
    
    lender_data.sort(key=lambda x: int(x['Total Loans'].replace(',', '')), reverse=True)
    
    return pd.DataFrame(lender_data)

