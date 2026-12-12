"""Area Report housing fetch, one county per task on a bounded thread pool.

fetch_acs_housing_data (queries.py) walks the counties one at a time and
pauses 0.3 s after every Census request, which made a 29-county metro take
minutes. This wrapper calls it once per county on a few threads, so the pauses
overlap, and rebuilds the same dictionary in the same order the single call
would have returned. What is fetched and how it is computed are unchanged.
"""
from typing import Any, Dict, List, Optional

from justdata.apps.dataexplorer.report_builder.queries import (
    add_median_brackets_for_counties, fetch_acs_housing_data)
from justdata.shared.utils.census_parallel import map_in_order


def fetch_acs_housing_data_parallel(geoids: List[str], api_key: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    if not geoids:
        return {}
    # Same state grouping and order as fetch_acs_housing_data uses.
    by_state: Dict[str, List[str]] = {}
    for geoid in geoids:
        if len(geoid) != 5:
            continue
        by_state.setdefault(geoid[:2], []).append(geoid)
    ordered = [g for gs in by_state.values() for g in gs]
    pieces = map_in_order(lambda g: fetch_acs_housing_data([g], api_key), ordered)
    result: Dict[str, Dict[str, Any]] = {}
    for piece in pieces:
        result.update(piece)
    # Each county above was fetched alone, which skips the bracket pass; run it once for
    # the whole area so it is batched by state (a failure inside it leaves items empty).
    add_median_brackets_for_counties(result, ordered, api_key)
    return result
