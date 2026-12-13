"""County comparison with the rest of its metro, its state and the nation.

Shared by BizSight, LendSight and BranchSight so the three comparison tables
cannot drift apart (Jay, 2026-12-10). One definition each of:

- the rest of the metro: every other county in the subject county's CBSA
  (metro or micro area), summed in BigQuery by the app's own query. A county
  outside a CBSA, or alone in its CBSA, gets no metro column. Connecticut old
  counties and planning regions are kept apart (same `antiquated` flag), so no
  area is counted twice;
- the column order: Change, County, Metro, State, National. DC is its own
  state, so it has no State column;
- the wording: section title, the areas compared and the note naming the
  metro. The page script (area_comparison.js) mirrors comparison_wording.

The page and PDF tables are in area_comparison.js and
shared/pdf/area_comparison_table.py; the narrative facts and claims in
shared/analysis/narrative/area_compare.py.
"""

from typing import Dict, List, Optional

AREAS = ('County', 'Metro', 'State', 'National')
CBSA_TABLE = 'shared.cbsa_to_county'


def column(area: str, year) -> str:
    """The comparison column for an area and year, e.g. "Metro (2025)"."""
    return f'{area} ({year})'


def change_column(baseline_year) -> str:
    return f'% Change Since {baseline_year}'


def metro_ctes(project_id: str, geoid5: str) -> str:
    """WITH clause naming the subject county's CBSA (`subject`) and the other
    counties in it (`members`, one `geoid5` per county, five digits).

    The caller appends its own aggregate over the counties in `members` and
    selects METRO_SELECT's columns, so metro_info() can read the row."""
    g5 = str(geoid5).zfill(5)
    if not g5.isdigit():
        raise ValueError(f'geoid5 must be digits: {geoid5!r}')
    return f"""
        WITH subject AS (
            SELECT cbsa_code, cbsa, omb_metro_micro, IFNULL(antiquated, 0) AS antiquated
            FROM `{project_id}.{CBSA_TABLE}`
            WHERE LPAD(CAST(geoid5 AS STRING), 5, '0') = '{g5}'
              AND cbsa_code IS NOT NULL AND cbsa_code != '99999' AND omb_metro_micro IS NOT NULL
            LIMIT 1
        ),
        members AS (
            SELECT DISTINCT LPAD(CAST(g.geoid5 AS STRING), 5, '0') AS geoid5
            FROM `{project_id}.{CBSA_TABLE}` g JOIN subject s
              ON g.cbsa_code = s.cbsa_code AND IFNULL(g.antiquated, 0) = s.antiquated
            WHERE LPAD(CAST(g.geoid5 AS STRING), 5, '0') != '{g5}'
        )"""


# The metro described in the app's aggregate row. other_counties counts every
# other county in the CBSA, with data or not, so the metro note names the same
# metro in all three apps (Jay, 2026-12-10).
METRO_SELECT = """
            (SELECT cbsa_code FROM subject) AS cbsa_code,
            (SELECT cbsa FROM subject) AS cbsa_name,
            (SELECT omb_metro_micro FROM subject) AS metro_micro,
            (SELECT COUNT(*) FROM members) AS other_counties"""


def metro_info(row, total_key: str) -> Optional[Dict]:
    """The metro described by one row of the app's metro query, or None when
    there is no metro column: no CBSA, no other county, or nothing to count."""
    if row is None:
        return None
    get = row.get if hasattr(row, 'get') else (lambda k: getattr(row, k, None))
    if not get('other_counties') or not get(total_key):
        return None
    return {'cbsa_code': str(get('cbsa_code')), 'name': str(get('cbsa_name')),
            'kind': 'metro' if str(get('metro_micro')) == '1' else 'micro',
            'other_counties': int(get('other_counties'))}


def order_columns(columns: List[str], change_col: Optional[str], year, include_state: bool = True,
                  first: str = 'Metric') -> List[str]:
    """Columns in the shared order, keeping only those present."""
    order = [first] + ([change_col] if change_col else []) + \
        [column(a, year) for a in AREAS if include_state or a != 'State']
    return [c for c in order if c in columns]


def short_metric(label) -> str:
    """The row name the page and PDF show: the label without its trailing
    base in parentheses ("Black (% of Loans with Demographic Data)" ->
    "Black"). Each app states its bases in the table's source line (Jay,
    2026-12-10). Excel keeps the full label."""
    import re
    short = re.sub(r'\s*\([^()]*\)\s*$', '', str(label or '')).strip() or str(label or '')
    return DISPLAY_NAMES.get(short, short)


# One name for the same thing in all three apps' comparison tables (page and
# PDF only; the stored labels, Excel and the narrative keys are unchanged).
DISPLAY_NAMES = {
    'Low to Moderate Income Borrowers': 'LMI Borrowers',
    'Low to Moderate Income Census Tracts': 'LMI Census Tracts',
    'Majority Minority Census Tracts': 'Majority-Minority Census Tracts',
    'Total loan amount': 'Total Loan Amount',
}


def ordered_rows(rows, metric_key: str = 'Metric') -> List[Dict]:
    """The rows with their keys in the shared order: metric, change, County,
    Metro, State, National, then anything else. A stored report can come back
    with its keys sorted alphabetically (National before State), so every
    table and sheet orders its columns here, never by the stored order."""
    rows = list(rows or [])
    if not rows:
        return rows
    keys = list(rows[0].keys())
    rank = lambda k: (0 if k == metric_key else 1 if str(k).startswith('% Change') else
                      2 + next((i for i, a in enumerate(AREAS) if str(k).startswith(a + ' (')), len(AREAS)))
    order = sorted(keys, key=lambda k: (rank(k), keys.index(k)))
    return [{k: r.get(k) for k in order} for r in rows]


def comparison_wording(dc: bool, metro: Optional[Dict], place_text: str = 'the county') -> Dict[str, str]:
    """Section title (without its number), the areas compared, the metro column
    label and the note naming the metro. NCRC style: no Oxford comma."""
    kind = (metro or {}).get('kind')
    label = 'Micro area' if kind == 'micro' else 'Metro'
    parts = ['DC' if dc else 'County'] + (['Micro Area' if kind == 'micro' else 'Metro'] if metro else []) + \
            ([] if dc else ['State']) + ['National']
    title = ', '.join(parts[:-1]) + ' and ' + parts[-1] + ' Comparison'
    areas = ([f"the rest of its {'micropolitan' if kind == 'micro' else 'metro'} area"] if metro else []) + \
            ([] if dc else ['the state']) + ['the nation']
    areas_text = areas[0] if len(areas) == 1 else ', '.join(areas[:-1]) + ' and ' + areas[-1]
    note = ''
    if metro:
        n = metro.get('other_counties') or 0
        others = 'the one other county' if n == 1 else f'the other {n} counties'
        area = 'micropolitan area' if kind == 'micro' else 'metro area'
        note = f"{label}: {others} of the {metro.get('name')} {area}, not counting {place_text}."
    # State and National are whole areas, so they include the county; Metro leaves it out
    # (Jay, 2026-12-13). Said under every comparison table, whether or not it has a Metro column.
    scope = (f"National includes {place_text}." if dc else f"State and National include {place_text}.")
    return {'title': title, 'areas': areas_text, 'metro_label': label, 'metro_note': note, 'scope_note': scope}


def metro_phrase(metro: Optional[Dict]) -> str:
    """The metro as sentences name it: "the rest of the Tampa-St.
    Petersburg-Clearwater, FL metro area"."""
    if not metro:
        return ''
    area = 'micropolitan area' if metro.get('kind') == 'micro' else 'metro area'
    return f"the rest of the {metro.get('name')} {area}"
