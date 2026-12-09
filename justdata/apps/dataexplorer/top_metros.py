"""Top metros for the DataExplorer Lender Report (Section 1).

Lenders differ: a national lender spreads loans across hundreds of metros,
while most lenders do nearly all their lending in two or three. A fixed top 10
padded the table with metros holding a handful of loans. Rule (Jay, 2026-12-02):

  * show each metro holding at least MIN_SHARE of the lender's loans (1%, the
    same threshold as the wizard's "Loan CBSAs" geography), up to MAX_ROWS;
  * if no metro reaches the threshold (a very dispersed lender), show the
    MAX_ROWS largest metros instead;
  * then one "All other metros" row and one "Non-metro areas" row, so every
    loan is accounted for and concentration is visible.

The Excel "All Metros" sheet still lists every metro.
"""
from justdata.shared.utils.geo_data import place_label
from typing import Any, Dict, List

import pandas as pd

MIN_SHARE = 0.01
MAX_ROWS = 10
NON_METRO_CODE = '99999'

PURPOSES = (('home_purchase', 'purchase'), ('refinance', 'refinance'), ('home_equity', 'equity'))


def _counts(frames: Dict[str, pd.DataFrame], mask_fn) -> Dict[str, int]:
    out = {}
    for key, df in frames.items():
        out[key] = int(df.loc[mask_fn(df), 'total_originations'].sum()) if not df.empty else 0
    return out


def build_top_metros(metros_df: pd.DataFrame, min_share: float = MIN_SHARE,
                     max_rows: int = MAX_ROWS) -> List[Dict[str, Any]]:
    """metros_df needs cbsa_code, cbsa_name, total_originations and loan purpose
    columns (as filter_df_by_loan_purpose expects). Returns display rows with
    row_type 'metro', 'other' or 'nonmetro'."""
    from justdata.apps.dataexplorer.report_builder import filter_df_by_loan_purpose

    if metros_df is None or metros_df.empty or 'cbsa_code' not in metros_df.columns:
        return []
    df = metros_df.copy()
    df['cbsa_code'] = df['cbsa_code'].astype('string')
    is_nonmetro = df['cbsa_code'].isna() | (df['cbsa_code'] == NON_METRO_CODE)
    df['_bucket'] = df['cbsa_code'].where(~is_nonmetro, NON_METRO_CODE)

    frames = {'all_loans': filter_df_by_loan_purpose(df, 'all')}
    for key, purpose in PURPOSES:
        frames[key] = filter_df_by_loan_purpose(df, purpose)
    all_df = frames['all_loans']
    grand_total = float(all_df['total_originations'].sum()) if not all_df.empty else 0.0
    if grand_total <= 0:
        return []

    metro = all_df[all_df['_bucket'] != NON_METRO_CODE]
    totals = metro.groupby('_bucket')['total_originations'].sum().sort_values(ascending=False)
    names = metro.groupby('_bucket')['cbsa_name'].first()
    qualifying = [c for c, n in totals.items() if n / grand_total >= min_share]
    shown = (qualifying or list(totals.index))[:max_rows]

    def row(row_type, name, code, mask_fn, extra=None):
        counts = _counts(frames, mask_fn)
        r = {'row_type': row_type, 'cbsa_code': code, 'cbsa_name': name,
             'share_pct': round(counts['all_loans'] / grand_total * 100, 1), **counts}
        if extra:
            r.update(extra)
        return r

    rows = [row('metro', place_label(names.get(code) or code), str(code), lambda d, c=code: d['_bucket'] == c) for code in shown]
    other_codes = [c for c in totals.index if c not in shown]
    if other_codes:
        rows.append(row('other', f'All other metros ({len(other_codes)})', None,
                        lambda d: d['_bucket'].isin(other_codes), {'metro_count': len(other_codes)}))
    if (all_df['_bucket'] == NON_METRO_CODE).any():
        rows.append(row('nonmetro', 'Non-metro areas', None, lambda d: d['_bucket'] == NON_METRO_CODE))
    return [r for r in rows if r['all_loans'] > 0]


def build_county_view(subject_df: pd.DataFrame, selected_counties: List[Dict[str, str]],
                      national_total: float = None) -> Dict[str, Any]:
    """County breakdown for a single-metro ("custom") Lender Report.

    selected_counties: [{'geoid5', 'name'}] in the wizard's order. Every selected
    county gets a row, including counties with no loans (a zero means the lender
    is not lending there). Shares are of the lender's loans in the selected area.
    national_total: the lender's loans everywhere (same filters), for the
    "this area holds X% of the lender's loans" context line; None if unknown.
    """
    from justdata.apps.dataexplorer.report_builder import filter_df_by_loan_purpose

    frames = {'all_loans': filter_df_by_loan_purpose(subject_df, 'all') if subject_df is not None else pd.DataFrame()}
    for key, purpose in PURPOSES:
        frames[key] = filter_df_by_loan_purpose(subject_df, purpose) if subject_df is not None else pd.DataFrame()
    for key, df in frames.items():
        if not df.empty:
            df['_geo'] = df['geoid5'].astype(str).str.zfill(5)

    area_total = float(frames['all_loans']['total_originations'].sum()) if not frames['all_loans'].empty else 0.0
    rows = []
    for c in selected_counties or []:
        geo = str(c.get('geoid5', '')).zfill(5)
        counts = _counts(frames, lambda d, g=geo: d['_geo'] == g)
        rows.append({'row_type': 'county', 'geoid5': geo, 'name': c.get('name') or geo,
                     'share_pct': round(counts['all_loans'] / area_total * 100, 1) if area_total else None, **counts})
    rows.sort(key=lambda r: r['all_loans'], reverse=True)
    area_share = round(area_total / national_total * 100, 1) if national_total else None
    return {'rows': rows, 'area_loans': int(area_total),
            'national_loans': int(national_total) if national_total else None,
            'area_share_of_national_pct': area_share}
