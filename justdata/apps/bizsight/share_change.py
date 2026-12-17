"""BizSight comparison table: percentage-point change of the share rows.

The "% Change Since <first year>" column beside a share row ("Loans Under
$100K (% of Total)") shows the change of the share in percentage points, as
the page does (QA round 2, 2026-12-04): a share that fell from 40.0% to
35.0% is -5.0pp, even when the count behind it rose. Total rows keep the
relative change in percent.
"""
import math
from typing import Dict, Optional


def _num(value) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(v) else v


# Baseline share of each comparison share row: (numerator key, denominator).
# The denominator is a baseline key or a tuple of keys summed (classified
# loans or dollars: low, moderate, middle-or-upper; "upper" holds midu).
_CLASSIFIED_LOANS = ('low_income_loans', 'moderate_income_loans', 'upper_income_loans')
_CLASSIFIED_AMOUNT = ('low_income_amount', 'moderate_income_amount', 'upper_income_amount')
_BASELINE_SHARES = {
    'Loans Under $100K (% of Total)': ('num_under_100k', 'total_loans'),
    'Loans $100K-$250K (% of Total)': ('num_100k_250k', 'total_loans'),
    'Loans $250K-$1M (% of Total)': ('num_250k_1m', 'total_loans'),
    'Loans to Businesses Under $1M Revenue (% of Total)': ('numsb_under_1m', 'total_loans'),
    'Loans to Low Income Tracts (% of Classified Loans)': ('low_income_loans', _CLASSIFIED_LOANS),
    'Loans to Moderate Income Tracts (% of Classified Loans)': ('moderate_income_loans', _CLASSIFIED_LOANS),
    'Loans to Middle- or Upper-Income Tracts (% of Classified Loans)': ('upper_income_loans', _CLASSIFIED_LOANS),
    'Amount Under $100K (% of Total)': ('amt_under_100k', 'total_amount'),
    'Amount $100K-$250K (% of Total)': ('amt_100k_250k', 'total_amount'),
    'Amount $250K-$1M (% of Total)': ('amt_250k_1m', 'total_amount'),
    'Amount to Businesses Under $1M Revenue (% of Total)': ('amtsb_under_1m', 'total_amount'),
    'Amount to Low Income Tracts (% of Classified Amount)': ('low_income_amount', _CLASSIFIED_AMOUNT),
    'Amount to Moderate Income Tracts (% of Classified Amount)': ('moderate_income_amount', _CLASSIFIED_AMOUNT),
    'Amount to Middle- or Upper-Income Tracts (% of Classified Amount)': ('upper_income_amount', _CLASSIFIED_AMOUNT),
}


def share_pp_changes(baseline: Optional[Dict], current_shares: Dict[str, Optional[float]]) -> Dict[str, Optional[float]]:
    """Percentage-point change of each share row since the baseline year:
    current share minus the baseline share. None where either share is
    missing (no baseline year, or a zero denominator)."""
    out = {}
    for metric, current in current_shares.items():
        num_key, den = _BASELINE_SHARES[metric]
        out[metric] = None
        if current is None or not baseline:
            continue
        den_keys = den if isinstance(den, tuple) else (den,)
        denominator = sum(_num(baseline.get(k, 0)) for k in den_keys)
        if denominator > 0:
            out[metric] = float(current) - _num(baseline.get(num_key, 0)) / denominator * 100
    return out
