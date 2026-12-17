"""Income tracts section tables (and tract population helper)."""
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from justdata.shared.reporting import loan_counts as LC
import numpy as np
import requests

from justdata.apps.lendsight.report_builder.sections.income_indicators import (
    calculate_minority_quartiles,
    classify_tract_minority_quartile,
    full_tract_geoid,
    loan_tract_key,
    tract_universe_entries,
)
from justdata.apps.lendsight.report_builder.sections.tract_universe import (  # noqa: F401 (re-exported)
    _county_codes,
    get_tract_population_data_for_counties,
)
from justdata.shared.utils.no_data import NO_DATA, fmt_pp_change, fmt_share

logger = logging.getLogger(__name__)

def create_income_neighborhood_tracts_table(df: pd.DataFrame, years: List[int], 
                                            hud_data: Dict[str, Dict[str, float]] = None,
                                            census_data: Dict = None) -> pd.DataFrame:
    """
    Create Table 2: Lending to Census Tracts.
    
    Shows:
    - Low to Moderate Income Census Tracts (aggregate)
    - Low Income Census Tracts
    - Moderate Income Census Tracts
    - Middle Income Census Tracts
    - Upper Income Census Tracts
    - Majority Minority Census Tracts (aggregate)
    - Low Minority Census Tracts (bottom quartile)
    - Moderate Minority Census Tracts (2nd quartile)
    - Middle Minority Census Tracts (3rd quartile)
    - High Minority Census Tracts (top quartile)
    
    Args:
        df: DataFrame with loan data
        years: List of years
        hud_data: Dictionary mapping GEOID5 to HUD income distribution data
        census_data: Dictionary with census demographic data for population shares
    """
    # Check required columns
    required_cols = ['total_originations', 'lmict_originations', 'low_income_tract_originations',
                     'moderate_income_tract_originations', 'middle_income_tract_originations',
                     'upper_income_tract_originations', 'mmct_originations', 
                     'tract_minority_population_percent', 'tract_code']
    missing_cols = [col for col in required_cols if col not in df.columns]
    if missing_cols:
        print(f"Warning: Missing columns for income/neighborhood tracts table: {missing_cols}")
        return pd.DataFrame()
    
    # Calculate minority quartiles
    quartiles = calculate_minority_quartiles(df)
    
    # Classify each row's tract into a quartile
    df['minority_quartile'] = df['tract_minority_population_percent'].apply(
        lambda x: classify_tract_minority_quartile(x, quartiles)
    )
    
    # Aggregate by year
    yearly_data = []
    for year in sorted(years):
        year_df = df[df['year'] == year].copy()
        if year_df.empty:
            # No rows at all: the whole year is no data, an em dash, never 0
            # (no-data decision, 2026-11-17).
            continue
        
        # Income tract categories
        total = int(year_df['total_originations'].sum())
        lmict = int(year_df['lmict_originations'].sum())
        low_tract = int(year_df['low_income_tract_originations'].sum())
        moderate_tract = int(year_df['moderate_income_tract_originations'].sum())
        middle_tract = int(year_df['middle_income_tract_originations'].sum())
        upper_tract = int(year_df['upper_income_tract_originations'].sum())
        mmct = int(year_df['mmct_originations'].sum())
        
        # Minority quartile categories
        low_minority = int(year_df[year_df['minority_quartile'] == 'low']['total_originations'].sum())
        moderate_minority = int(year_df[year_df['minority_quartile'] == 'moderate']['total_originations'].sum())
        middle_minority = int(year_df[year_df['minority_quartile'] == 'middle']['total_originations'].sum())
        high_minority = int(year_df[year_df['minority_quartile'] == 'high']['total_originations'].sum())
        
        yearly_data.append({
            'year': year,
            'total': total,
            'lmict': lmict,
            'low_tract': low_tract,
            'moderate_tract': moderate_tract,
            'middle_tract': middle_tract,
            'upper_tract': upper_tract,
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
    
    # Add change column
    if len(years) >= 2:
        time_span = f"{min(years)}-{max(years)}"
        result_data['Change'] = []
    
    # Format quartile ranges for labels
    q25_str = f"{quartiles['q25']:.1f}%"
    q50_str = f"{quartiles['q50']:.1f}%"
    q75_str = f"{quartiles['q75']:.1f}%"
    
    # Define metrics in order
    metrics = [
        ('lmict', 'Low to Moderate Income Census Tracts', None),
        ('low_tract', 'Low Income Census Tracts', None),
        ('moderate_tract', 'Moderate Income Census Tracts', None),
        ('middle_tract', 'Middle Income Census Tracts', None),
        ('upper_tract', 'Upper Income Census Tracts', None),
        ('mmct', 'Majority Minority Census Tracts', None),
        ('low_minority', f'Low Minority Census Tracts (0-{q25_str})', None),
        ('moderate_minority', f'Moderate Minority Census Tracts ({q25_str}-{q50_str})', None),
        ('middle_minority', f'Middle Minority Census Tracts ({q50_str}-{q75_str})', None),
        ('high_minority', f'High Minority Census Tracts ({q75_str}-100%)', None),
    ]
    
    # Calculate for each metric
    for metric_key, metric_label, _ in metrics:
        result_data['Metric'].append(metric_label)
        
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
            else:
                result_data[str(year)].append(NO_DATA)
                metric_changes.append((None, None))
        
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
    
    return result


def create_income_tracts_table(df: pd.DataFrame, years: List[int],
                                hud_data: Dict[str, Dict[str, float]] = None,
                                census_data: Dict = None) -> pd.DataFrame:
    """
    Create Table 2: Lending to Census Tracts by Income Level.

    Shows:
    - Low to Moderate Income Census Tracts (aggregate)
    - Low Income Census Tracts
    - Moderate Income Census Tracts
    - Middle Income Census Tracts
    - Upper Income Census Tracts

    Population Share column is the share of the area's population living in tracts of each income band
    (FFIEC tract populations; tracts without a population figure are left out).

    Args:
        df: DataFrame with loan data (must include tract_code and tract_to_msa_income_percentage columns)
        years: List of years
        hud_data: Dictionary mapping GEOID5 to HUD income distribution data (not used for Population Share)
        census_data: Dictionary with census demographic data (not used for Population Share)
    """
    # Check required columns
    required_cols = ['total_originations', 'lmict_originations', 'low_income_tract_originations',
                     'moderate_income_tract_originations', 'middle_income_tract_originations',
                     'upper_income_tract_originations', 'geoid5']
    missing_cols = [col for col in required_cols if col not in df.columns]
    if missing_cols:
        print(f"Warning: Missing columns for income tracts table: {missing_cols}")
        return pd.DataFrame()
    
    # Aggregate by year
    yearly_data = []
    for year in sorted(years):
        year_df = df[df['year'] == year].copy()
        if year_df.empty:
            # No rows at all: the whole year is no data, an em dash, never 0
            # (no-data decision, 2026-11-17).
            continue
        
        # Income tract categories
        total = int(year_df['total_originations'].sum())
        lmict = int(year_df['lmict_originations'].sum())
        low_tract = int(year_df['low_income_tract_originations'].sum())
        moderate_tract = int(year_df['moderate_income_tract_originations'].sum())
        middle_tract = int(year_df['middle_income_tract_originations'].sum())
        upper_tract = int(year_df['upper_income_tract_originations'].sum())
        
        yearly_data.append({
            'year': year,
            'total': total,
            'lmict': lmict,
            'low_tract': low_tract,
            'moderate_tract': moderate_tract,
            'middle_tract': middle_tract,
            'upper_tract': upper_tract
        })
    
    # Build result table
    result_data = {'Metric': []}
    
    # Add year columns
    for year in sorted(years):
        result_data[str(year)] = []
    
    # Population Share: the share of the area's PEOPLE living in tracts of each
    # income band, from FFIEC tract populations (shared.census). A tract without a
    # population figure is not counted; there is no fallback to counting tracts
    # (Jay, 2026-12-04). Before this, the column was the share of tracts.
    tract_income_shares = tract_income_population_shares(df, get_tract_population_data_for_counties(df))

    # Population Share column, always shown: a dash when no tract has a population figure.
    result_data['Population Share (%)'] = []
    
    # Add change column
    if len(years) >= 2:
        time_span = f"{min(years)}-{max(years)}"
        result_data['Change'] = []
    
    # Check if low income tracts exist
    # Use multiple checks: tract income share, loan data, or tract classification
    has_low_income_tracts = False

    # First check: If tract income shares show > 0, tracts definitely exist
    if tract_income_shares and tract_income_shares.get('low', 0) > 0:
        has_low_income_tracts = True
        print(f"  [DEBUG] Low income tracts detected via tract income share: {tract_income_shares.get('low', 0):.1f}%")
    # Second check: If there are any loans to low-income tracts in any year
    elif any(d['low_tract'] > 0 for d in yearly_data):
        has_low_income_tracts = True
        print(f"  [DEBUG] Low income tracts detected via loan data")
    # Third check: If tract classification data shows tracts with <= 50% MSA income
    elif 'tract_code' in df.columns and 'tract_to_msa_income_percentage' in df.columns:
        unique_tracts = df[['tract_code', 'tract_to_msa_income_percentage']].drop_duplicates()
        has_low_income_tracts = len(unique_tracts[unique_tracts['tract_to_msa_income_percentage'] <= 50]) > 0
        if has_low_income_tracts:
            print(f"  [DEBUG] Low income tracts detected via tract classification")

    if not has_low_income_tracts:
        print(f"  [DEBUG] No low income tracts detected - will add asterisk")

    # Define metrics in order
    # Note: For 'lmict', we'll calculate it as low_tract + moderate_tract to ensure mathematical consistency
    metrics = [
        ('lmict', 'Low to Moderate Income Census Tracts', tract_income_shares.get('lmict'), False, True),  # True = calculate as low + moderate
        ('low_tract', 'Low Income Census Tracts', tract_income_shares.get('low'), not has_low_income_tracts, False),
        ('moderate_tract', 'Moderate Income Census Tracts', tract_income_shares.get('moderate'), False, False),
        ('middle_tract', 'Middle Income Census Tracts', tract_income_shares.get('middle'), False, False),
        ('upper_tract', 'Upper Income Census Tracts', tract_income_shares.get('upper'), False, False),
    ]
    
    _cnt = {}
    # Calculate for each metric
    for metric_key, metric_label, pop_share, needs_asterisk, is_calculated in metrics:
        # Add asterisk if this category doesn't exist
        display_label = metric_label + ('*' if needs_asterisk else '')
        result_data['Metric'].append(display_label)
        
        # Calculate for each year
        metric_changes = []
        for year in sorted(years):
            year_data = next((d for d in yearly_data if d['year'] == year), None)
            if year_data:
                # For LMICT, calculate as Low + Moderate to ensure math is correct
                if is_calculated and metric_key == 'lmict':
                    count = year_data['low_tract'] + year_data['moderate_tract']
                else:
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


def income_band(pct) -> Optional[str]:
    """FFIEC tract income band from tract income as a percent of area median."""
    try:
        p = float(pct)
    except (TypeError, ValueError):
        return None
    if p != p:  # NaN
        return None
    if p <= 0:  # HMDA reports 0 for a tract with no income data; that is not 'low'
        return None
    if p <= 50:
        return 'low'
    if p <= 80:
        return 'moderate'
    if p <= 120:
        return 'middle'
    return 'upper'


_LEVEL_BAND = {1: 'low', 2: 'moderate', 3: 'middle', 4: 'upper'}


def population_shares(tract_pop_data: Dict[str, Dict[str, Any]], categories_of, categories: List[str]) -> Dict[str, float]:
    """Share of the area's population living in tracts of each category.

    Every populated tract of the area counts (tract_pop_data is the whole area, from
    get_tract_population_data_for_counties), whether or not it has loans.
    `categories_of(geoid, entry)` returns the categories a tract belongs to, or None
    to leave the tract out. A tract without a population figure is not counted at
    all: there is no fallback to counting tracts (Jay, 2026-12-04). Returns {}
    when no tract has a population figure, so the column shows a dash.
    """
    totals = {c: 0.0 for c in categories}
    total = 0.0
    for geoid, entry in tract_universe_entries(tract_pop_data):
        pop = entry.get('total_population')
        if not pop or pop <= 0:
            continue
        cats = categories_of(geoid, entry)
        if cats is None:
            continue
        total += pop
        for c in cats:
            if c in totals:
                totals[c] += pop
    if total <= 0:
        return {}
    return {c: v / total * 100 for c, v in totals.items()}


def _loan_values(df: pd.DataFrame, column: str) -> Dict[str, Any]:
    """{full tract GEOID: value} from the loan rows, a fallback for tracts whose
    FFIEC record lacks the value."""
    cols = [c for c in ('tract_code', 'geoid5', 'state_fips', 'county_fips', column) if c in df.columns]
    if 'tract_code' not in cols or column not in cols:
        return {}
    # Loan rows of the latest year share the census vintage of the FFIEC tract
    # file the universe reads; older years can use other tract boundaries.
    if 'year' in df.columns and df['year'].notna().any():
        df = df[df['year'] == df['year'].max()]
    out = {}
    for row in df[cols].drop_duplicates().itertuples(index=False):
        key = loan_tract_key(row)
        if key:
            out.setdefault(key, getattr(row, column))
    return out


def tract_income_population_shares(df: pd.DataFrame, tract_pop_data: Dict[str, Dict[str, Any]]) -> Dict[str, float]:
    """Population share by tract income band (low, moderate, lmict, middle, upper),
    over every populated tract of the area. The band is the FFIEC income level on
    the tract's own record; the loan rows' tract income percentage is used only for
    a tract whose record has no level."""
    from_loans = _loan_values(df, 'tract_to_msa_income_percentage')

    def cats(geoid, entry):
        band = _LEVEL_BAND.get(entry.get('income_level')) or income_band(from_loans.get(geoid))
        if band is None:
            return None
        return [band, 'lmict'] if band in ('low', 'moderate') else [band]

    return population_shares(tract_pop_data, cats, ['low', 'moderate', 'lmict', 'middle', 'upper'])


def minority_population_shares(df: pd.DataFrame, tract_pop_data: Dict[str, Dict[str, Any]],
                               quartiles: Dict[str, float]) -> Dict[str, float]:
    """Population share by minority quartile, plus majority-minority tracts (mmct),
    over every populated tract of the area. A tract's minority share is the one on
    its FFIEC record (the loan rows' value only when the record has none); the
    quartile comes from the area's cutoffs."""
    from_loans = _loan_values(df, 'tract_minority_population_percent')

    def cats(geoid, entry):
        pct = entry.get('minority_percentage')
        if pct is None or pct != pct:
            pct = from_loans.get(geoid)
        try:
            pct = float(pct)
        except (TypeError, ValueError):
            return None
        if pct != pct:
            return None
        out = [classify_tract_minority_quartile(pct, quartiles)]
        if pct >= 50:
            out.append('mmct')
        return out

    return population_shares(tract_pop_data, cats, ['mmct', 'low', 'moderate', 'middle', 'high'])
