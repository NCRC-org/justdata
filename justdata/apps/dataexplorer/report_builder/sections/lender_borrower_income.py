"""Lender borrower income section table."""
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


def create_lender_borrower_income_table(df: pd.DataFrame, years: List[int], hud_data: Dict = None) -> pd.DataFrame:
    """
    Create loans by borrower income table with lenders as rows.
    
    Structure: Rows = Lenders, Columns = Income category percentages (Low/Mod/Middle/Upper)
    """
    if df.empty or 'lender_name' not in df.columns:
        return pd.DataFrame()
    
    required_cols = ['lender_name', 'total_originations', 'lmib_originations', 
                     'low_income_borrower_originations', 'moderate_income_borrower_originations',
                     'middle_income_borrower_originations', 'upper_income_borrower_originations']
    
    if not all(col in df.columns for col in required_cols):
        return pd.DataFrame()
    
    lender_data = []
    # One pass over the data (groupby), not one filter per lender: the Excel
    # export runs these over every lender in the area (2026-12-03).
    for lender_name, lender_df in df.groupby('lender_name', sort=False):
        
        total = int(lender_df['total_originations'].sum())
        lmib = int(lender_df['lmib_originations'].sum())
        low = int(lender_df['low_income_borrower_originations'].sum())
        moderate = int(lender_df['moderate_income_borrower_originations'].sum())
        middle = int(lender_df['middle_income_borrower_originations'].sum())
        upper = int(lender_df['upper_income_borrower_originations'].sum())
        
        # Shares are of loans that reported income above zero and fall in an income group
        # (income_switch.py). Rows without the reported-income columns use total loans.
        if 'income_base_originations' in lender_df.columns:
            denominator = int(pd.to_numeric(lender_df['income_base_originations'], errors='coerce').fillna(0).sum())
        else:
            denominator = total

        def share(count):
            return f"{count / denominator * 100:.1f}" if denominator > 0 else ''
        
        # Low & Mod (LMI) should equal Low + Moderate
        # Calculate it as the sum to ensure mathematical consistency
        lmib_calculated = low + moderate
        
        # Log if there's a discrepancy (for debugging)
        if abs(lmib_calculated - lmib) > 1:  # Allow 1 loan difference for rounding
            logger.warning(f"Lender {lender_name}: LMI calculation mismatch - SQL lmib={lmib}, calculated (Low+Mod)={lmib_calculated}. Using calculated value.")
        
        # Get lender type if available
        # One type per LEI, from canonicalize_lenders(); shown as Bank or Affiliate,
        # Credit Union or Mortgage Company (lender_identity.py).
        from justdata.apps.dataexplorer.report_builder.lender_identity import display_lender_type
        lender_type = display_lender_type(lender_df)
        
        # Use calculated value (Low + Mod) for Low & Mod to ensure math is correct
        lender_data.append({
            'Lender': lender_name,
            'Total Loans': f"{total:,}",
            'Lender Type': lender_type,
            'Low to Moderate Income Borrowers (%) (≤80% of AMFI)': share(lmib_calculated),
            'Low Income Borrowers (%) (≤50% of AMFI)': share(low),
            'Moderate Income Borrowers (%) (>50% and ≤80% of AMFI)': share(moderate),
            'Middle Income Borrowers (%) (>80% and ≤120% of AMFI)': share(middle),
            'Upper Income Borrowers (%) (>120% of AMFI)': share(upper),
            # Loans left out of the shares above, as a share of all the lender's loans (income
            # not reported, or no income group). Without the reported-income columns: loans in
            # no band, as before.
            'Income Not Reported (%)': (f"{max(total - denominator, 0) / total * 100:.1f}" if total > 0 else '')
            if 'income_base_originations' in lender_df.columns else
            (f"{max(total - low - moderate - middle - upper, 0) / total * 100:.1f}" if total > 0 else ''),
            '_income_base': denominator  # loans in the income shares, for the page's small-number rule
        })
        # The loan count behind each share, in hidden _n: columns, for the hover and the Excel numbers sheet (Jay, 2026-12-13).
        lender_data[-1].update({
            '_n:Low to Moderate Income Borrowers (%) (≤80% of AMFI)': lmib_calculated,
            '_n:Low Income Borrowers (%) (≤50% of AMFI)': low,
            '_n:Moderate Income Borrowers (%) (>50% and ≤80% of AMFI)': moderate,
            '_n:Middle Income Borrowers (%) (>80% and ≤120% of AMFI)': middle,
            '_n:Upper Income Borrowers (%) (>120% of AMFI)': upper,
        })
    
    lender_data.sort(key=lambda x: int(x['Total Loans'].replace(',', '')), reverse=True)
    
    return pd.DataFrame(lender_data)


