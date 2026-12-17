"""Shared check for the housing tables: is a Census period present for every area?"""
from typing import Any, Dict, List, Optional


def period_rows(housing_data: Dict[str, Dict[str, Any]], geoids: List[str],
                period_key: str) -> Optional[List[Dict[str, Any]]]:
    """The period's figures for each selected area, or None if any area has none.

    Adding up only some of the areas would understate the total, so a period that
    one area lacks (Connecticut planning regions have no 2006 to 2010 figures) is
    empty for the whole table instead of a partial sum. Areas with no housing data
    at all are skipped, as before.
    """
    rows = []
    for geoid in geoids:
        if geoid not in housing_data:
            continue
        county_periods = housing_data[geoid].get('time_periods', {})
        if period_key not in county_periods:
            return None
        rows.append(county_periods[period_key])
    return rows or None
