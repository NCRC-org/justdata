"""One name and one type per lender (LEI) for the area report.

HMDA lender names change between filing years (United Shore Financial
Services became United Wholesale Mortgage; "Loandepotcom" became
"Loandepot.Com"), and de_hmda stores a lender type on every row, which can
differ by year (2018-2024 rows came from lenders18, 2025 rows from the
pre-fix hmda.lenders). The Section 3 tables group by lender_name and read the
first type they find, so a renamed lender lost its earlier years and a
lender's type depended on row order (DHI Mortgage showed as a bank in the
2026-12-03 Atlanta report).

canonicalize_lenders() keys everything on LEI:
- lender_name: the name in the lender's latest year in the data. If two LEIs
  end up with the same name, each gets a number, in LEI order (the LEI is not shown on the page).
- lender_type: the label held for most of the lender's years in the data, with
  ties going to the latest year. "Bank or Subsidiary" (the pre-fix label) is
  read as "Bank or Affiliate". Once de_hmda is rebuilt from the corrected
  hmda.lenders (Jad, Reference note 2026-12-03), every year carries the same
  type and this choice no longer matters.
"""
from typing import Optional

import pandas as pd

LABEL_ALIASES = {'Bank or Subsidiary': 'Bank or Affiliate'}


def _clean_type(value) -> Optional[str]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    if not text:
        return None
    return LABEL_ALIASES.get(text, text)


DISPLAY_TYPES = ('Bank or Affiliate', 'Credit Union', 'Mortgage Company')


def display_lender_type(lender_df: pd.DataFrame) -> str:
    """The lender's type as shown in Section 3: Bank or Affiliate, Credit Union,
    Mortgage Company, Other (an unexpected label) or '' (none on file). Reads
    the per-LEI type set by canonicalize_lenders()."""
    if 'lender_type' not in lender_df.columns:
        return ''
    values = [v for v in (_clean_type(x) for x in lender_df['lender_type'].dropna().unique()) if v]
    if not values:
        return ''
    value = values[0]
    if value in DISPLAY_TYPES:
        return value
    lowered = value.lower()
    if 'credit' in lowered:
        return 'Credit Union'
    if 'bank' in lowered or 'affiliate' in lowered:
        return 'Bank or Affiliate'
    if 'mortgage' in lowered:
        return 'Mortgage Company'
    return 'Other'


def canonicalize_lenders(df: pd.DataFrame) -> pd.DataFrame:
    """Return df with lender_name and lender_type made consistent per LEI."""
    if df.empty or 'lei' not in df.columns or 'year' not in df.columns:
        return df
    out = df.copy()

    if 'lender_name' in out.columns:
        named = out[out['lender_name'].notna() & (out['lender_name'].astype(str).str.strip() != '')]
        latest = (named.sort_values('year').groupby('lei')['lender_name'].last())
        dup = latest[latest.duplicated(keep=False)]
        if not dup.empty:
            # The LEI is not shown on the page. Same-named lenders get a number, in LEI order,
            # so the order is the same on every run.
            seen = {}
            for lei in sorted(dup.index, key=str):
                name = dup[lei]
                seen[name] = seen.get(name, 0) + 1
                latest.loc[lei] = f"{name} ({seen[name]})"
        out['lender_name'] = out['lei'].map(latest).fillna(out['lender_name'])

    if 'lender_type' in out.columns:
        typed = out[['lei', 'year', 'lender_type']].copy()
        typed['lender_type'] = typed['lender_type'].map(_clean_type)
        typed = typed.dropna(subset=['lender_type']).drop_duplicates(['lei', 'year', 'lender_type'])
        if not typed.empty:
            counts = typed.groupby(['lei', 'lender_type']).agg(years=('year', 'nunique'), last=('year', 'max')).reset_index()
            counts = counts.sort_values(['lei', 'years', 'last'], ascending=[True, False, False])
            chosen = counts.drop_duplicates('lei').set_index('lei')['lender_type']
            out['lender_type'] = out['lei'].map(chosen).fillna(out['lender_type'].map(_clean_type))
        else:
            out['lender_type'] = out['lender_type'].map(_clean_type)
    return out
