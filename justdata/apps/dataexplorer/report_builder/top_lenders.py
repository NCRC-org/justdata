"""The ten lenders with the most loans, with a fixed order for ties."""
from typing import List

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
