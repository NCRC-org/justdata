"""The lenders with the most loans, with a fixed order for ties."""
from typing import Dict, List

import pandas as pd


def top_lender_names(df: pd.DataFrame, lender_col: str = 'lender_name', n: int = 10,
                     count_col: str = 'total_originations') -> List[str]:
    """The n lenders with the most loans. Lenders with the same count are ordered by
    LEI and then by lender name, so a rerun over the same counts picks the same ones."""
    if df.empty or lender_col not in df.columns:
        return []
    rows = df[df[lender_col].notna()]
    counts = pd.to_numeric(rows[count_col], errors='coerce').fillna(0).groupby(rows[lender_col]).sum()
    totals = counts.rename('count').reset_index()
    totals.columns = [lender_col, 'count']
    if 'lei' in rows.columns:
        lei = rows.assign(_lei=rows['lei'].fillna('').astype(str)).groupby(lender_col)['_lei'].min()
        totals['_lei'] = totals[lender_col].map(lei)
    else:
        totals['_lei'] = ''
    totals['_name'] = totals[lender_col].astype(str)
    totals = totals.sort_values(['count', '_lei', '_name'], ascending=[False, True, True], kind='mergesort')
    return totals.head(n)[lender_col].tolist()


# The web page can show up to this many lenders per Section 3 table (Show menu: top 10, 25, 50 or all).
# The Excel download has its own full list and is not capped.
S3_DEFAULT = 10
S3_MAX = 250
S3_SIZES = (10, 25, 50)


def rank_map(names: List[str]) -> Dict[str, int]:
    """{lender name: rank}, rank 0 for the lender with the most loans."""
    return {name: i for i, name in enumerate(names)}


def add_rank(table: pd.DataFrame, names: List[str], name_col: str = 'Lender') -> pd.DataFrame:
    """Give a Section 3 table a hidden ``_rank`` column, the lender's place by loans in the
    latest year, so the page can cut the table to the top 10, 25, 50 or all."""
    if table is None or table.empty or name_col not in table.columns:
        return table
    out = table.copy()
    ranks = rank_map(names)
    out['_rank'] = out[name_col].map(ranks).fillna(len(names)).astype(int)
    return out


def size_keys(count: int) -> List[str]:
    """The Show menu sizes that are smaller than the list, then 'all'."""
    return [str(n) for n in S3_SIZES if n < count] + ['all']


def names_for_size(names: List[str], key: str) -> List[str]:
    return names if key == 'all' else names[:int(key)]
