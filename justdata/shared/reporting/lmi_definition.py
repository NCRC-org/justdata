"""Low- and moderate-income (LMI) in plain dollars, and the counties of the
comparison metro, shared by BizSight, LendSight and BranchSight (Jay,
2026-12-10).

All three apps label tracts (and LendSight borrowers) low, moderate, middle or
upper income against the FFIEC estimated median family income for the
county's MSA/MD (12 CFR 228.12): the metropolitan division where a metro area
is split into divisions, otherwise the metro area (MSA), otherwise the state's
non-metropolitan figure. FFIEC cutoffs: low under 50%, moderate 50% to under
80%, middle 80% to under 120%, upper 120% or more.

One small query (lmi_sql) reads, for one county and year, the MSA/MD code and
figure most of the county's tracts carry in the FFIEC tract tables the apps
already use (shared.census for 2026 on, shared.census_legacy for 2018-2025),
and the counties of the county's comparison CBSA, with the same membership as
the shared metro_ctes (area_comparison.py). Every sentence is written here by
code from those values, so it is always true. NCRC style: no Oxford comma,
dollars with commas and no cents, Washington, DC on first mention.

Area names: MSA names come from shared.cbsa_to_county (as the comparison
metro's name does); metropolitan division names, and the few MSA codes that
table lacks, from justdata/shared/data/ffiec_area_names.json (Census TIGERweb
lists, see its _source).
"""

import json
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from justdata.shared.reporting.area_comparison import CBSA_TABLE, metro_ctes
from justdata.shared.utils.geo_data import county_label, is_dc, place_in_text, place_label, place_with_state_abbr

NON_METRO = '99999'
CENSUS_TABLE = 'shared.census'            # FFIEC tract data, year '2026' on
CENSUS_LEGACY_TABLE = 'shared.census_legacy'  # years '2018'-'2025'
FIRST_CURRENT_YEAR = 2026
# FFIEC redrew metropolitan divisions for 2024 data (OMB 2023 delineation).
REDRAWN_YEAR = 2024
# FFIEC income-level cutoffs, percent of the area median family income.
LOW_MAX, MODERATE_MAX, MIDDLE_MAX = 50, 80, 120


@lru_cache(maxsize=1)
def _names() -> Dict[str, Any]:
    path = Path(__file__).resolve().parents[1] / 'data' / 'ffiec_area_names.json'
    return json.loads(path.read_text(encoding='utf-8'))


def division(code, year: int) -> Optional[Dict[str, str]]:
    """{'name', 'cbsa'} for a metropolitan division code in a data year, or
    None when the code is not a division. Years before 2024 use the earlier
    delineation's names first."""
    data = _names()
    eras = ('divisions_2024', 'divisions_before_2024') if int(year) >= REDRAWN_YEAR else \
        ('divisions_before_2024', 'divisions_2024')
    for era in eras:
        hit = data[era].get(str(code))
        if hit:
            return hit
    return None


def census_table(year: int) -> str:
    return CENSUS_TABLE if int(year) >= FIRST_CURRENT_YEAR else CENSUS_LEGACY_TABLE


def _county_predicate(g5: str) -> str:
    """Which tract rows belong to the county. Connecticut tracts are listed by
    code: shared.census codes 2022 on by planning region and earlier years by
    old county, so an old county or a planning region matches its tracts in
    either coding (ct_geography.tracts_in)."""
    from justdata.shared.utils.ct_geography import is_ct, tracts_in
    if is_ct(g5):
        tracts = [t for t in tracts_in(g5) if t.isdigit()]
        if tracts:
            return 'geoid IN (' + ', '.join(f"'{t}'" for t in tracts) + ')'
    return f"CONCAT(state_code, county_code) = '{g5}'"


def lmi_sql(project_id: str, geoid5: str, year: int) -> str:
    """One query, one row: the county's MSA/MD code and FFIEC median family
    income for the year (the pair most of its tracts carry), the MSA's name
    from cbsa_to_county, the county's own name and state, the comparison CBSA
    (METRO_SELECT's columns) and every county in that CBSA, the county
    included. geoid5 and year are checked as digits before they reach SQL."""
    g5 = str(geoid5).zfill(5)
    if not g5.isdigit() or len(g5) != 5:
        raise ValueError(f'geoid5 must be five digits: {geoid5!r}')
    y = int(year)
    table = f'{project_id}.{census_table(y)}'
    cbsa = f'{project_id}.{CBSA_TABLE}'
    return metro_ctes(project_id, g5) + f""",
        tracts AS (
            SELECT msamd, ffiec_msamd_mfi AS mfi, COUNT(*) AS n
            FROM `{table}`
            WHERE year = '{y}' AND {_county_predicate(g5)}
              AND msamd IS NOT NULL AND ffiec_msamd_mfi > 0
            GROUP BY msamd, mfi
        ),
        area AS (SELECT msamd, mfi FROM tracts ORDER BY n DESC, msamd LIMIT 1),
        place AS (
            SELECT county, state FROM `{cbsa}`
            WHERE LPAD(CAST(geoid5 AS STRING), 5, '0') = '{g5}'
            ORDER BY IFNULL(antiquated, 0) LIMIT 1
        ),
        listed AS (
            SELECT LPAD(CAST(g.geoid5 AS STRING), 5, '0') AS geoid5,
                   ANY_VALUE(g.county) AS county, ANY_VALUE(g.state) AS state
            FROM `{cbsa}` g JOIN subject s
              ON g.cbsa_code = s.cbsa_code AND IFNULL(g.antiquated, 0) = s.antiquated
            GROUP BY geoid5
        )
        SELECT
            (SELECT msamd FROM area) AS msamd,
            (SELECT mfi FROM area) AS mfi,
            (SELECT cbsa FROM `{cbsa}` WHERE cbsa_code = (SELECT msamd FROM area)
             ORDER BY IFNULL(antiquated, 0) LIMIT 1) AS msa_name,
            (SELECT county FROM place) AS county,
            (SELECT state FROM place) AS state,
            (SELECT cbsa_code FROM subject) AS cbsa_code,
            (SELECT cbsa FROM subject) AS cbsa_name,
            (SELECT omb_metro_micro FROM subject) AS metro_micro,
            (SELECT COUNT(*) FROM members) AS other_counties,
            ARRAY(SELECT AS STRUCT geoid5, county, state FROM listed ORDER BY state, county) AS counties"""


def cutoff(mfi: int, percent: int) -> int:
    """The dollar figure at a percent of the area figure, exact (FFIEC figures
    are whole hundreds, so these are whole dollars; anything else rounds half up)."""
    v = Fraction(int(mfi)) * percent / 100
    return int(v) if v.denominator == 1 else int(v + Fraction(1, 2))


def money(v) -> str:
    return f'${int(v):,}'


def build_info(row, geoid5: str, year: int) -> Optional[Dict[str, Any]]:
    """The stored info (plain JSON) from the query's row, or None when the
    county has no FFIEC figure for the year."""
    if row is None:
        return None
    get = row.get if hasattr(row, 'get') else (lambda k: getattr(row, k, None))
    msamd, mfi = get('msamd'), get('mfi')
    if not msamd or not mfi:
        return None
    msamd, mfi, y = str(msamd), int(mfi), int(year)
    state = str(get('state') or '')
    div = division(msamd, y)
    if msamd == NON_METRO:
        kind, name, parent = 'nonmetro', '', None
    elif div:
        kind, name, parent = 'division', div['name'], div.get('cbsa')
    else:
        kind, parent = 'metro', msamd
        name = str(get('msa_name') or _names()['metros'].get(msamd) or '')
    county = county_label(get('county'), state) if get('county') else ''
    metro = None
    if get('cbsa_code') and get('cbsa_name'):
        metro = {'cbsa_code': str(get('cbsa_code')), 'name': place_label(get('cbsa_name')),
                 'kind': 'metro' if str(get('metro_micro')) == '1' else 'micro',
                 'other_counties': int(get('other_counties') or 0)}
    counties = []
    for c in get('counties') or []:
        cg = c.get if hasattr(c, 'get') else (lambda k, c=c: getattr(c, k, None))
        counties.append({'geoid5': str(cg('geoid5')), 'county': place_label(cg('county')),
                         'state': str(cg('state') or ''), 'subject': str(cg('geoid5')) == str(geoid5).zfill(5)})
    return {
        'year': y, 'geoid5': str(geoid5).zfill(5), 'county': county, 'state': state,
        'msamd': msamd, 'mfi': mfi, 'area_kind': kind, 'area_name': place_label(name) if name else '',
        'area_cbsa': parent,
        'low_max': cutoff(mfi, LOW_MAX), 'moderate_max': cutoff(mfi, MODERATE_MAX),
        'middle_max': cutoff(mfi, MIDDLE_MAX),
        'metro': metro, 'counties': counties,
    }


def fetch_lmi_info(client, project_id: str, geoid5: str, year: int, timeout: int = 60) -> Optional[Dict[str, Any]]:
    """Run the query with the app's client and build the info."""
    rows = list(client.query(lmi_sql(project_id, geoid5, year)).result(timeout=timeout))
    return build_info(dict(rows[0].items()) if rows else None, geoid5, year)


def start_lmi_info(client_factory, project_id: str, geoid5: Optional[str], year: Optional[int]):
    """Start the query in the background beside the app's own queries. None
    when there is no single county or year, or the thread cannot start."""
    if not geoid5 or not year:
        return None
    try:
        from concurrent.futures import ThreadPoolExecutor
        from justdata.shared.utils.query_context import in_current_context
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(in_current_context(
            lambda: fetch_lmi_info(client_factory(), project_id, geoid5, int(year))))
        pool.shutdown(wait=False)
        return future
    except Exception as e:
        print(f"[WARNING] LMI definition not started: {type(e).__name__}: {e}", flush=True)
        return None


def finish_lmi_info(job, timeout: int = 120) -> Optional[Dict[str, Any]]:
    """The info once the query is back, or None: a failure leaves the text
    out, never the report."""
    if job is None:
        return None
    try:
        return job.result(timeout=timeout)
    except Exception as e:
        print(f"[WARNING] LMI definition left out: {type(e).__name__}: {e}", flush=True)
        return None


# ---- wording -----------------------------------------------------------------

def area_phrase(info: Dict[str, Any]) -> str:
    """The FFIEC area as a sentence names it, after "the": "Frederick-
    Gaithersburg-Bethesda, MD metropolitan division", "Miami-Fort
    Lauderdale-Pompano Beach, FL metro area", "non-metropolitan part of Texas"."""
    kind = info.get('area_kind')
    if kind == 'nonmetro':
        return f"non-metropolitan part of {info.get('state') or 'the state'}"
    if kind == 'division':
        return f"{info.get('area_name')} metropolitan division"
    return f"{info.get('area_name')} metro area"


def _figure(info: Dict[str, Any]) -> str:
    return f"the FFIEC median family income for the {area_phrase(info)}, {money(info['mfi'])} in {info['year']}"


def _cutoffs(info: Dict[str, Any], who: str, inclusive: bool = False) -> str:
    if inclusive:
        return (f"{who} is low income at or below 50% of that figure ({money(info['low_max'])} or less) and "
                f"moderate income above 50% up to 80% ({money(info['moderate_max'])} or less).")
    return (f"{who} is low income below 50% of that figure (under {money(info['low_max'])}) and moderate "
            f"income from 50% to under 80% (under {money(info['moderate_max'])}).")


EARLIER_YEARS = " Earlier years use that year's FFIEC figure."


def lmi_tract_sentence(info: Optional[Dict[str, Any]], several_years: bool = True, inclusive: bool = False) -> str:
    """The tract-income lead-in: what a tract's income level compares, the
    figure and the LMI cutoffs in dollars. several_years adds that earlier
    years use their own figure. inclusive (LendSight): the HMDA income flags
    count a value exactly at a cutoff in the lower group, so the cutoffs read
    "or less". '' without info."""
    if not info or not info.get('mfi'):
        return ''
    return (f"Tract income levels compare each census tract's median family income with {_figure(info)}. "
            + _cutoffs(info, 'A tract', inclusive) + (EARLIER_YEARS if several_years else ''))


def lmi_borrower_sentence(info: Optional[Dict[str, Any]], several_years: bool = True, inclusive: bool = False) -> str:
    """LendSight's borrower-income lead-in: the same figure, applied to the
    borrower's reported income. '' without info."""
    if not info or not info.get('mfi'):
        return ''
    return (f"Borrower income levels compare each borrower's reported income with {_figure(info)}. "
            + _cutoffs(info, 'A borrower', inclusive) + (EARLIER_YEARS if several_years else ''))


def _comparison_area(metro: Dict[str, Any]) -> str:
    return f"{metro.get('name')} {'micropolitan area' if metro.get('kind') == 'micro' else 'metro area'}"


def _differs(info: Dict[str, Any], place: str) -> str:
    """How the income area stands against the comparison table's metro, or ''."""
    metro = info.get('metro')
    if not metro or not metro.get('other_counties'):
        return ''
    kind, cmp_area = info.get('area_kind'), _comparison_area(metro)
    if kind == 'division':
        if str(info.get('area_cbsa')) == str(metro.get('cbsa_code')):
            return (f"That division is one part of the {cmp_area}, which the comparison with the rest of the "
                    "metro uses.")
        return f"That division is not the same area as the {cmp_area}, which the comparison with the rest of the metro uses."
    if kind == 'nonmetro':
        if metro.get('kind') == 'micro':
            return (f"The {cmp_area}, which the comparison with the rest of the micropolitan area uses, is not a "
                    "metro area, so FFIEC uses the state's non-metropolitan figure.")
        return (f"FFIEC counts {place} as outside any metro area, while the comparison with the rest of the "
                f"metro uses the {cmp_area}.")
    if str(info.get('msamd')) != str(metro.get('cbsa_code')):
        return f"That metro area is not the same area as the {cmp_area}, which the comparison with the rest of the metro uses."
    return ''


def lmi_methods_paragraph(info: Optional[Dict[str, Any]], borrower: bool = False, inclusive: bool = False) -> str:
    """The Methods paragraph: the rule, the cutoffs, each year's own figure and
    area, the 2024 redrawing and this county's area and figure. borrower=True
    (LendSight) also names borrower income; inclusive as in lmi_tract_sentence.
    '' without info."""
    if not info or not info.get('mfi'):
        return ''
    what = "a census tract's median family income, or a borrower's reported income," if borrower else \
        "a census tract's median family income"
    county = info.get('county') or ''
    first = place_with_state_abbr(county) if county else 'the county'
    later = place_in_text(county) if county else 'the county'
    parts = [
        f"Low- and moderate-income levels follow the FFIEC. They compare {what} with the FFIEC estimated median "
        "family income for its area. The area is the metropolitan division where a metro area is split into "
        "divisions, otherwise the metro area, otherwise the non-metropolitan part of the state.",
        ("Low income is at or below 50% of that figure, moderate income above 50% up to 80%, middle income above "
         "80% up to 120% and upper income above 120%. The HMDA data count a value exactly at a cutoff in the "
         "lower group." if inclusive else
         "Low income is below 50% of that figure, moderate income from 50% to under 80%, middle income from 80% "
         "to under 120% and upper income 120% or more."),
        "Each year uses that year's FFIEC figure and area. FFIEC redrew some metropolitan divisions for 2024 "
        "data, so a county's area can differ before and after 2024.",
        f"In {info['year']}, {first}{',' if ',' in first else ''} was in the {area_phrase(info)}, with a "
        f"figure of {money(info['mfi'])}, so the low-income cutoff was {money(info['low_max'])} and the "
        f"moderate-income cutoff {money(info['moderate_max'])}.",
    ]
    differs = _differs(info, later)
    if differs:
        parts.append(differs)
    return ' '.join(parts)


_NUMBERS = ('no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine')


def _count(n: int) -> str:
    """AP numerals: words for one through nine."""
    return _NUMBERS[n] if 0 <= n < 10 else f'{n:,}'


def _noun(names: List[str], n: int) -> str:
    if names and all(x.endswith('Planning Region') for x in names):
        return 'planning region' if n == 1 else 'planning regions'
    if names and all(x.endswith('Parish') for x in names):
        return 'parish' if n == 1 else 'parishes'
    return 'county' if n == 1 else 'counties'


def _join(items: List[str]) -> str:
    """NCRC style: no Oxford comma."""
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1]


def metro_counties_sentence(info: Optional[Dict[str, Any]]) -> str:
    """For Methods: every county in the comparison metro, the report's county
    first, then the rest by state and county, grouped by state. '' when there
    is no metro or the county is alone in it."""
    if not info:
        return ''
    metro, counties = info.get('metro'), info.get('counties') or []
    others = [c for c in counties if not c.get('subject')]
    subject = next((c for c in counties if c.get('subject')), None)
    if not metro or not others:
        return ''
    by_state: Dict[str, List[str]] = {}
    for c in sorted(others, key=lambda c: ((c.get('state') or '').casefold(), (c.get('county') or '').casefold())):
        by_state.setdefault(c.get('state') or '', []).append(c.get('county') or '')
    subject_state = (subject or {}).get('state') or info.get('state') or ''
    groups = []
    for state, names in by_state.items():
        if is_dc(f'{names[0]}, {state}'):
            groups.append('Washington, DC')
            continue
        other = 'other ' if subject and state == subject_state else ''
        groups.append(f"{_count(len(names))} {other}{_noun(names, len(names))} in {state} ({_join(names)})")
    name = place_with_state_abbr(county_label(subject['county'], subject['state'])) if subject else ''
    lead = (f"{name}, the {'area' if is_dc(name) else 'county'} in this report, along with " if name else '')
    return f"The {_comparison_area(metro)} includes {lead}{_join(groups)}."


def lmi_texts(info: Optional[Dict[str, Any]], borrower: bool = False, several_years: bool = True,
              inclusive: bool = False) -> Dict[str, Any]:
    """Every code-written text for one report, for storing beside the info so
    the page, PDF and Excel print the same words: tract, borrower (LendSight),
    methods and metro_counties. Empty strings without info."""
    return {
        'info': info,
        'tract': lmi_tract_sentence(info, several_years, inclusive),
        'borrower': lmi_borrower_sentence(info, several_years, inclusive) if borrower else '',
        'methods': lmi_methods_paragraph(info, borrower=borrower, inclusive=inclusive),
        'metro_counties': metro_counties_sentence(info),
    }


def add_lmi_fact(fs, info: Optional[Dict[str, Any]]) -> None:
    """The area figure as a narrative fact (unit dollars), so code-written
    sentences or the woven narrative may cite it."""
    if not info or not info.get('mfi'):
        return
    from justdata.shared.analysis.narrative.facts import Fact
    if info.get('area_name'):
        fs.add_name(info['area_name'])
    fs.add(Fact('lmi.area_mfi', f"FFIEC median family income for the {area_phrase(info)}, the figure low- and "
                f"moderate-income levels compare with", info['mfi'], money(info['mfi']), 'dollars',
                (int(info['year']),)))
    # The cutoffs in dollars may be quoted beside it.
    # A new list: an app may have set a shared module-level list here.
    fs.reference['dollars'] = list(fs.reference.get('dollars') or []) + \
        [money(info[k]) for k in ('low_max', 'moderate_max')]
