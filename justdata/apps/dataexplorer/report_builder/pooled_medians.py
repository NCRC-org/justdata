"""Medians for a user-built area, calculated from the combined distribution.

A metro area's median is found from all of its households, not from county medians.
A partial metro area built from several counties is done the same way: the ACS bracket
counts (households by income, homes by value, rents, owner costs) are added across the
counties and the median is found by linear interpolation inside the bracket that holds
the middle household. This is the Census Bureau's own method for medians of a combined
geography. One county keeps its published Census median.

Bracket edges change between ACS releases. The edge lists below were checked against the
Census variable labels (api.census.gov/data/<year>/acs/acs5/groups/<table>.json) for
every year from 2010 to 2024. Income (B19001) never changed. Home value (B25075), gross
rent (B25063) and owner costs (B25094) changed once, with the 2015 release, so the
2006 to 2010 period uses the older lists and 2016 to 2020 and later use the newer ones.
"""
import math
from typing import Dict, List, Optional, Sequence, Tuple

# A bracket is (low, high). None for low means "less than"; None for high means "or more".
Bracket = Tuple[Optional[float], Optional[float]]

FIRST_YEAR_WITH_NEW_BRACKETS = 2015




def _from_lowers(first_upper: float, rest: Sequence[float]) -> List[Bracket]:
    """first_upper is the "less than" cap; rest are the lower bounds of the other brackets."""
    lows = [None, first_upper] + list(rest)
    out: List[Bracket] = []
    for i, low in enumerate(lows):
        high = lows[i + 1] if i + 1 < len(lows) else None
        out.append((low, high))
    return out


_INCOME = _from_lowers(10000, [15000, 20000, 25000, 30000, 35000, 40000, 45000, 50000, 60000,
                               75000, 100000, 125000, 150000, 200000])
_VALUE_OLD = _from_lowers(10000, [15000, 20000, 25000, 30000, 35000, 40000, 50000, 60000, 70000, 80000,
                                  90000, 100000, 125000, 150000, 175000, 200000, 250000, 300000,
                                  400000, 500000, 750000, 1000000])
_VALUE_NEW = _VALUE_OLD[:-1] + [(1000000, 1500000), (1500000, 2000000), (2000000, None)]
_RENT_OLD = _from_lowers(100, [150, 200, 250, 300, 350, 400, 450, 500, 550, 600, 650, 700, 750,
                               800, 900, 1000, 1250, 1500, 2000])
_RENT_NEW = _RENT_OLD[:-1] + [(2000, 2500), (2500, 3000), (3000, 3500), (3500, None)]
_COSTS_OLD = _from_lowers(100, [200, 300, 400, 500, 600, 700, 800, 900, 1000, 1500, 2000])
_COSTS_NEW = _from_lowers(200, [300, 400, 500, 600, 700, 800, 900, 1000, 1250, 1500, 2000, 2500,
                                3000, 3500, 4000])

# period key name -> (Census table, first bracket row, brackets before 2015, brackets from 2015)
MEDIAN_ITEMS: Dict[str, Tuple[str, int, List[Bracket], List[Bracket]]] = {
    'median_household_income': ('B19001', 2, _INCOME, _INCOME),
    'median_home_value': ('B25075', 2, _VALUE_OLD, _VALUE_NEW),
    # B25063 row 002 is the "with cash rent" subtotal, so the brackets start at 003.
    # The "no cash rent" row (the last one) is left out of the distribution.
    'median_rent': ('B25063', 3, _RENT_OLD, _RENT_NEW),
    'median_owner_costs': ('B25094', 2, _COSTS_OLD, _COSTS_NEW),
}


def brackets_for(item: str, year: int) -> List[Bracket]:
    _, _, old, new = MEDIAN_ITEMS[item]
    return new if int(year) >= FIRST_YEAR_WITH_NEW_BRACKETS else old


def bracket_variables(item: str, year: int) -> List[str]:
    """Census variable names for the item's brackets, in bracket order."""
    table, first, _, _ = MEDIAN_ITEMS[item]
    return [f'{table}_{first + i:03d}E' for i in range(len(brackets_for(item, year)))]


def interpolated_median(brackets: Sequence[Bracket], counts: Sequence[float]) -> Optional[int]:
    """Median by linear interpolation inside the bracket that holds the middle unit.

    Returns whole dollars, or None when there is nothing to measure or the middle unit
    falls in an open-ended bracket (the median cannot be interpolated there).
    """
    if len(brackets) != len(counts):
        return None
    counts = [float(c or 0) for c in counts]
    total = sum(counts)
    if total <= 0:
        return None
    half = total / 2.0
    before = 0.0
    for (low, high), n in zip(brackets, counts):
        if n > 0 and before + n >= half:
            if low is None or high is None:
                return None
            value = low + (half - before) / n * (high - low)
            return int(math.floor(value + 0.5))
        before += n
    return None


def pooled_median(item: str, rows: Sequence[dict]) -> Optional[int]:
    """Pooled interpolated median of one item across the county rows of one period.

    None if any county lacks the bracket counts, or if counties were fetched with
    different bracket edges (the counts could not be added)."""
    pooled: Optional[List[float]] = None
    edges: Optional[List[Bracket]] = None
    for row in rows:
        data = (row.get('median_brackets') or {}).get(item)
        year = row.get('bracket_year')
        if not data or year is None:
            return None
        this_edges = brackets_for(item, year)
        if len(data) != len(this_edges):
            return None
        if edges is None:
            edges, pooled = this_edges, [0.0] * len(this_edges)
        elif this_edges != edges:
            return None
        pooled = [p + float(c or 0) for p, c in zip(pooled, data)]
    if edges is None or pooled is None:
        return None
    return interpolated_median(edges, pooled)
