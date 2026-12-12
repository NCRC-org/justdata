"""Housing costs section table."""
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from justdata.apps.dataexplorer.report_builder.sections._coverage import period_rows

logger = logging.getLogger(__name__)


def _pooled_counts(county_data: Dict[str, Any], burdened_key: str, base_key: str,
                   pct_key: str, fallback_base: float):
    """(burdened households, households measured) for one county. Uses the Census counts
    when the county carries them. Older cached rows carry only the percentage, so it is
    turned back into counts with the county's owner or renter households as the base."""
    base = county_data.get(base_key)
    if base:
        return float(county_data.get(burdened_key) or 0), float(base)
    pct = county_data.get(pct_key) or 0
    if pct and fallback_base and fallback_base > 0:
        return pct / 100.0 * fallback_base, float(fallback_base)
    return 0.0, 0.0


def create_housing_costs_table(housing_data: Dict[str, Dict[str, Any]], geoids: List[str]) -> List[Dict[str, Any]]:
    """
    Create Table 4: Home value, owner costs, owner cost burden, rent, rental burden.
    
    Args:
        housing_data: Dictionary from fetch_acs_housing_data
        geoids: List of GEOID5 codes
    
    Returns:
        List of dictionaries with time period data
    """
    if not housing_data:
        return []
    
    # Aggregate data across all counties for each time period
    time_periods = ['acs_2006_2010', 'acs_2016_2020', 'acs_recent']
    result = []
    
    for period_key in time_periods:
        period_data = {
            'time_period': period_key,
            'year': None,
            # None means the Census Bureau has no figure here (for example medians for a
            # Connecticut planning region before 2022). The page shows a dash.
            'median_home_value': None,
            'median_owner_costs': None,
            'owner_cost_burden_pct': None,
            'median_rent': None,
            'rental_burden_pct': None,
            'median_household_income': None
        }
        rows = period_rows(housing_data, geoids, period_key)
        if not rows:
            result.append(period_data)
            continue
        # A median that any selected area lacks is left empty. A weighted median of only
        # some of the areas would describe a different place.
        has_none = {k: any(r.get(k, 0) is None for r in rows) for k in (
            'median_home_value', 'median_owner_costs', 'median_rent', 'median_household_income')}
        
        counties_with_data = 0
        # Use weighted medians - weight by number of households/units
        home_values_weighted = []  # (value, weight) tuples
        owner_costs_weighted = []
        # Burden rates are pooled, not medians: burdened households and the households
        # they are measured against are summed across counties, then divided.
        owner_burdened = owner_burden_base = 0.0
        rental_burdened = rental_burden_base = 0.0
        rents_weighted = []
        household_incomes_weighted = []  # Weight by total occupied units (households)
        
        for county_data in rows:
            if not period_data['year']:
                period_data['year'] = county_data.get('year', period_key)
            
            # Get weights (number of households/units)
            total_occupied = county_data.get('total_occupied_units', 0)  # Total households
            owner_occupied = county_data.get('owner_occupied_units', 0)
            renter_occupied = total_occupied - owner_occupied if total_occupied > 0 else 0
            
            # Collect values with weights for weighted median calculation
            if (county_data.get('median_home_value', 0) or 0) > 0 and owner_occupied > 0:
                home_values_weighted.append((county_data['median_home_value'], owner_occupied))
            if (county_data.get('median_owner_costs', 0) or 0) > 0 and owner_occupied > 0:
                owner_costs_weighted.append((county_data['median_owner_costs'], owner_occupied))
            ob, obase = _pooled_counts(county_data, 'owner_burdened_households', 'owner_burden_base',
                                       'owner_cost_burden_pct', owner_occupied)
            owner_burdened += ob
            owner_burden_base += obase
            if (county_data.get('median_rent', 0) or 0) > 0 and renter_occupied > 0:
                rents_weighted.append((county_data['median_rent'], renter_occupied))
            rb, rbase = _pooled_counts(county_data, 'renter_burdened_households', 'renter_burden_base',
                                       'rental_burden_pct', renter_occupied)
            rental_burdened += rb
            rental_burden_base += rbase
            if (county_data.get('median_household_income', 0) or 0) > 0 and total_occupied > 0:
                household_incomes_weighted.append((county_data['median_household_income'], total_occupied))
            
            counties_with_data += 1
        
        # Calculate weighted medians
        def weighted_median(values_weights):
            """Calculate weighted median from list of (value, weight) tuples."""
            if not values_weights:
                return None
            # Sort by value
            sorted_vw = sorted(values_weights, key=lambda x: x[0])
            total_weight = sum(w for _, w in sorted_vw)
            cumsum = 0
            target = total_weight / 2
            for value, weight in sorted_vw:
                cumsum += weight
                if cumsum >= target:
                    return value
            # Fallback to last value
            return sorted_vw[-1][0]
        
        if home_values_weighted and not has_none['median_home_value']:
            period_data['median_home_value'] = int(weighted_median(home_values_weighted))
        if owner_costs_weighted and not has_none['median_owner_costs']:
            period_data['median_owner_costs'] = int(weighted_median(owner_costs_weighted))
        if owner_burden_base > 0:
            period_data['owner_cost_burden_pct'] = owner_burdened / owner_burden_base * 100
        if rents_weighted and not has_none['median_rent']:
            period_data['median_rent'] = int(weighted_median(rents_weighted))
        if rental_burden_base > 0:
            period_data['rental_burden_pct'] = rental_burdened / rental_burden_base * 100
        if household_incomes_weighted and not has_none['median_household_income']:
            period_data['median_household_income'] = int(weighted_median(household_incomes_weighted))
        
        result.append(period_data)
    
    return result


