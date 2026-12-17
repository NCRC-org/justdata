"""Keep peer HMDA rows small while the Lender Report is built.

The shared mortgage query groups by lender, county and tract. For a nationwide
lender the peer set comes back as millions of rows, and as Python dicts they need
more memory than the Cloud Run instance has: on 2026-12-07 the Navy FCU
nationwide run was killed at the 4 GiB limit during the peer queries (about
2.3 million rows for 23 peers).

The Lender Report reads peer rows only by year, loan purpose and tract minority
band. It adds up the counts and takes loan weighted averages. PeerRowFolder folds
each batch into those groups as it arrives, so memory stays small and the report
gets the same sums and the same weighted averages as it would from the raw rows.
"""

import math
from typing import Any, Dict, Iterable, List, Optional, Tuple

# Columns the report never reads from peer rows. They are dropped.
_DROPPED = {
    'lei', 'lender_name', 'lender_type', 'county_code', 'county_state', 'geoid5',
    'tract_code', 'tract_to_msa_income_percentage',
}
_GROUP_COLUMNS = {'year', 'loan_purpose', 'tract_minority_population_percent'}
_EXTRA_SUMMED = {'total_loan_amount', 'loans_with_demographic_data'}


def column_kind(name: str) -> Optional[str]:
    """How the Lender Report treats a tract row column when it folds rows.

    'sum' (added up), 'avg' (averaged, weighted by loans), 'weight' (the loan
    count that weights the averages), 'group' (a grouping column), 'drop' (never
    read from peer rows) or None (a column this rule does not know). Both
    PeerRowFolder and the SQL wrapper in pushdown.py use this one rule.
    """
    if name == 'total_originations':
        return 'weight'
    if name in _GROUP_COLUMNS:
        return 'group'
    if name in _DROPPED:
        return 'drop'
    if name.startswith('avg_'):
        return 'avg'
    if name.endswith('_originations') or name.endswith('_count') or name in _EXTRA_SUMMED:
        return 'sum'
    return None


def weight_column_for(avg_column: str, columns: Iterable[str]) -> str:
    """The column that weights ``avg_X``: ``X_count`` (loans that report X) when the
    rows carry it, else ``total_originations``. The SQL averages skip loans with no
    value, so the loans that report it are the right weights."""
    count = avg_column[len('avg_'):] + '_count'
    return count if count in set(columns) else 'total_originations'


def _number(value: Any) -> Optional[float]:
    """A finite number, or None for missing or non-numeric values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def _count(value: Any):
    """A whole number where the value is one (BigQuery counts arrive as ints), else the number, else 0."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    number = _number(value)
    if number is None:
        return 0
    return int(number) if number.is_integer() else number


def minority_band_value(percent: Any) -> Optional[float]:
    """One value inside the band a tract's minority share falls in.

    The report picks rows with these ranges: 0 to under 20, 20 to under 50,
    50 to under 80, and 80 to 100. A stand-in value inside each range keeps every
    range filter selecting the same rows. A share outside 0 to 100 sits in no
    range, so it is kept as it is. A missing share stays missing.
    """
    value = _number(percent)
    if value is None:
        return None
    if 0.0 <= value < 20.0:
        return 10.0
    if 20.0 <= value < 50.0:
        return 35.0
    if 50.0 <= value < 80.0:
        return 65.0
    if 80.0 <= value <= 100.0:
        return 90.0
    return value


class PeerRowFolder:
    """Folds batches of tract level peer rows into year, purpose and band groups."""

    def __init__(self) -> None:
        self._groups: Dict[Tuple[Any, Any, Optional[float]], Dict[str, Any]] = {}
        self.rows_in = 0

    def add(self, rows: Iterable[Dict[str, Any]]) -> None:
        for row in rows:
            self.rows_in += 1
            key = (
                row.get('year'),
                row.get('loan_purpose'),
                minority_band_value(row.get('tract_minority_population_percent')),
            )
            group = self._groups.get(key)
            if group is None:
                group = {'loans': 0, 'sums': {}, 'weighted': {}, 'weights': {}}
                self._groups[key] = group
            loans = _count(row.get('total_originations'))
            group['loans'] += loans
            names = list(row.keys())
            for column, value in row.items():
                if column in _DROPPED or column in _GROUP_COLUMNS or column == 'total_originations':
                    continue
                if column.startswith('avg_'):
                    # The report averages these weighted by loans. A missing value adds
                    # nothing to the numerator, as it does for the raw rows.
                    number = _number(value)
                    wcol = weight_column_for(column, names)
                    weight = loans if wcol == 'total_originations' else _count(row.get(wcol))
                    # A missing average adds nothing to either side.
                    group['weighted'][column] = group['weighted'].get(column, 0.0) + (
                        number * weight if number is not None else 0.0)
                    group['weights'][column] = group['weights'].get(column, 0) + (
                        weight if number is not None else 0)
                elif column.endswith('_originations') or column.endswith('_count') or column in _EXTRA_SUMMED:
                    group['sums'][column] = group['sums'].get(column, 0) + _count(value)

    def rows(self) -> List[Dict[str, Any]]:
        """The folded rows, one per year, loan purpose and minority band."""
        folded = []
        for (year, purpose, band), group in self._groups.items():
            loans = group['loans']
            out: Dict[str, Any] = {
                'year': year,
                'loan_purpose': purpose,
                'tract_minority_population_percent': band,
                'total_originations': loans,
            }
            for column, total in group['sums'].items():
                out[column] = total
            for column, numerator in group['weighted'].items():
                wsum = group['weights'].get(column, loans)
                out[column] = numerator / wsum if wsum else None
            folded.append(out)
        return folded
