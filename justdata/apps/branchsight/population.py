"""Share of population by tract type for Section 1, Table 1 (Jay, 2026-12-14).

Table 1 counts branches in three tract types. This adds the other side: the
share of the county's population living in each of those tract types, taken
from the same FFIEC census figures as the Geography Context table
(data_utils.tract_context), so the two tables always agree.

The figures are stored in report_data['population_share'] so the page, the PDF
and the Excel file read the same numbers from a stored report:
    {'ffiec_year': 2026, 'total': 123456,
     'shares': {'lmi_only': 21.4, 'mmct_only': 9.8, 'both': 12.0},
     'population': {'lmi_only': 26421, ...}}

The query runs in a thread beside the branch query and never stops the
report: on failure the column is left out.
"""

from typing import Any, Dict, List, Optional

KEY = 'population_share'
TYPES = ('lmi_only', 'mmct_only', 'both')
# Table 1's Variable label for each tract type.
VARIABLES = {'LMI Only Branches': 'lmi_only', 'MMCT Only Branches': 'mmct_only',
             'Both LMICT/MMCT Branches': 'both'}
COLUMN = 'Population Share (%)'
NOTE = ('Population Share is the share of the county\'s population living in each tract type, '
        'from FFIEC census data{year}.')


def shares_from_context(context: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The stored figures from tract_context's groups, or None when the county
    has no tract population."""
    groups = (context or {}).get('groups') or {}
    total = int((groups.get('all') or {}).get('population') or 0)
    if total <= 0:
        return None
    population = {k: int((groups.get(k) or {}).get('population') or 0) for k in TYPES}
    return {'ffiec_year': (context or {}).get('ffiec_year'), 'total': total,
            'shares': {k: round(population[k] / total * 100, 1) for k in TYPES},
            'population': population}


def start(counties: List[str]):
    """Start the query for a one-county report: a future or None."""
    if len(counties or []) != 1:
        return None
    try:
        from concurrent.futures import ThreadPoolExecutor
        from .data_utils import geoid5_for_county, tract_context

        def run():
            geoid5 = geoid5_for_county(counties[0])
            return shares_from_context(tract_context(geoid5)) if geoid5 else None
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(run)
        pool.shutdown(wait=False)
        return future
    except Exception as e:
        print(f"[WARNING] Population share not started: {type(e).__name__}: {e}", flush=True)
        return None


def finish(job) -> Optional[Dict[str, Any]]:
    """The stored figures, or None when the query failed or found nothing."""
    if job is None:
        return None
    try:
        return job.result(timeout=120)
    except Exception as e:
        print(f"[WARNING] Population share left out: {type(e).__name__}: {e}", flush=True)
        return None


def get(report_data) -> Optional[Dict[str, Any]]:
    """The stored figures of a report, or None."""
    value = report_data.get(KEY) if isinstance(report_data, dict) else None
    return value if isinstance(value, dict) and value.get('shares') else None


def share_for(report_data, variable: str) -> Optional[float]:
    """One tract type's share (a percent) for Table 1's Variable label."""
    stored = get(report_data)
    key = VARIABLES.get(str(variable))
    return None if not stored or not key else stored['shares'].get(key)


def note(report_data) -> str:
    """The sentence that says where the column comes from ('' when there is no column)."""
    stored = get(report_data)
    if not stored:
        return ''
    year = f", {stored['ffiec_year']}" if stored.get('ffiec_year') else ''
    return NOTE.format(year=year)
