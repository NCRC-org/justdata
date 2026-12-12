"""Race and ethnicity data disclosure (Jay Richardson, 2026-12-12).

NCRC measures a race or ethnicity share of HMDA loans as loans in the group
divided by loans WITH race and ethnicity data. Loans with none are left out of
the base and never shown as a row. That is the right basis for comparing
lending with the population. This module says so wherever a race table
appears, with the real count of loans left out, from the same data the table
uses.

- year_rows(): per-year totals and group counts from loan rows.
- disclosure_sentence() and report_sentence(): the sentence under a table.
- excluded_block_frame(): the Excel block "Loans without race and ethnicity data".
- METHODS_PARAGRAPHS: the methods text, shared by the web, PDF and Excel methods.

A figure is never estimated. When a data path has no loans_with_demographic_data
count (the tract summary table carries a placeholder 0), the sentence states the
rule without a number.
"""

from typing import Any, Dict, Iterable, List, Optional, Tuple

RULE = 'Shares are of loans with race and ethnicity data.'
NO_FIGURE = 'Loans with none are excluded.'

METHODS_HEADING = 'Race and ethnicity data'
METHODS_ANCHOR = 'methods-race-data'

EXCEL_BLOCK_TITLE = 'Loans without race and ethnicity data'
EXCEL_HIDE_NOTE = ('The web report and PDF hide groups under 1% of loans. '
                   'This workbook includes every group.')

# What is counted and excluded, why, and the caveat. No vendor is named.
METHODS_PARAGRAPHS = [
    ('Loans with race and ethnicity data are counted. Loans with none are left out of the base for '
     'race and ethnicity shares and are never shown as a group. Each share is the loans in a group '
     'divided by loans with race and ethnicity data.'),
    ('The lending shares and the population shares must describe the same group of people. A lending '
     'share computed over all loans, including those with no race and ethnicity data, is lower for '
     'every group and cannot be compared with the population.'),
    ('The share of loans with no race and ethnicity data varies by lender and by year. A lender with '
     'a high excluded share has a less reliable race and ethnicity share.'),
]

# The groups the HMDA classification produces, in report order: (key, label, loan column).
GROUPS = [
    ('white', 'White', 'white_originations'),
    ('hispanic', 'Hispanic', 'hispanic_originations'),
    ('black', 'Black', 'black_originations'),
    ('asian', 'Asian', 'asian_originations'),
    ('native_american', 'Native American', 'native_american_originations'),
    ('hopi', 'Hawaiian/Pacific Islander', 'hopi_originations'),
    ('multi_racial', 'Multi-Racial', 'multi_racial_originations'),
]
GROUP_KEYS = [g[0] for g in GROUPS]

TOTAL_COL = 'total_originations'
WITH_COL = 'loans_with_demographic_data'


def count_text(n) -> str:
    return f'{int(n):,}'


def percent_text(excluded, total) -> str:
    """"11.8%", or "fewer than 0.1%" when under 0.1%."""
    pct = excluded / total * 100
    if pct < 0.1:
        return 'fewer than 0.1%'
    return f'{pct:.1f}%'


def excluded_clause(total, with_data, phrase: str = 'loans', where: str = 'in this report') -> Optional[str]:
    """"11.8% of loans (2,194) in this report have none and are excluded.", or
    None when there is no figure (no count, no loans, or a count above the total)."""
    try:
        total_n = int(total)
        with_n = int(with_data)
    except (TypeError, ValueError):
        return None
    if total_n <= 0 or with_n < 0 or with_n > total_n:
        return None
    excluded = total_n - with_n
    if excluded == 0:
        none = 'No loans' if phrase == 'loans' else f'None of {phrase}'
        return f'{none} {where} lack race and ethnicity data.'
    pct = percent_text(excluded, total_n)
    lead = pct[0].upper() + pct[1:]
    return f'{lead} of {phrase} ({count_text(excluded)}) {where} have none and are excluded.'


def disclosure_sentence(total, with_data, phrase: str = 'loans', where: str = 'in this report') -> str:
    """The sentence under a race and ethnicity table.

    total: loans in the table's base (all loans). with_data: loans with race and
    ethnicity data. Either may be None when the data path has no such count; the
    sentence then states the rule without a number.
    phrase: what was counted ("loans", "the lender's loans"). where: "in this report".
    """
    clause = excluded_clause(total, with_data, phrase, where)
    return f'{RULE} {clause or NO_FIGURE}'


def _num(value) -> Optional[int]:
    try:
        if value is None or value != value:
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def year_rows(df, years: Iterable[int]) -> List[Dict[str, Any]]:
    """Per-year loan totals, loans with and without race and ethnicity data, and
    the loans in each group, from the same rows a race table is built from.

    A year with no rows is left out (no data, never zero). A year is "available"
    when the rows carry the loans_with_demographic_data count. The tract summary
    path sets that column to a placeholder 0; a year with a 0 count and loans in
    race groups is not available, and no figure is given for it.
    """
    rows: List[Dict[str, Any]] = []
    if df is None or getattr(df, 'empty', True) or 'year' not in df.columns or TOTAL_COL not in df.columns:
        return rows
    for year in sorted(int(y) for y in years):
        ydf = df[df['year'] == year]
        if ydf.empty:
            continue
        total = int(ydf[TOTAL_COL].sum())
        groups = {key: (int(ydf[col].sum()) if col in ydf.columns else 0) for key, _, col in GROUPS}
        with_data = int(ydf[WITH_COL].sum()) if WITH_COL in ydf.columns else None
        available = with_data is not None and not (with_data == 0 and any(groups.values()))
        if with_data is not None and with_data > total:
            available = False
        row = {'year': year, 'total_loans': total, 'available': bool(available)}
        row['loans_with_race_data'] = with_data if available else None
        row['loans_without_race_data'] = (total - with_data) if available else None
        row['pct_without_race_data'] = (round((total - with_data) / total * 100, 2)
                                         if available and total > 0 else None)
        row.update(groups)
        rows.append(row)
    return rows


def totals(rows: Optional[List[Dict[str, Any]]]) -> Tuple[Optional[int], Optional[int]]:
    """(all loans, loans with race and ethnicity data) over the rows, or (None, None)
    when there are no rows or any year has no count."""
    if not rows or not all(r.get('available') for r in rows):
        return None, None
    return (sum(int(r['total_loans']) for r in rows),
            sum(int(r['loans_with_race_data']) for r in rows))


def report_sentence(rows: Optional[List[Dict[str, Any]]], phrase: str = 'loans',
                    where: str = 'in this report') -> str:
    total, with_data = totals(rows)
    return disclosure_sentence(total, with_data, phrase, where)


def latest_year_sentence(rows: Optional[List[Dict[str, Any]]], phrase: str = 'loans') -> str:
    """The sentence for the latest year only (a table built from one year)."""
    if not rows:
        return disclosure_sentence(None, None, phrase)
    last = max(rows, key=lambda r: r['year'])
    return disclosure_sentence(last['total_loans'], last.get('loans_with_race_data'), phrase,
                               f"in {last['year']}")


def disclosure(rows: Optional[List[Dict[str, Any]]], phrase: str = 'loans',
               where: str = 'in this report') -> Dict[str, Any]:
    """What a report stores for its race tables: the rows and the sentence."""
    return {'rows': rows or [], 'text': report_sentence(rows, phrase, where)}


def rows_from_lender_table(rows: Iterable[Dict[str, Any]]) -> Optional[Dict[str, int]]:
    """Totals from a lenders-as-rows race table (the page's _share_base column).
    Returns {'total': n, 'with_data': n}, or None when any row lacks the figure."""
    total = with_data = 0
    seen = False
    for r in rows:
        t = _num(str(r.get('Total Loans', '')).replace(',', '') or None)
        w = _num(r.get('_share_base'))
        if t is None or w is None or r.get('_has_race_count') is False:
            return None
        total += t
        with_data += w
        seen = True
    return {'total': total, 'with_data': with_data} if seen else None


def rows_to_frame(rows: Optional[List[Dict[str, Any]]]):
    """Loan rows (one per year) rebuilt from year_rows(), for a report that no
    longer holds its raw data: the Excel race table can be written from this
    with every group. The with-data column is left out when any year has no
    count, so the table never uses a made-up base."""
    import pandas as pd
    rows = rows or []
    data = {'year': [r['year'] for r in rows], TOTAL_COL: [r['total_loans'] for r in rows]}
    if rows and all(r.get('available') for r in rows):
        data[WITH_COL] = [r['loans_with_race_data'] for r in rows]
    for key, _, col in GROUPS:
        data[col] = [r.get(key, 0) for r in rows]
    return pd.DataFrame(data)


def excluded_block_frame(rows: Optional[List[Dict[str, Any]]]):
    """The Excel block "Loans without race and ethnicity data", by year, as a
    DataFrame of real numbers. A year with no count has blank cells (not a
    guess). An "All years" row is added when every year has a count."""
    import pandas as pd
    cols = ['Year', 'Total loans', 'Loans with race and ethnicity data',
            'Loans without race and ethnicity data', 'Percent of all loans without race and ethnicity data (%)']
    data = []
    for r in rows or []:
        data.append([r['year'], r['total_loans'], r.get('loans_with_race_data'),
                     r.get('loans_without_race_data'), r.get('pct_without_race_data')])
    total, with_data = totals(rows)
    if rows and len(rows) > 1 and total is not None and total > 0:
        data.append(['All years', total, with_data, total - with_data,
                     round((total - with_data) / total * 100, 2)])
    return pd.DataFrame(data, columns=cols).astype(object).where(lambda d: d.notna(), None)
