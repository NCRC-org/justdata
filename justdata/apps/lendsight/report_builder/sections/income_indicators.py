"""Income/neighborhood indicators (legacy table + minority quartile helpers)."""
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import numpy as np
from justdata.shared.utils.no_data import NO_DATA, fmt_pct_change, fmt_pp_change, fmt_share
from justdata.apps.lendsight.report_builder.income_base import income_base

def create_income_neighborhood_indicators_table(df: pd.DataFrame, years: List[int]) -> pd.DataFrame:
    """
    Create income and neighborhood indicators table.
    
    Shows:
    - Number of loans overall (total originations)
    - Low to Moderate Income Census Tract (LMICT) originations
    - Low to Moderate Income Borrower (LMIB) originations
    - Majority Minority Census Tract (MMCT) originations
    
    Table structure:
    - Far left: Metric column
    - Middle: Column for each year showing "Number (Percent%)"
    - Far right: Change column showing increase/decrease over entire span
    """
    # Check if we have the required columns
    required_columns = ['total_originations', 'lmict_originations', 'lmib_originations', 'mmct_originations']
    if not all(col in df.columns for col in required_columns):
        return pd.DataFrame()
    
    # Aggregate by year
    yearly_data = []
    for year in sorted(years):
        year_df = df[df['year'] == year].copy()
        if year_df.empty:
            # No rows at all: the whole year is no data, an em dash, never 0
            # (no-data decision, 2026-11-17).
            continue
        
        # Sum originations
        total = int(year_df['total_originations'].sum())
        lmict = int(year_df['lmict_originations'].sum())
        lmib = int(year_df['lmib_originations'].sum())
        # LMI borrower share over loans with reported income (2026-12-07).
        base = income_base(year_df)
        mmct = int(year_df['mmct_originations'].sum())
        
        yearly_data.append({
            'year': year,
            'total': total,
            'lmict': lmict,
            'lmib': lmib,
            'base': base,
            'mmct': mmct
        })
    
    # Build result table
    result_data = {'Metric': []}
    
    # Add year columns
    for year in sorted(years):
        result_data[str(year)] = []
    
    # Add change column
    if len(years) >= 2:
        first_year = str(min(years))
        last_year = str(max(years))
        time_span = f"{min(years)}-{max(years)}"
        result_data[f'Change Over Time ({time_span})'] = []
    
    # Define metrics in order
    metrics = [
        ('total', 'Loans'),
        ('lmict', 'Low to Moderate Income Census Tract'),
        ('lmib', 'Low to Moderate Income Borrower'),
        ('mmct', 'Majority Minority Census Tract')
    ]
    
    # Calculate for each metric
    for metric_key, metric_label in metrics:
        result_data['Metric'].append(metric_label)
        
        # Calculate for each year
        metric_changes = []
        for year in sorted(years):
            year_data = next((d for d in yearly_data if d['year'] == year), None)
            if year_data:
                count = year_data[metric_key]
                total = year_data['total']
                # For "Loans" row, show just the integer (no percentage)
                if metric_key == 'total':
                    result_data[str(year)].append(f"{count:,}")
                    metric_changes.append((count, 100.0))
                else:
                    # For other rows, show only percentage
                    if metric_key == 'lmib':
                        total = year_data['base']
                    pct = (count / total * 100) if total > 0 else None
                    result_data[str(year)].append(fmt_share(pct))
                    metric_changes.append((count, pct))
            else:
                if metric_key == 'total':
                    result_data[str(year)].append(NO_DATA)
                    metric_changes.append((None, None))
                else:
                    result_data[str(year)].append(NO_DATA)
                    metric_changes.append((None, None))
        
        # Calculate change from first to last year
        if len(years) >= 2 and len(metric_changes) >= 2:
            first_count, first_pct = metric_changes[0]
            last_count, last_pct = metric_changes[-1]
            
            # For "Loans" row, show percentage change from first to last year
            if metric_key == 'total':
                # No percent change on a zero or missing base
                change_str = fmt_pct_change(first_count, last_count)
            else:
                # For other rows, show only percentage point change
                change_str = fmt_pp_change(first_pct, last_pct)
            
            result_data[f'Change Over Time ({time_span})'].append(change_str)
        else:
            if len(years) >= 2:
                result_data[f'Change Over Time ({time_span})'].append(NO_DATA)
    
    result = pd.DataFrame(result_data)
    return result


def full_tract_geoid(tract_code, state_fips=None, county_fips=None) -> Optional[str]:
    """The 11-digit tract GEOID for a tract code from the loan data.

    HMDA's tract code is already the full 11-digit GEOID; older inputs carry the
    6-digit tract alone, which needs the state and county in front. Building a key
    by prefixing an 11-digit code made a 16-character key that matched nothing, so
    every LendSight report fell back to tract counts (found 2026-12-04).
    """
    if tract_code is None:
        return None
    s = str(tract_code).strip()
    if s.lower() in ('', 'nan', 'none', 'na'):
        return None
    if s.endswith('.0'):
        s = s[:-2]
    s = s.replace('.', '')
    if not s.isdigit():
        return None
    if len(s) == 11:
        return s
    if len(s) <= 6 and state_fips is not None and county_fips is not None:
        try:
            return f"{int(state_fips):02d}{int(county_fips):03d}{s.zfill(6)}"
        except (TypeError, ValueError):
            return None
    return None


def loan_tract_key(row) -> Optional[str]:
    """Full state + county + tract key of a loan row's tract. A six-digit tract code
    alone repeats from county to county, so it is never used as the key by itself."""
    code = getattr(row, 'tract_code', None)
    geoid5 = getattr(row, 'geoid5', None)
    state, county = getattr(row, 'state_fips', None), getattr(row, 'county_fips', None)
    if (state is None or county is None or state != state or county != county) and geoid5 is not None \
            and str(geoid5).strip().isdigit():
        g5 = str(geoid5).strip().zfill(5)
        state, county = g5[:2], g5[2:]
    return full_tract_geoid(code, state, county)


def tract_universe_entries(tract_universe: Dict[str, Dict[str, Any]]) -> List[Tuple[str, Dict[str, Any]]]:
    """(tract GEOID, values) once per tract. Connecticut tracts are keyed under both
    codings with one shared entry (ct_geography.with_both_codings), so the entry's
    own geoid, when it has one, is what is counted."""
    seen, out = set(), []
    for key, entry in (tract_universe or {}).items():
        ident = (entry or {}).get('geoid', key)
        if ident in seen:
            continue
        seen.add(ident)
        out.append((ident, entry or {}))
    return out


def calculate_minority_quartiles(df: pd.DataFrame,
                                 tract_universe: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, float]:
    """
    Minority population quartile cutoffs (25th, 50th and 75th percentiles).

    With `tract_universe` (every populated census tract of the area, keyed by tract
    GEOID, from get_tract_population_data_for_counties) the cutoffs are percentiles
    of the minority share across ALL those tracts, loans or not, as the published
    methods say. Without it, the cutoffs come from the tracts that appear in df
    (used where no area universe is available), keyed by the full state + county +
    tract GEOID so the same tract code in two counties stays two tracts.
    """
    zero = {'q25': 0.0, 'q50': 0.0, 'q75': 0.0}
    minority_pcts: List[float] = []
    if tract_universe:
        for _, entry in tract_universe_entries(tract_universe):
            pct = entry.get('minority_percentage')
            if pct is not None and pct == pct:
                minority_pcts.append(float(pct))
    if not minority_pcts and 'tract_minority_population_percent' in df.columns:
        cols = [c for c in ('tract_code', 'geoid5', 'state_fips', 'county_fips',
                            'tract_minority_population_percent') if c in df.columns]
        tracts = df.loc[df['tract_minority_population_percent'].notna(), cols].drop_duplicates()
        best = {}
        for row in tracts.itertuples(index=False):
            key = loan_tract_key(row) or str(getattr(row, 'tract_code', ''))
            best.setdefault(key, float(row.tract_minority_population_percent))
        minority_pcts = list(best.values())
    if not minority_pcts:
        return zero
    return {'q25': float(np.percentile(minority_pcts, 25)),
            'q50': float(np.percentile(minority_pcts, 50)),
            'q75': float(np.percentile(minority_pcts, 75))}


def classify_tract_minority_quartile(minority_pct: float, quartiles: Dict[str, float]) -> str:
    """
    Classify a tract's minority percentage into a quartile.
    
    Args:
        minority_pct: Minority population percentage for the tract
        quartiles: Dictionary with quartile thresholds
    
    Returns:
        Quartile label: 'low', 'moderate', 'middle', or 'high'
    """
    if pd.isna(minority_pct):
        return 'unknown'
    
    if minority_pct <= quartiles['q25']:
        return 'low'
    elif minority_pct <= quartiles['q50']:
        return 'moderate'
    elif minority_pct <= quartiles['q75']:
        return 'middle'
    else:
        return 'high'


