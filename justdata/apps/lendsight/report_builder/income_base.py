"""Borrower income shares count only loans that reported income above zero
(Jay, 2026-12-07).

Loans that did not report an income (left blank, or reported as zero or
less) are left out of every borrower income share, along with the few that
cannot be placed in an income group. de_hmda flags the zero-or-less loans as
low-income borrowers, which inflates the low-income and LMI borrower figures,
for some lenders almost entirely. The report does not say why a loan has no
income: a lender does not report income it did not use to approve the loan. They stay in Total Loans and every other table.

mortgage_report.sql carries the reported-income counts as new columns next to
the old ones, which DataExplorer still reads until its own switch.
"""
from typing import Any, Dict, List, Tuple

import pandas as pd

# Old column -> the same count over loans with income above zero.
REPORTED = {
    'lmib_originations': 'lmib_reported_originations',
    'low_income_borrower_originations': 'low_income_borrower_reported_originations',
    'moderate_income_borrower_originations': 'moderate_income_borrower_reported_originations',
    'middle_income_borrower_originations': 'middle_income_borrower_reported_originations',
    'upper_income_borrower_originations': 'upper_income_borrower_reported_originations',
}
BASE = 'income_reported_originations'      # income above zero, in one of the four groups
ZERO = 'zero_income_originations'          # income of zero or less
BLANK = 'no_income_originations'           # no income reported
UNPLACED = 'unplaced_income_originations'  # income above zero, no income group (no area median)
COUNT_COLUMNS = [BASE, ZERO, BLANK, UNPLACED, *REPORTED.values()]
# A lender's LMI borrower share is shown only on at least this many loans
# with reported income (the report's 30-loan floor).
MIN_INCOME_BASE = 30

# The Methods sentence, the same on the page, in the PDF and in Excel.
INCOME_METHOD_SENTENCE = (
    'Borrower income shares count only loans that reported an income above zero and fall in an income gro'
    'up. Loans that did not report an income, with the income left blank or reported as zero or less, are'
    ' left out. A lender does not report income when it did not use income to approve the loan, and witho'
    'ut this step loans reported as zero would be counted as low-income borrowers. These loans remain in '
    'Total Loans and in every other table, and the note under the borrower income table gives how many we'
    're left out.'
)


def use_reported_income(df: pd.DataFrame) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """The frame with its borrower income counts over loans that reported
    income, an 'income_base_originations' column for the shares' base, and the
    loans left out per year. A frame without the new columns (the summary
    tables) keeps every loan in the base and reports no exclusions."""
    df = df.copy()
    if BASE not in df.columns:
        df['income_base_originations'] = df['total_originations']
        return df, []
    for col in COUNT_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)
    for old, new in REPORTED.items():
        df[old] = df[new]
    df['income_base_originations'] = df[BASE]
    out = []
    for year, ydf in df.groupby('year'):
        out.append({
            'year': int(year),
            'total': int(ydf['total_originations'].sum()),
            'base': int(ydf[BASE].sum()),
            'zero': int(ydf[ZERO].sum()),
            'blank': int(ydf[BLANK].sum()),
            'unplaced': int(ydf[UNPLACED].sum()),
        })
    out = sorted(out, key=lambda r: r['year'])
    for r in out:
        r['note'] = exclusion_note(out, r['year'])
    return df, out


def income_base(frame: pd.DataFrame) -> int:
    """The base for a borrower income share: loans that reported income."""
    col = 'income_base_originations' if 'income_base_originations' in frame.columns else 'total_originations'
    return int(frame[col].sum())


def _n(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def exclusion_note(exclusions: List[Dict[str, Any]], year: Any = None) -> str:
    """The loans left out of the borrower income shares in one year (the
    latest, or the given one). Empty when nothing was left out."""
    if not exclusions:
        return ''
    row = next((r for r in exclusions if year is not None and r['year'] == int(year)), exclusions[-1])
    parts = []
    missing = row['zero'] + row['blank']
    if missing:
        parts.append(f"{_n(missing, 'loan', 'loans')} that did not report an income")
    if row['unplaced']:
        parts.append(f"{_n(row['unplaced'], 'loan', 'loans')} whose income could not be placed in an income group")
    if not parts:
        return ''
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return (f"In {row['year']}, borrower income shares leave out {listed}. The shares are based on the other "
            f"{row['base']:,} of {row['total']:,} loans. These loans remain in Total Loans and in every other table.")
