"""Section 3: the county beside the rest of its metro area, its state and the
nation (Jay, 2026-12-10), on the comparison the three Sight apps share
(shared/reporting/area_comparison.py and its PDF, page and narrative parts).

Rows, decided by Jay: total loans; the share of loans to each of the seven
race and ethnicity groups Section 1 uses; the share to low- and
moderate-income borrowers (Section 2 Table 1); the share in low- and
moderate-income census tracts (Table 2); the share in majority-minority census
tracts (Table 3). Every figure is the report's latest year and follows the
run's selections. BigQuery sums the loans for all four areas in one scan
(data_utils.comparison_sql), with mortgage_report.sql's own conditions, and
the shares here divide them as Sections 1 and 2 do, so the county column is
those sections' latest year. Change is the county's change since the first
year: percent for the total, percentage points for a share.
"""

from typing import Any, Dict, List, Optional

import pandas as pd

from justdata.shared.reporting.area_comparison import (
    change_column, column, comparison_wording as _shared_wording, metro_info, order_columns, ordered_rows)
from justdata.shared.utils import race_disclosure as race_data
from justdata.shared.utils.geo_data import is_dc, place_label
from justdata.shared.utils.no_data import is_missing

TOTAL = 'Total Loans'
RACE_BASE = '(% of Loans with Demographic Data)'
# (row label, numerator columns, base column); 'total' is every loan. Race
# groups in Section 1's labels; their base is loans with race or ethnicity
# data, all loans when none have it (demographics.py). The LMI rows add low
# and moderate, as Section 2's tables do.
SHARE_ROWS = (
    (f'Hispanic {RACE_BASE}', ('hispanic_originations',), 'loans_with_demographic_data'),
    (f'Black {RACE_BASE}', ('black_originations',), 'loans_with_demographic_data'),
    (f'Asian {RACE_BASE}', ('asian_originations',), 'loans_with_demographic_data'),
    (f'White {RACE_BASE}', ('white_originations',), 'loans_with_demographic_data'),
    (f'Native American {RACE_BASE}', ('native_american_originations',), 'loans_with_demographic_data'),
    (f'Hawaiian/Pacific Islander {RACE_BASE}', ('hopi_originations',), 'loans_with_demographic_data'),
    (f'Multi-Racial {RACE_BASE}', ('multi_racial_originations',), 'loans_with_demographic_data'),
    ('Low to Moderate Income Borrowers (% of Loans with Reported Income)',
     ('low_income_borrower_reported_originations', 'moderate_income_borrower_reported_originations'),
     'income_reported_originations'),
    ('Low to Moderate Income Census Tracts (% of Loans)',
     ('low_income_tract_originations', 'moderate_income_tract_originations'), 'total'),
    ('Majority Minority Census Tracts (% of Loans)', ('mmct_originations',), 'total'),
)
LABELS = [TOTAL] + [r[0] for r in SHARE_ROWS]

PURPOSE_TEXT = {'purchase': 'home purchase loans', 'refinance': 'refinance and cash-out refinance loans',
                'equity': 'home equity loans'}


# The Methods paragraph, the same on the page, in the PDF and in Excel.
COMPARISON_METHOD = (
    'Section 3 sets the county beside the rest of its metro area, its state and the nation for the report\'s '
    'latest year. Every column counts the same loans as Sections 1 and 2, with the same selections (loan '
    'purpose, originations only, owner-occupied, site-built, 1-4 units, no reverse mortgages) and the same '
    'definitions of race and ethnicity, borrower income, tract income and majority-minority tracts, so the '
    'county column matches those sections\' latest year. Metro is the rest of the county\'s metro or '
    'micropolitan area (its Core Based Statistical Area): every other county in it, not counting the county '
    'itself. A county outside any metro or micropolitan area, or alone in one, has no Metro column. In '
    'Connecticut, planning regions are compared with planning regions. The District of Columbia is its own '
    'state, so a DC report has no State column. National covers every loan in the HMDA data. Change is the '
    'county\'s own change since the first year: percent for total loans, percentage points for shares.'
)


def comparison_wording(dc: bool, metro: Optional[Dict], place_text: str = 'the county') -> Dict[str, str]:
    """LendSight's Section 3 wording: the shared wording, numbered."""
    w = dict(_shared_wording(dc, metro, place_text))
    w['title'] = 'Section 3: ' + w['title']
    return w


def _base(sums: Dict[str, Any], base: str) -> float:
    total = float(sums.get('total') or 0)
    if base == 'total':
        return total
    n = float(sums.get(base) or 0)
    # No loan with race or ethnicity data: the base is zero and the share is a
    # dash, never 0% of all loans.
    return n


def shares(sums: Dict[str, Any]) -> Dict[str, Optional[float]]:
    """{row label: value} from one area's loan counts: the total, then each
    share in percent (None when its base is zero)."""
    out = {TOTAL: int(sums.get('total') or 0)}
    for label, nums, base in SHARE_ROWS:
        b = _base(sums, base)
        out[label] = sum(float(sums.get(c) or 0) for c in nums) / b * 100 if b > 0 else None
    return out


def bases(sums: Dict[str, Any]) -> Dict[str, int]:
    """{row label: loans the row rests on}, for the 30-loan rule."""
    out = {TOTAL: int(sums.get('total') or 0)}
    for label, _, base in SHARE_ROWS:
        out[label] = int(_base(sums, base))
    return out


def area_sums(row: Dict[str, Any], area: str) -> Dict[str, Any]:
    """One area's counts from the comparison query's row, keyed like the
    template's columns ('total' for every loan)."""
    prefix = f'{area}_'
    return {k[len(prefix):]: v for k, v in row.items() if k.startswith(prefix)}


def frame_sums(df: Optional[pd.DataFrame], year: int) -> Dict[str, Any]:
    """The same counts summed from the report's own rows for one year (the
    first year, for the change column)."""
    if df is None or not isinstance(df, pd.DataFrame) or df.empty or 'year' not in df.columns:
        return {}
    ydf = df[pd.to_numeric(df['year'], errors='coerce') == int(year)]
    if ydf.empty:
        return {}
    out = {'total': pd.to_numeric(ydf['total_originations'], errors='coerce').fillna(0).sum()}
    for _, nums, base in SHARE_ROWS:
        for c in nums + (base,):
            if c != 'total' and c in ydf.columns:
                out[c] = pd.to_numeric(ydf[c], errors='coerce').fillna(0).sum()
    return out


def comparison_rows(row: Dict[str, Any], first_sums: Dict[str, Any], first_year: int, last_year: int,
                    dc: bool, metro: Optional[Dict]) -> List[Dict[str, Any]]:
    """The table: Metric, Change, County, Metro (when there is one), State
    (not for DC) and National, in the shared column order."""
    areas = {'County': shares(area_sums(row, 'county')), 'State': shares(area_sums(row, 'state')),
             'National': shares(area_sums(row, 'national'))}
    if metro:
        areas['Metro'] = shares(area_sums(row, 'metro'))
    first = shares(first_sums) if first_sums and first_year != last_year else {}
    change_col = change_column(first_year) if first else None
    out = []
    for label in LABELS:
        r = {'Metric': label}
        last_v, first_v = areas['County'].get(label), first.get(label)
        if change_col:
            if is_missing(last_v) or is_missing(first_v):
                r[change_col] = None
            elif label == TOTAL:
                r[change_col] = (last_v - first_v) / first_v * 100 if first_v else None
            else:
                r[change_col] = last_v - first_v
        for area, values in areas.items():
            r[column(area, last_year)] = values.get(label)
        cols = order_columns(list(r.keys()), change_col, last_year, include_state=not dc)
        out.append({c: r[c] for c in cols})
    return out


def _purposes(loan_purpose) -> str:
    chosen = [p for p in (loan_purpose or []) if p in PURPOSE_TEXT]
    if not chosen or set(chosen) == set(PURPOSE_TEXT):
        return 'home purchase, refinance and home equity loans'
    names = [PURPOSE_TEXT[p] for p in PURPOSE_TEXT if p in chosen]
    return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]


def comparison_intro(county: str, last_year: int, first_year: int, loan_purpose, metro: Optional[Dict]) -> str:
    """The lead-in above the table. Fixed text written by code, so always
    true: what is compared, the year, the selections, what Metro means, DC's
    rule and the source. Washington, DC on first mention, DC after."""
    dc = is_dc(county)
    place = place_label(county)
    words = comparison_wording(dc, metro, 'DC' if dc else 'this county')
    who = 'DC' if dc else 'the county'
    parts = [f"This table compares home lending in {place}{',' if ',' in place else ''} in {last_year} with "
             f"{words['areas']}." + (" DC is its own state, so the table has no state column." if dc else ''),
             f"Every column counts the same loans as the rest of this report, {_purposes(loan_purpose)} that "
             "lenders made on owner-occupied, site-built homes with 1 to 4 units, not counting reverse mortgages."]
    if words['metro_note']:
        parts.append(words['metro_note'])
    parts.append(words['scope_note'])
    if first_year != last_year:
        parts.append(f"Change is {who}'s own change since {first_year}, in percent for total loans and in "
                     "percentage points for each share.")
    parts.append("Source: HMDA data, with census tract income and minority status from FFIEC census tract data.")
    return ' '.join(parts)


# The bases of the share rows, stated in the table's source line, since the
# row names no longer carry them (Jay, 2026-12-10).
BASES = ("Race and ethnicity shares are of loans with race or ethnicity data; the low- and moderate-income (LMI) "
         "borrower share is of loans with reported income above zero; census tract shares are of all loans.")


def trend_by_year(row: Dict[str, Any], raw_df: Optional[pd.DataFrame], years: List[int]) -> Dict[str, List]:
    """{row label: the county's value in each year}, for the sparkline. Earlier
    years come from the report's own rows (frame_sums), the last from the
    comparison query, so the line ends on the table's County figure."""
    per_year = [shares(frame_sums(raw_df, y)) if raw_df is not None else {} for y in years[:-1]]
    per_year.append(shares(area_sums(row, 'county')))
    return {label: [None if is_missing(v.get(label)) else v.get(label) for v in per_year] for label in LABELS}


def race_text(row: Dict[str, Any], metro: Optional[Dict], dc: bool) -> str:
    """The sentence under the Section 3 table: race and ethnicity shares are of
    loans with race and ethnicity data, with the loans left out for each column
    the comparison query counted (county, then metro, state and nation). A
    column with no usable count is left out of the sentence, never estimated."""
    from justdata.shared.utils.race_disclosure import disclosure_sentence, excluded_clause
    sums = {a: area_sums(row, a) for a in ('county', 'metro', 'state', 'national')}

    def figure(area):
        return excluded_clause(sums[area].get('total'), sums[area].get('loans_with_demographic_data'),
                               'loans', '')

    county = disclosure_sentence(sums['county'].get('total'), sums['county'].get('loans_with_demographic_data'),
                                 'loans', 'in the county')
    if figure('county') is None:
        return county.replace('Loans with none are excluded.', 'Loans with none are excluded for the county column.')
    parts = []
    for area, name, shown in (('metro', 'the rest of the metro area', bool(metro)), ('state', 'the state', not dc),
                              ('national', 'the nation', True)):
        if not shown or figure(area) is None:
            continue
        total, with_data = int(sums[area]['total']), int(sums[area]['loans_with_demographic_data'])
        excluded = total - with_data
        if excluded == 0:
            parts.append(f'none in {name}')
        else:
            from justdata.shared.utils.race_disclosure import count_text, percent_text
            parts.append(f'{percent_text(excluded, total)} ({count_text(excluded)}) in {name}')
    if not parts:
        return county
    return county + ' The share without the data is ' + ', '.join(parts[:-1]) + (' and ' if len(parts) > 1 else '') + parts[-1] + '.'


def build_comparison(row: Optional[Dict[str, Any]], raw_df: Optional[pd.DataFrame], county: str,
                     years: List[int], loan_purpose) -> Dict[str, Any]:
    """report_data entries for Section 3: 'comparison' (the rows) and
    'comparison_info' (metro, DC, wording, lead-in and the county's bases).
    Empty when the query returned nothing."""
    if not row or not int(row.get('county_total') or 0):
        return {}
    ys = sorted(int(y) for y in years)
    first, last = ys[0], ys[-1]
    dc = is_dc(county)
    metro = metro_info(row, 'metro_total')
    words = comparison_wording(dc, metro, 'DC' if dc else 'this county')
    return {
        'comparison': comparison_rows(row, frame_sums(raw_df, first), first, last, dc, metro),
        'comparison_info': {
            'year': last, 'first_year': first, 'dc': dc, 'metro': metro, 'county': place_label(county),
            'title': words['title'], 'metro_label': words['metro_label'], 'metro_note': words['metro_note'], 'scope_note': words['scope_note'],
            'areas': words['areas'], 'intro': comparison_intro(county, last, first, loan_purpose, metro),
            'bases': BASES,
            'race_text': race_text(row, metro, dc),
            'county_n': bases(area_sums(row, 'county')),
            # The county's values by year, for the change column's sparkline:
            # the report's own rows for earlier years, the query for the last.
            'trend': trend_by_year(row, raw_df, ys),
        },
    }


def _county_geoid(rows: List[Dict[str, Any]]) -> Optional[str]:
    """The county's geoid5 as its loan rows carry it (the most common one)."""
    counts: Dict[str, int] = {}
    for r in rows or []:
        g = r.get('geoid5')
        if g:
            counts[str(g).zfill(5)] = counts.get(str(g).zfill(5), 0) + 1
    return max(counts, key=counts.get) if counts else None


def start_comparison(counties: List[str], rows: List[Dict[str, Any]], year: int, loan_purpose):
    """Start the comparison query in the background, so it runs while the
    Census and HUD data load. None for a report of more than one county (the
    comparison sets one county beside its surroundings)."""
    if len(counties or []) != 1:
        return None
    geoid5 = _county_geoid(rows)
    if not geoid5:
        return None
    try:
        from concurrent.futures import ThreadPoolExecutor
        from justdata.apps.lendsight.data_utils import execute_comparison_query
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(execute_comparison_query, counties[0], geoid5, int(year), loan_purpose)
        pool.shutdown(wait=False)
        return future
    except Exception as e:
        print(f"[WARNING] County comparison not started: {type(e).__name__}: {e}", flush=True)
        return None


def finish_comparison(job, raw_df: Optional[pd.DataFrame], counties: List[str], years: List[int],
                      loan_purpose) -> Dict[str, Any]:
    """The report_data entries for Section 3 once the query is back, or
    nothing: a failed comparison leaves the section out, never the report."""
    if job is None:
        return {}
    try:
        return build_comparison(job.result(timeout=120), raw_df, counties[0], years, loan_purpose)
    except Exception as e:
        print(f"[WARNING] County comparison left out: {type(e).__name__}: {e}", flush=True)
        return {}


# ---- display, Excel ------------------------------------------------------------

def format_cell(metric: str, col: str, value) -> str:
    """An area cell: the total as a whole number, shares in percent to one
    decimal (small shares are shown; they are shares of all loans)."""
    from justdata.shared.utils.no_data import NO_DATA
    if is_missing(value):
        return NO_DATA
    return f"{float(value):.1f}%" if '%' in metric else f"{int(round(float(value))):,}"


PP_FORMAT = '+0.0"pp";-0.0"pp";0.0"pp"'
PCT_CHANGE_FORMAT = '+0.0"%";-0.0"%";0.0"%"'


def write_comparison_sheet(workbook, report_data: Dict[str, Any], index: int, sheet_name: str) -> bool:
    """The Section 3 sheet: the table in the shared column order with number
    formats, then a notes line with the lead-in and the metro note."""
    from openpyxl.styles import Alignment, Font, PatternFill
    rows = report_data.get('comparison') or []
    if isinstance(rows, pd.DataFrame):
        rows = rows.to_dict('records')
    rows = ordered_rows(rows)
    if not rows:
        return False
    info = report_data.get('comparison_info') or {}
    ws = workbook.create_sheet(sheet_name, index)
    headers = [c.replace('% Change', 'Change') if str(c).startswith('% Change') else c for c in rows[0].keys()]
    for c, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.fill = PatternFill(start_color='003366', end_color='003366', fill_type='solid')
        cell.font = Font(bold=True, color='FFFFFF')
        cell.alignment = Alignment(horizontal='center', vertical='center')
    for r, row in enumerate(rows, start=2):
        metric = str(row.get('Metric', ''))
        for c, (key, value) in enumerate(row.items(), start=1):
            cell = ws.cell(row=r, column=c, value=None if is_missing(value) else value)
            if c == 1 or is_missing(value):
                continue
            if str(key).startswith('% Change'):
                cell.number_format = PP_FORMAT if '%' in metric else PCT_CHANGE_FORMAT
            else:
                cell.number_format = '0.0' if '%' in metric else '#,##0'
    notes = [info.get('intro', ''), info.get('race_text') or race_data.disclosure_sentence(None, None)]
    note_row = len(rows) + 3
    for i, text in enumerate(n for n in notes if n):
        ws.cell(row=note_row + i, column=1, value=('Note: ' + text))
    return True
