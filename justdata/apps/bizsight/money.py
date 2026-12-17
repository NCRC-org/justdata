"""BizSight dollar amounts (T6, decided 2026-12-01).

The CRA source reports amounts in thousands of dollars. The report converts
them once, in report_to_dollars, so every stored and exported amount is in
whole dollars. Excel cells hold those dollars as numbers with a dollar
format; the column or row is labeled "Total loan amount" with no unit.

On screen, in the PDF and in the narrative every amount goes through
format_money (bs_money.js on the page follows the same rule):
  - a true zero is $0; no data is the em dash
  - under $1,000: the exact amount, $400
  - $1,000 to under $1,000,000: nearest thousand, $25K, never $0K
  - $1M to under $1B: one decimal, $361.2M
  - $1B and up: one decimal, $26.3B
Halves round up, so $26.25B is $26.3B; a value that rounds up to the next
scale is shown at that scale ($999.5K is $1.0M).
"""
import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, Iterable, Optional

import pandas as pd

NO_DATA = '—'
THOUSANDS = 1000
AMOUNT_LABEL = 'Total loan amount'
LMI_AMOUNT_LABEL = 'Amount to LMI Tracts'
OLD_AMOUNT_LABEL = 'Total Loan Amount (in millions)'


def _number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


def _half_up(value: float, places: int = 0) -> Decimal:
    q = Decimal(1).scaleb(-places)
    return Decimal(repr(value)).quantize(q, rounding=ROUND_HALF_UP)


def format_money(value: Any) -> str:
    """One BizSight dollar figure at its own scale; see the module notes."""
    v = _number(value)
    if v is None:
        return NO_DATA
    sign = '-' if v < 0 else ''
    a = abs(v)
    if a == 0:
        return '$0'
    if a < 1000:
        return f"{sign}${max(_half_up(a), 1):,}"
    if a < 1_000_000:
        k = _half_up(a / 1000)
        if k < 1000:
            return f"{sign}${max(k, 1):,}K"
        a = 1_000_000.0
    if a < 1_000_000_000:
        m = _half_up(a / 1_000_000, 1)
        if m < 1000:
            return f"{sign}${m}M"
        a = 1_000_000_000.0
    return f"{sign}${_half_up(a / 1_000_000_000, 1):,}B"


def to_dollars(value: Any) -> Any:
    """Thousands to whole dollars; no data stays no data."""
    v = _number(value)
    return value if v is None else round(v * THOUSANDS)


def _is_amount_column(name: str) -> bool:
    n = str(name).lower()
    if '%' in n or 'pct' in n or 'quartile' in n or 'share' in n:
        return False
    return n.startswith('amt') or 'amount' in n


def _is_amount_row(label: str) -> bool:
    l = str(label)
    return '%' not in l and 'amount' in l.lower()


def _frame_rows_to_dollars(df: pd.DataFrame, label_col: str, value_cols: Iterable[str]) -> pd.DataFrame:
    if df is None or df.empty or label_col not in df.columns:
        return df
    df = df.copy()
    mask = df[label_col].astype(str).map(_is_amount_row)
    for col in value_cols:
        if col in df.columns:
            df[col] = df[col].astype(object)
            df.loc[mask, col] = df.loc[mask, col].map(to_dollars)
    df[label_col] = df[label_col].replace({OLD_AMOUNT_LABEL: AMOUNT_LABEL})
    return df


def report_to_dollars(county_summary: pd.DataFrame, comparison: pd.DataFrame,
                      top_lenders: pd.DataFrame, summary: Dict[str, Any],
                      tracts: Optional[pd.DataFrame] = None):
    """Every amount the report stores, converted once from thousands to
    whole dollars. Shares, counts and HHI are unchanged."""
    years = [c for c in (county_summary.columns if county_summary is not None else []) if str(c).isdigit()]
    county_summary = _frame_rows_to_dollars(county_summary, 'Variable', years)
    comparison = _frame_rows_to_dollars(
        comparison, 'Metric', [c for c in (comparison.columns if comparison is not None else [])
                               if str(c).split(' (')[0] in ('County', 'Metro', 'State', 'National')])
    if top_lenders is not None and not top_lenders.empty:
        top_lenders = top_lenders.copy()
        for col in [c for c in top_lenders.columns if _is_amount_column(c)]:
            top_lenders[col] = top_lenders[col].map(to_dollars)
    summary = dict(summary or {})
    for key in [k for k in summary if _is_amount_column(k)]:
        summary[key] = to_dollars(summary[key])
    if tracts is not None and not tracts.empty:
        tracts = tracts.copy()
        for col in [c for c in tracts.columns if _is_amount_column(c) and pd.api.types.is_numeric_dtype(tracts[c])]:
            tracts[col] = tracts[col].map(to_dollars)
    return county_summary, comparison, top_lenders, summary, tracts


def raw_frame_to_dollars(df: pd.DataFrame) -> pd.DataFrame:
    """A copy of the raw county and lender frame with its amount columns
    (amt_*, *_amount) converted from thousands to whole dollars. Used only
    for the Excel Raw Data sheet; the report calculations stay in thousands."""
    if df is None or df.empty:
        return df
    df = df.copy()
    for col in [c for c in df.columns if _is_amount_column(c) and pd.api.types.is_numeric_dtype(df[c])]:
        df[col] = df[col].astype(object).map(to_dollars)
    return df


def narrative_rows(rows, label_key: Optional[str] = None):
    """Copies of table rows for the narrative, with every dollar amount
    already formatted by format_money: by row label ("Total loan amount")
    when label_key is given, else by column ("Amt Total")."""
    out = []
    for row in rows or []:
        row = dict(row)
        if label_key is not None:
            if _is_amount_row(row.get(label_key, '')):
                for k, v in row.items():
                    if k != label_key and not str(k).startswith('%'):
                        row[k] = format_money(v)
        else:
            for k in list(row):
                if _is_amount_column(k):
                    row[k] = format_money(row[k])
        out.append(row)
    return out
