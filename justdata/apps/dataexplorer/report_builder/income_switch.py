"""DataExplorer's borrower income base (Jay, 2026-12-12).

A borrower income share is the loans in the group over the loans that reported
an income above zero and fall in an income group, the same rule LendSight has
used since 2026-12-07 (lendsight/report_builder/income_base.py). A frame
without the reported-income columns (the summary tables, or a stored report
built before this change) keeps total loans as the base and leaves nothing out.
"""
from typing import Any, Dict, List

import pandas as pd

from justdata.apps.lendsight.report_builder.income_base import (
    BASE, BLANK, COUNT_COLUMNS, UNPLACED, ZERO, exclusion_note)
from justdata.apps.lendsight.report_builder.income_base import use_reported_income as _lendsight_switch

__all__ = ['exclusion_note', 'use_reported_income', 'income_bases', 'period_note', 'has_reported_income']


def has_reported_income(df: pd.DataFrame) -> bool:
    """True when the frame carries every reported-income column (the full report query does;
    the summary tables and reports stored before this change do not)."""
    return all(c in df.columns for c in COUNT_COLUMNS)


def use_reported_income(df: pd.DataFrame):
    """LendSight's use_reported_income for frames that carry the reported-income columns.
    Any other frame keeps total loans as the base and reports no exclusions."""
    if has_reported_income(df):
        return _lendsight_switch(df)
    df = df.copy()
    if 'total_originations' in df.columns:
        df['income_base_originations'] = df['total_originations']
    return df, []


def income_bases(df: pd.DataFrame, years: List[int]) -> Dict[str, int]:
    """Year -> loans in the borrower income base, for the page's 30-loan rule."""
    if df.empty or 'year' not in df.columns:
        return {}
    col = 'income_base_originations' if 'income_base_originations' in df.columns else 'total_originations'
    out = {}
    for year in years:
        out[str(year)] = int(pd.to_numeric(df.loc[df['year'] == year, col], errors='coerce').fillna(0).sum())
    return out


def period_note(df: pd.DataFrame) -> str:
    """The loans left out of borrower income shares that add several years together
    (Section 3's lender table). Empty when nothing was left out or the rows have no
    reported-income columns."""
    if df.empty or not has_reported_income(df):
        return ''
    num = lambda c: int(pd.to_numeric(df[c], errors='coerce').fillna(0).sum())
    total, base = num('total_originations'), num(BASE)
    missing, unplaced = num(ZERO) + num(BLANK), num(UNPLACED)
    if not missing and not unplaced:
        return ''
    parts = []
    if missing:
        parts.append(f"{missing:,} that did not report an income")
    if unplaced:
        parts.append(f"{unplaced:,} whose income could not be placed in an income group")
    listed = ' and '.join(parts)
    return (f"Borrower income shares leave out {listed}. The shares are based on the other {base:,} of {total:,} "
            f"loans. These loans remain in Total Loans and in every other table.")
