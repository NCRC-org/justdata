"""Column order for Excel table sheets.

A stored report keeps its table rows as JSON maps whose keys come back in
alphabetical order (BigQuery's JSON type sorts them, and Flask's jsonify does
too), so a sheet written straight from stored rows shows 2021, 2022, ..., Change,
Metric, Population Share. The web tables set their order in JavaScript. Every
table sheet in an Excel export goes through order_columns() so the label comes
first, the years run oldest to newest, then Change, then Population Share, no
matter what order the rows arrive in.

Year cells are never shown with a separator or decimals: fix_year_cells().
"""

import re
from typing import Iterable, List, Optional, Sequence

YEARS = '<years>'   # in a preferred list: where the year columns go (oldest first)

LABEL_NAMES = ('Metric', 'Variable', 'Lender Name', 'Bank Name', 'County', 'CBSA Name', 'Name')
# After the years: the change column, then the population share.
CHANGE_PREFIXES = ('Net Change', 'Change')
SHARE_PREFIXES = ('Population Share',)

_YEAR = re.compile(r'^\d{4}$')


def is_year(name) -> bool:
    """True for a column named for a year: 2021 or "2021"."""
    return bool(_YEAR.match(str(name).strip()))


def column_order(columns: Iterable, label_names: Sequence[str] = LABEL_NAMES,
                 preferred: Optional[Sequence[str]] = None) -> List:
    """The columns in sheet order.

    1. label columns (label_names, in that order),
    2. preferred columns in the order given (YEARS marks where the year columns
       go; without it they follow the labels),
    3. any other columns, in the order they arrived,
    4. Change columns, then Population Share columns.
    """
    cols = list(columns)
    by_text = {}
    for c in cols:
        by_text.setdefault(str(c), c)
    used = set()
    out: List = []

    def take(c):
        if c not in used:
            used.add(c)
            out.append(c)

    for name in label_names:
        if name in by_text:
            take(by_text[name])
    years = sorted((c for c in cols if is_year(c)), key=lambda c: int(str(c).strip()))
    order = list(preferred) if preferred else [YEARS]
    if YEARS not in order:
        order.insert(0, YEARS)
    for name in order:
        if name == YEARS:
            for c in years:
                take(c)
        elif name in by_text:
            take(by_text[name])
    tail_change, tail_share, rest = [], [], []
    for c in cols:
        if c in used:
            continue
        text = str(c)
        if text.startswith(SHARE_PREFIXES):
            tail_share.append(c)
        elif text.startswith(CHANGE_PREFIXES):
            tail_change.append(c)
        else:
            rest.append(c)
    for c in rest + tail_change + tail_share:
        take(c)
    return out


def order_columns(df, label_names: Sequence[str] = LABEL_NAMES, preferred: Optional[Sequence[str]] = None):
    """A copy of a DataFrame with its columns in sheet order (see column_order).
    The number formats text_numbers_to_numbers() keeps in df.attrs are kept."""
    out = df[column_order(df.columns, label_names, preferred)].copy()
    out.attrs.update(getattr(df, 'attrs', {}) or {})
    return out


def fix_year_cells(worksheet, header_row: int = 1) -> None:
    """Show every number in a column headed "Year" as a plain year (2021), not
    2,021.00."""
    for cell in worksheet[header_row]:
        if isinstance(cell.value, str) and cell.value.strip().lower() == 'year':
            for r in range(header_row + 1, worksheet.max_row + 1):
                c = worksheet.cell(row=r, column=cell.column)
                if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                    c.number_format = '0'

