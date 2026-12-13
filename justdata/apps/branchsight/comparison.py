"""BranchSight Section 2: County, Metro, State and National Comparison
(Jay, 2026-12-10).

The county's branches in the latest SOD year beside the rest of its metro
area, its state and the nation, on the code the three Sight apps share
(shared/reporting/area_comparison.py and friends). The sums come from one
BigQuery query (data_utils.area_comparison_sql); this module turns them into
the table rows, the fixed lead-in, the caption, the Methods text and the
Excel sheet.

Rows (decided by Jay): total branches, then each area's share of its
branches in Table 1's three tract types. The flags are Table 1's (br_lmi,
br_minority), so the county column equals Table 1's latest year divided by
its total. No deposits rows: the FDIC books deposits where each bank chooses.

report_data['comparison'] holds {'rows', 'metro', 'dc', 'year',
'baseline_year', 'place', 'intro', 'caption'}; it is stored with the tables
(analysis_cache.extract_sections) and read by the page, PDF, Excel and the
narrative, including the deferred rebuild.
"""

from typing import Any, Dict, List, Optional

from justdata.shared.reporting.area_comparison import (
    change_column, column, comparison_wording, metro_info, order_columns, ordered_rows)
from justdata.shared.utils.geo_data import is_dc, place_label

SECTION = 2
TOTAL = 'Total Branches'
LMI_WHITE = 'Branches in LMI, Majority-White Tracts (% of Branches)'
MMCT_MUI = 'Branches in Majority-Minority, Middle- and Upper-Income Tracts (% of Branches)'
BOTH = 'Branches in LMI and Majority-Minority Tracts (% of Branches)'
# Row label -> (Table 1 variable, query column suffix)
ROWS = ((TOTAL, 'Total Branches', 'total'),
        (LMI_WHITE, 'LMI Only Branches', 'lmi_only'),
        (MMCT_MUI, 'MMCT Only Branches', 'mmct_only'),
        (BOTH, 'Both LMICT/MMCT Branches', 'both'))

SOURCE = 'FDIC Summary of Deposits, with FFIEC census tract income and minority data'
UNCLASSIFIED = ("Branches in census tracts with no FFIEC income level are not counted as LMI, so they count "
                "in the total only, or in the majority-minority row when their tract is majority-minority, "
                "as in Section 1.")
DC_RULE = 'DC is its own state, so it has no State column.'


def _num(v) -> Optional[float]:
    try:
        return None if v is None or v == '' else float(str(v).replace(',', ''))
    except (TypeError, ValueError):
        return None


def _share(part, total) -> Optional[float]:
    p, t = _num(part), _num(total)
    return p / t * 100 if p is not None and t else None


def _r1(v) -> Optional[float]:
    return None if v is None else round(v, 1)


def wording(dc: bool, metro: Optional[Dict]) -> Dict[str, str]:
    """The shared wording with the section number."""
    w = dict(comparison_wording(dc, metro, 'DC' if dc else 'this county'))
    w['title'] = f'Section {SECTION}: ' + w['title']
    return w


def lead_in(place: str, dc: bool, metro: Optional[Dict], year: int, baseline_year: Optional[int]) -> str:
    """The fixed text above the table, written by code (always true)."""
    w = comparison_wording(dc, metro, 'DC' if dc else 'this county')
    whose = 'DC’s' if dc else 'the county’s'
    mid = place + (',' if ',' in place else '')
    parts = [f"This table compares bank branches in {mid} with {w['areas']} in {year}"
             + (' (DC is its own state).' if dc else '.')]
    if w['metro_note']:
        parts.append(w['metro_note'])
    parts.append(w['scope_note'])
    parts.append(f"{TOTAL} counts every branch in each area. The other three rows give each area’s share of "
                 "its branches in low- or moderate-income (LMI) tracts that are majority-White, in "
                 "majority-minority tracts that are middle- or upper-income and in tracts that are both LMI "
                 "and majority-minority.")
    if baseline_year and baseline_year != year:
        parts.append(f"Change is {whose} change since {baseline_year}, in percent for the total and in "
                     "percentage points for the shares.")
    parts.append(UNCLASSIFIED)
    parts.append(f"Source: {SOURCE}.")
    return ' '.join(parts)


BASES = "Rows below Total Branches are shares of each area's branches."


def caption(metro_note: str) -> str:
    return (f"Source: {SOURCE}, compiled by NCRC. {BASES} " + (metro_note or '')).strip()


def build_comparison(sums: Dict[str, Any], summary_rows: List[Dict[str, Any]], years: List[int],
                     county: str, geoid5: str) -> Optional[Dict[str, Any]]:
    """The comparison for one county from the query's row and Table 1's rows,
    or None when the query returned nothing."""
    if not sums:
        return None
    years = sorted(int(y) for y in years)
    year, first = years[-1], years[0]
    dc = str(geoid5).zfill(5) == '11001' or is_dc(county)
    metro = metro_info(sums, 'metro_total')
    by_var = {str(r.get('Variable')): r for r in summary_rows or []}
    change_col = change_column(first) if first != year else None
    first_total = _num((by_var.get('Total Branches') or {}).get(str(first)))
    rows = []
    for label, var, key in ROWS:
        row: Dict[str, Any] = {'Metric': label}
        areas = ['county'] + (['metro'] if metro else []) + ([] if dc else ['state']) + ['national']
        for area in areas:
            name = {'county': 'County', 'metro': 'Metro', 'state': 'State', 'national': 'National'}[area]
            total = sums.get(f'{area}_total')
            if area == 'county' and not _num(total):
                total = None   # no branch rows for the county in this year: no data, as in Section 1
            row[column(name, year)] = (None if total is None else int(_num(total))) if key == 'total' \
                else _r1(_share(sums.get(f'{area}_{key}'), total))
        if change_col:
            if key == 'total':
                now = _num(sums.get('county_total'))
                row[change_col] = _r1((now - first_total) / first_total * 100) \
                    if now is not None and first_total else None
            else:
                then = _share((by_var.get(var) or {}).get(str(first)), first_total)
                now = _share(sums.get(f'county_{key}'), sums.get('county_total'))
                row[change_col] = _r1(now - then) if now is not None and then is not None else None
        rows.append({c: row[c] for c in order_columns(list(row), change_col, year, include_state=not dc)})
    # The county's values by year, for the change column's sparkline: Table 1's
    # own counts and shares (Jay, 2026-12-10).
    totals = [_num((by_var.get('Total Branches') or {}).get(str(y))) for y in years]
    trend = {label: (totals if key == 'total' else
                     [_share((by_var.get(var) or {}).get(str(y)), t) for y, t in zip(years, totals)])
             for label, var, key in ROWS}
    place = place_label(county)
    w = comparison_wording(dc, metro, 'DC' if dc else 'this county')
    return {'rows': rows, 'metro': metro, 'dc': dc, 'year': year, 'baseline_year': first, 'place': place,
            'trend': trend, 'trend_years': years,
            'intro': lead_in(place, dc, metro, year, first), 'caption': caption(' '.join(x for x in (w['metro_note'], w['scope_note']) if x))}


def county_branches(comparison: Optional[Dict[str, Any]]) -> Optional[int]:
    """The county's branch count in the latest year (the small-sample n)."""
    for row in (comparison or {}).get('rows') or []:
        if row.get('Metric') == TOTAL:
            for k, v in row.items():
                if str(k).startswith('County ('):
                    return int(v) if v is not None else None
    return None


# Methods text (page, PDF and Excel). NCRC style: no Oxford comma.
METHODS = [
    ('County, Metro, State and National Comparison',
     'Section 2 sets the county beside the rest of its metro area, its state and the nation in the latest '
     'Summary of Deposits year. It shows the total number of branches and each area’s share of its '
     'branches in the three tract types of Section 1, with the same flags, so the county column equals '
     'Section 1’s latest year. Change is the county’s change since the first year: percent for the '
     'total, percentage points for the shares. Deposits are not compared, because banks book deposits at '
     'the office they choose. ' + UNCLASSIFIED),
    ('Metro',
     'The other counties of the county’s core-based statistical area (metro or micropolitan area), '
     'not counting the county itself. A county outside any metro or micropolitan area, or alone in one, '
     'has no metro column. Connecticut old counties and planning regions are compared only with others of '
     'the same kind, with branches placed by census tract.'),
    ('Washington, DC', 'DC is its own state, so its comparison has no State column.'),
]


# ---- Excel ------------------------------------------------------------------

PP_FORMAT = '+0.0"pp";-0.0"pp";0.0"pp"'
PCT_CHANGE_FORMAT = '+0.0"%";-0.0"%";0.0"%"'
SHARE_FORMAT = '0.0"%"'
COUNT_FORMAT = '#,##0'


def add_comparison_sheet(excel_path: str, report_data: Dict[str, Any]) -> None:
    """The Section 2 sheet in the shared column order, after Section 1, with
    number formats, and its lines on the Notes sheet."""
    comp = (report_data or {}).get('comparison') or {}
    rows = ordered_rows(comp.get('rows') or [])
    if not rows:
        return
    from openpyxl import load_workbook
    from openpyxl.styles import Font
    wb = load_workbook(excel_path)
    name = f"Section {SECTION}- Comparison ({comp.get('year')})"[:31]
    ws = wb.create_sheet(name)
    after = next((i for i, s in enumerate(wb.sheetnames) if s.startswith('Section 1')), None)
    if after is not None:
        wb.move_sheet(ws, offset=after + 1 - wb.sheetnames.index(name))
    headers = list(rows[0].keys())
    for c, h in enumerate(headers, start=1):
        ws.cell(row=1, column=c, value=str(h).replace('% Change', 'Change')).font = Font(bold=True)
    for r, row in enumerate(rows, start=2):
        metric = str(row.get('Metric', ''))
        share = '%' in metric
        for c, h in enumerate(headers, start=1):
            v = row.get(h)
            cell = ws.cell(row=r, column=c, value=v if v is not None else ('—' if c > 1 else v))
            if c == 1 or not isinstance(v, (int, float)):
                continue
            if str(h).startswith('% Change'):
                cell.number_format = PP_FORMAT if share else PCT_CHANGE_FORMAT
            else:
                cell.number_format = SHARE_FORMAT if share else COUNT_FORMAT
    ws.cell(row=len(rows) + 3, column=1, value=comp.get('caption') or '')
    ws.column_dimensions['A'].width = 70
    for col in 'BCDEF':
        ws.column_dimensions[col].width = 16

    if 'Notes' in wb.sheetnames:
        notes = wb['Notes']
        w = comparison_wording(bool(comp.get('dc')), comp.get('metro'), 'DC' if comp.get('dc') else 'this county')
        r = notes.max_row + 2
        lines = [('County Comparison (Section 2)', ''),
                 ('Compared with:', f"{w['areas']}, {comp.get('year')}" + (' (DC is its own state)' if comp.get('dc') else '')),
                 ('Metro:', w['metro_note'] or 'No metro column: the county is outside any metro or micropolitan area, or alone in one.'),
                 ('Scope:', w['scope_note']),
                 ('Tract rows:', 'Share of each area’s branches, on Section 1’s tract flags. ' + UNCLASSIFIED),
                 ('Source:', SOURCE)]
        for i, (label, value) in enumerate(lines):
            notes.cell(row=r + i, column=1, value=label)
            notes.cell(row=r + i, column=2, value=value)
        notes.cell(row=r, column=1).font = Font(bold=True, size=12)
    wb.save(excel_path)
