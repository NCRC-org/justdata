"""Loan counts that sit beside a share table (Jay, 2026-12-13).

Every year-by-year share table is built from loan counts, and the counts were thrown
away. The page's Number view and the Excel block under each table need them, so each
builder keeps them here, next to the table, in the same row labels and year columns.
A builder calls attach() on its finished table; the coordinator reads the rows back
with taken() and stores them in the report under 'loan_counts'.
"""
from typing import Any, Dict, Iterable, List, Optional, Tuple

from justdata.shared.utils.no_data import NO_DATA

TOTAL_LABEL = 'Total Loans'


def cell(n: Any) -> str:
    """A count as the tables show it: whole numbers with commas, a dash for no data."""
    try:
        if n is None or n != n:
            return NO_DATA
        return f"{int(round(float(n))):,}"
    except (TypeError, ValueError):
        return NO_DATA


def rows(years: Iterable[int], total: Dict[Any, Any], groups: Iterable[Tuple[str, Dict[Any, Any]]],
         base: Optional[Tuple[str, Dict[Any, Any]]] = None, total_label: str = TOTAL_LABEL) -> List[Dict[str, str]]:
    """Count rows: the table's total row, an optional row for the base the shares use (loans
    with race data, loans with reported income), then one row per group. A year with no
    figure is a dash, never zero. Counts are keyed by year as an int or a string."""
    ys = [str(int(y)) for y in years]

    def get(by_year: Dict[Any, Any], y: str):
        return by_year.get(y, by_year.get(int(y)))

    out = [dict({'Metric': total_label}, **{y: cell(get(total, y)) for y in ys})]
    if base:
        out.append(dict({'Metric': base[0]}, **{y: cell(get(base[1], y)) for y in ys}))
    for label, by_year in groups:
        out.append(dict({'Metric': label}, **{y: cell(get(by_year, y)) for y in ys}))
    return out


def attach(table, count_rows: List[Dict[str, str]]):
    """Keep the count rows on the finished table (DataFrame.attrs); returns the table."""
    try:
        table.attrs['loan_counts'] = count_rows
    except AttributeError:
        pass
    return table


def taken(table) -> Optional[List[Dict[str, str]]]:
    attrs = getattr(table, 'attrs', None) or {}
    return attrs.get('loan_counts')


LENDER_NAME_COLUMNS = ('Lender Name', 'Lender', 'Lender Type', 'Total Loans')
BASE_LABELS = {'_race_base': 'Loans with race and ethnicity data', '_income_base': 'Loans with reported income'}


def split_hidden(table):
    """A lender table with its hidden count fields ("_n:White (%)", "_race_base", "_income_base") split off:
    (the table without them, a counts table or None). The counts table has the lender's name, type and total, the
    base each kind of share uses, and one column per share column ("White (%)" becomes "White (loans)"), for the
    block under the table in the Excel download (Jay, 2026-12-13)."""
    import pandas as pd
    if table is None or getattr(table, 'empty', True):
        return table, None
    hidden = [c for c in table.columns if str(c).startswith('_')]
    visible = table.drop(columns=hidden)
    counted = [c for c in hidden if str(c).startswith('_n:')]
    if not counted:
        return visible, None
    out = visible[[c for c in LENDER_NAME_COLUMNS if c in visible.columns]].copy()
    for c in hidden:
        if c in BASE_LABELS:
            out[BASE_LABELS[c]] = pd.to_numeric(table[c], errors='coerce')
    for c in counted:
        out[str(c)[3:].replace('(%)', '(loans)')] = pd.to_numeric(table[c], errors='coerce')
    return visible, out
