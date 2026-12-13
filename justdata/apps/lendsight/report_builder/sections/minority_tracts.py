"""Minority tracts section table."""
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from justdata.shared.reporting import loan_counts as LC
import numpy as np

from justdata.apps.lendsight.report_builder.sections.income_indicators import (
    calculate_minority_quartiles,
    classify_tract_minority_quartile,
)
from justdata.shared.utils.no_data import NO_DATA, fmt_pp_change, fmt_share
from justdata.apps.lendsight.report_builder.sections.income_tracts import (
    get_tract_population_data_for_counties,
    minority_population_shares,
)

def create_minority_tracts_table(df: pd.DataFrame, years: List[int],
                                  census_data: Dict = None,
                                  quartiles: Optional[Dict[str, float]] = None) -> pd.DataFrame:
    """
    Create Table 3: Lending to Census Tracts by Minority Population.
    
    Shows:
    - Majority Minority Census Tracts (aggregate)
    - Low Minority Census Tracts (bottom quartile)
    - Moderate Minority Census Tracts (2nd quartile)
    - Middle Minority Census Tracts (3rd quartile)
    - High Minority Census Tracts (top quartile)
    
    Args:
        df: DataFrame with loan data
        years: List of years
        census_data: Dictionary with census demographic data for population shares
        quartiles: Optional quartile cutoffs to use instead of computing them from df.
            DataExplorer's Excel download passes the web page's cutoffs so its extra
            years are banded the same way as the years on the page. Left out (None),
            the cutoffs are computed from df exactly as before.
    """
    # Check required columns
    required_cols = ['total_originations', 'mmct_originations', 
                     'tract_minority_population_percent', 'tract_code']
    missing_cols = [col for col in required_cols if col not in df.columns]
    if missing_cols:
        print(f"Warning: Missing columns for minority tracts table: {missing_cols}")
        return pd.DataFrame()
    
    # Every populated tract of the area (the CBSA for LendSight), from the FFIEC tract file.
    tract_pop_data = get_tract_population_data_for_counties(df)

    # Minority quartiles: percentiles across ALL the area's tracts, loans or not
    # (unless the caller fixed them). Falls back to the tracts in df only if the
    # tract lookup returned nothing.
    if quartiles is None:
        quartiles = calculate_minority_quartiles(df, tract_pop_data)
    
    # Classify each row's tract into a quartile
    df['minority_quartile'] = df['tract_minority_population_percent'].apply(
        lambda x: classify_tract_minority_quartile(x, quartiles)
    )
    
    # Population Share: the share of the area's PEOPLE in each quartile, from FFIEC
    # tract populations (shared.census), over every populated tract of the area
    # whether or not it has loans, keyed on the full 11-digit tract GEOID. A tract
    # without a population figure is not counted; there is no fallback to counting
    # tracts (Jay, 2026-12-04).
    quartile_shares = minority_population_shares(df, tract_pop_data, quartiles)

    # Aggregate by year
    yearly_data = []
    for year in sorted(years):
        year_df = df[df['year'] == year].copy()
        if year_df.empty:
            # No rows at all: the whole year is no data, an em dash, never 0
            # (no-data decision, 2026-11-17).
            continue
        
        total = int(year_df['total_originations'].sum())
        mmct = int(year_df['mmct_originations'].sum())
        
        # Minority quartile categories
        low_minority = int(year_df[year_df['minority_quartile'] == 'low']['total_originations'].sum())
        moderate_minority = int(year_df[year_df['minority_quartile'] == 'moderate']['total_originations'].sum())
        middle_minority = int(year_df[year_df['minority_quartile'] == 'middle']['total_originations'].sum())
        high_minority = int(year_df[year_df['minority_quartile'] == 'high']['total_originations'].sum())
        
        yearly_data.append({
            'year': year,
            'total': total,
            'mmct': mmct,
            'low_minority': low_minority,
            'moderate_minority': moderate_minority,
            'middle_minority': middle_minority,
            'high_minority': high_minority
        })
    
    # Build result table
    result_data = {'Metric': []}
    
    # Add year columns
    for year in sorted(years):
        result_data[str(year)] = []
    
    # Population Share column, always shown: a dash when no tract has a population figure.
    result_data['Population Share (%)'] = []
    
    # Add change column
    if len(years) >= 2:
        time_span = f"{min(years)}-{max(years)}"
        result_data['Change'] = []
    
    # Format quartile ranges for labels
    q25_str = f"{quartiles['q25']:.1f}%"
    q50_str = f"{quartiles['q50']:.1f}%"
    q75_str = f"{quartiles['q75']:.1f}%"
    
    # Check if majority minority tracts exist (if mmct count is 0 and no tracts have >= 50% minority)
    has_mmct_tracts = False
    if 'tract_code' in df.columns and 'tract_minority_population_percent' in df.columns:
        unique_tracts = df[['tract_code', 'tract_minority_population_percent']].drop_duplicates()
        has_mmct_tracts = len(unique_tracts[unique_tracts['tract_minority_population_percent'] >= 50]) > 0
    if not has_mmct_tracts and quartile_shares.get('mmct'):
        has_mmct_tracts = True  # the area has majority-minority tracts, even with no loans in them
    
    # Define metrics in order
    metrics = [
        ('mmct', 'Majority Minority Census Tracts', quartile_shares.get('mmct'), not has_mmct_tracts),
        ('low_minority', f'Low Minority Census Tracts (0-{q25_str})', quartile_shares.get('low'), False),
        ('moderate_minority', f'Moderate Minority Census Tracts ({q25_str}-{q50_str})', quartile_shares.get('moderate'), False),
        ('middle_minority', f'Middle Minority Census Tracts ({q50_str}-{q75_str})', quartile_shares.get('middle'), False),
        ('high_minority', f'High Minority Census Tracts ({q75_str}-100%)', quartile_shares.get('high'), False),
    ]
    
    _cnt = {}
    # Calculate for each metric
    for metric_key, metric_label, pop_share, needs_asterisk in metrics:
        # Add asterisk if this category doesn't exist
        display_label = metric_label + ('*' if needs_asterisk else '')
        result_data['Metric'].append(display_label)
        
        # Calculate for each year
        metric_changes = []
        for year in sorted(years):
            year_data = next((d for d in yearly_data if d['year'] == year), None)
            if year_data:
                count = year_data[metric_key]
                total = year_data['total']
                # Show percentage of loans
                pct = (count / total * 100) if total > 0 else None
                result_data[str(year)].append(fmt_share(pct))
                metric_changes.append((count, pct))
                _cnt.setdefault(display_label, {})[year] = count
            else:
                result_data[str(year)].append(NO_DATA)
                metric_changes.append((None, None))
        
        # Add Population Share column
        result_data['Population Share (%)'].append(f"{pop_share:.1f}%" if pop_share is not None else NO_DATA)
        
        # Calculate percentage change
        if len(years) >= 2 and len(metric_changes) >= 2:
            first_count, first_pct = metric_changes[0]
            last_count, last_pct = metric_changes[-1]
            change_str = fmt_pp_change(first_pct, last_pct)
            result_data['Change'].append(change_str)
        else:
            if len(years) >= 2:
                result_data['Change'].append(NO_DATA)
    
    # Add "Total Loans" row as the first row (before all other metrics)
    total_loans_row = {'Metric': 'Total Loans'}
    for year in sorted(years):
        year_data = next((d for d in yearly_data if d['year'] == year), None)
        if year_data:
            total_loans_row[str(year)] = f"{year_data['total']:,}"
        else:
            total_loans_row[str(year)] = NO_DATA
    
    # Add Population Share column for Total Loans (empty)
    total_loans_row['Population Share (%)'] = ""
    
    # Add Change column for Total Loans (percentage change from first to last year)
    if len(years) >= 2:
        first_year_data = next((d for d in yearly_data if d['year'] == min(years)), None)
        last_year_data = next((d for d in yearly_data if d['year'] == max(years)), None)
        if first_year_data and last_year_data:
            first_total = first_year_data['total']
            last_total = last_year_data['total']
            if first_total > 0:
                pct_change = ((last_total - first_total) / first_total) * 100
                if pct_change > 0:
                    total_loans_row['Change'] = f"+{pct_change:.1f}%"
                elif pct_change < 0:
                    total_loans_row['Change'] = f"{pct_change:.1f}%"
                else:
                    total_loans_row['Change'] = "0.0%"
            else:
                total_loans_row['Change'] = NO_DATA
        else:
            total_loans_row['Change'] = NO_DATA
    
    # Insert Total Loans row at the beginning
    result = pd.DataFrame(result_data)
    total_loans_df = pd.DataFrame([total_loans_row])
    result = pd.concat([total_loans_df, result], ignore_index=True)
    LC.attach(result, LC.rows(years, {y: next((d['total'] for d in yearly_data if d['year'] == y), None) for y in years}, list(_cnt.items())))
    
    return result


