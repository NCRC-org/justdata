"""National loan cost reference for the Area Report's Loan costs table.

One small aggregate query on dataexplorer.de_hmda for the latest year shown,
with the report's own filters (the same clause swaps as the area query, through
data_utils._apply_mortgage_filters, and loan purpose 5 left out through the
shared purpose helpers). It gives the reader "what normal is" next to an
area's averages, which can rest on a few dozen loans.

The query reads one year partition and about a dozen columns. A failure never
blocks the report: the table is shown without the national figure.
"""
import logging
from typing import Any, Dict, List, Optional

from justdata.apps.dataexplorer.shared.filters import (
    ALL_PURPOSE_NAMES, PURPOSE_CODES_BY_NAME, purpose_codes_sql, purpose_views,
)

logger = logging.getLogger(__name__)

# The filter lines below match the LendSight template's anchors word for word,
# so _apply_mortgage_filters swaps in the report's filters exactly as it does
# for the area query.
NATIONAL_COSTS_TEMPLATE = """
SELECT
    h.loan_purpose,
    COUNT(*) AS loans,
    COUNTIF(h.property_value > 0) AS pv_n,
    SUM(IF(h.property_value > 0, h.property_value, 0)) AS pv_sum,
    COUNTIF(h.loan_amount IS NOT NULL) AS la_n,
    SUM(IFNULL(h.loan_amount, 0)) AS la_sum,
    COUNTIF(h.property_value > 0 AND h.loan_amount IS NOT NULL) AS dp_n,
    SUM(IF(h.property_value > 0 AND h.loan_amount IS NOT NULL, h.property_value - h.loan_amount, 0)) AS dp_sum,
    COUNTIF(h.interest_rate IS NOT NULL) AS ir_n,
    SUM(IFNULL(h.interest_rate, 0)) AS ir_sum,
    COUNTIF(h.total_loan_costs IS NOT NULL) AS tc_n,
    SUM(IFNULL(h.total_loan_costs, 0)) AS tc_sum,
    COUNTIF(h.origination_charges IS NOT NULL) AS oc_n,
    SUM(IFNULL(h.origination_charges, 0)) AS oc_sum
FROM `justdata-ncrc.dataexplorer.de_hmda` h
WHERE h.activity_year = @year
    AND h.action_taken = '1'  -- Originated loans only
    AND h.occupancy_type = '1'  -- Owner-occupied
    AND h.total_units IN ('1','2','3','4')  -- 1-4 units
    AND h.construction_method = '1'  -- Site-built
    AND (h.reverse_mortgage IS NULL OR h.reverse_mortgage != '1')  -- Not reverse mortgages
    AND {purpose_clause}
GROUP BY h.loan_purpose
"""

# Table row label -> (sum column, count column, format)
MEASURES = [
    ('Property Value', 'pv_sum', 'pv_n', 'currency'),
    ('Loan Amount', 'la_sum', 'la_n', 'currency'),
    ('Downpayment/Equity', 'dp_sum', 'dp_n', 'currency'),
    ('Interest Rate', 'ir_sum', 'ir_n', 'percentage'),
    ('Closing Costs', 'tc_sum', 'tc_n', 'currency'),
    ('Origination Fees', 'oc_sum', 'oc_n', 'currency'),
]


def build_national_costs_query(year: int, filters: Dict[str, Any]):
    """(sql, params) for the national aggregate, with the report's filters applied."""
    from google.cloud import bigquery
    from justdata.apps.dataexplorer.data_utils import _apply_mortgage_filters

    filters = filters or {}
    sql = NATIONAL_COSTS_TEMPLATE.replace('{purpose_clause}', purpose_codes_sql('h', filters.get('loan_purpose')))
    sql = _apply_mortgage_filters(
        sql, filters.get('action_taken'), filters.get('occupancy'), filters.get('total_units'),
        filters.get('construction'), filters.get('exclude_reverse_mortgages', True), filters.get('loan_type'))
    return sql, [bigquery.ScalarQueryParameter('year', 'INT64', int(year))]


def _fmt(value: Optional[float], kind: str) -> Optional[str]:
    if value is None:
        return None
    return f"{value:.2f}%" if kind == 'percentage' else f"${value:,.0f}"


def summarize(rows: List[Dict[str, Any]], year: int, purposes=None) -> Dict[str, Any]:
    """Per purpose view: loans and each measure's national average, formatted like the table."""
    by_code = {str(r.get('loan_purpose')): r for r in rows or []}
    views = {}
    for view in purpose_views(purposes):
        names = [n for n in ALL_PURPOSE_NAMES if n in (purposes or [])] or list(ALL_PURPOSE_NAMES)
        codes = [c for n in (names if view == 'all' else [view]) for c in PURPOSE_CODES_BY_NAME[n]]
        picked = [by_code[c] for c in codes if c in by_code]
        loans = sum(int(r.get('loans') or 0) for r in picked)
        values = {}
        for label, s_col, n_col, kind in MEASURES:
            n = sum(int(r.get(n_col) or 0) for r in picked)
            s = sum(float(r.get(s_col) or 0) for r in picked)
            values[label] = _fmt(s / n, kind) if n else None
        views[view] = {'loans': loans, 'values': values}
    return {'year': int(year), 'by_purpose': views}


def national_loan_costs(year: int, filters: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Run the national aggregate. None on any failure (the table then shows no reference)."""
    try:
        from justdata.shared.utils.bigquery_client import get_bigquery_client, run_query
        from justdata.apps.dataexplorer.config import PROJECT_ID
        sql, params = build_national_costs_query(year, filters)
        client = get_bigquery_client(PROJECT_ID, app_name='DATAEXPLORER')
        rows = run_query(client, sql, params=params, timeout=120)
        return summarize(rows, year, (filters or {}).get('loan_purpose'))
    except Exception as e:  # the reference is optional
        logger.warning(f'[national_costs] national loan cost reference unavailable: {e}')
        return None
