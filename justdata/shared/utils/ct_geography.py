"""Connecticut geography: old counties and planning regions (Jay, 2026-12-07).

Connecticut has two sets of county-level codes, and the apps let users pick
either one:

- Old counties, 09001-09015 (8). Census and federal data used them through
  2021-2023, depending on the source.
- Planning regions, 09110-09190 (9). The Census Bureau's county equivalents
  since 2022; HMDA and CRA reporting use them from 2024.

Planning regions are NOT groups of old counties. Their borders cut across the
old county lines, so the only exact link between the two is the census tract
(and the town): every 2020 tract sits in exactly one old county and one
planning region. This module maps tracts both ways from
justdata/shared/data/ct_tracts.json (built by scripts/build_ct_tracts_json.py
from shared.ct_tract_crosswalk and shared.ct_tract10_planning_region) and
writes the SQL predicates the apps filter on.

How each source codes Connecticut:
- HMDA (de_hmda): geoid5 is the planning region for every year. census_tract
  carries the old-county prefix in 2018-2023 and the region prefix in
  2024-2025, so an old county is found by tract.
- SOD branches: geoid5 is the old county through 2023 and the region from
  2024; the tract (geoid) places every branch in both, every year.
- CRA small business (sb_county_summary): old counties 2021-2023, regions
  2024-2025, no tract detail, so it cannot be converted (see sb_years).
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

CT_STATE_FIPS = '09'

CT_OLD_COUNTIES: Dict[str, str] = {
    '09001': 'Fairfield County',
    '09003': 'Hartford County',
    '09005': 'Litchfield County',
    '09007': 'Middlesex County',
    '09009': 'New Haven County',
    '09011': 'New London County',
    '09013': 'Tolland County',
    '09015': 'Windham County',
}

CT_PLANNING_REGIONS: Dict[str, str] = {
    '09110': 'Capitol Planning Region',
    '09120': 'Greater Bridgeport Planning Region',
    '09130': 'Lower Connecticut River Valley Planning Region',
    '09140': 'Naugatuck Valley Planning Region',
    '09150': 'Northeastern Connecticut Planning Region',
    '09160': 'Northwest Hills Planning Region',
    '09170': 'South Central Connecticut Planning Region',
    '09180': 'Southeastern Connecticut Planning Region',
    '09190': 'Western Connecticut Planning Region',
}

OLD_COUNTY = 'old_county'
PLANNING_REGION = 'planning_region'

# First year CRA small business data codes Connecticut by planning region.
SB_PLANNING_REGION_FIRST_YEAR = 2024

# ---------------------------------------------------------------------------
# HMDA old-county switch. Once Jad has run
# scripts/migration/35_de_hmda_ct_county_geoid5.sql (adds ct_county_geoid5 to
# every de_hmda copy and rebuilds justdata-ncrc.shared.de_hmda partitioned and
# clustered), change this ONE line to 'ct_county_geoid5'. The old-county filter
# then reads the column and the query moves to shared.de_hmda.
HMDA_CT_COUNTY_COLUMN: Optional[str] = None
# ---------------------------------------------------------------------------

# justdata-ncrc.shared.de_hmda is not partitioned or clustered (an old-county
# year scans about 18 GB). dataexplorer.de_hmda holds the same rows (Connecticut
# row counts and loan totals checked equal for 2018-2025 on 2026-12-07) and is
# partitioned by year and clustered by geoid5: about 60 MB per year.
_HMDA_PARTITIONED_COPY = 'justdata-ncrc.dataexplorer.de_hmda'
_HMDA_SHARED = 'justdata-ncrc.shared.de_hmda'


def hmda_old_county_table() -> str:
    """The de_hmda copy the old-county queries read."""
    return _HMDA_SHARED if HMDA_CT_COUNTY_COLUMN else _HMDA_PARTITIONED_COPY


def norm(geoid5) -> str:
    return str(geoid5 or '').strip().zfill(5)


def is_ct(geoid5) -> bool:
    return norm(geoid5).startswith(CT_STATE_FIPS)


def is_old_county(geoid5) -> bool:
    return norm(geoid5) in CT_OLD_COUNTIES


def is_planning_region(geoid5) -> bool:
    return norm(geoid5) in CT_PLANNING_REGIONS


def geo_type(geoid5) -> Optional[str]:
    if is_old_county(geoid5):
        return OLD_COUNTY
    if is_planning_region(geoid5):
        return PLANNING_REGION
    return None


def name_of(geoid5) -> Optional[str]:
    g = norm(geoid5)
    return CT_OLD_COUNTIES.get(g) or CT_PLANNING_REGIONS.get(g)


def county_state(geoid5) -> Optional[str]:
    """The stored county_state ('Hartford County, Connecticut')."""
    name = name_of(geoid5)
    return f'{name}, Connecticut' if name else None


def geoid5_for_county_state(value: str) -> Optional[str]:
    """'Hartford County, Connecticut' -> '09003'; None if not Connecticut."""
    text = str(value or '').strip().lower()
    for g in list(CT_OLD_COUNTIES) + list(CT_PLANNING_REGIONS):
        if county_state(g).lower() == text:
            return g
    return None


def picker_label(geoid5, fallback: str = '') -> str:
    """Label that makes the type obvious: 'Hartford County (old county)',
    'Capitol Planning Region'. Non-Connecticut names come back unchanged."""
    g = norm(geoid5)
    if g in CT_OLD_COUNTIES:
        return f'{CT_OLD_COUNTIES[g]} (old county)'
    if g in CT_PLANNING_REGIONS:
        return CT_PLANNING_REGIONS[g]
    return fallback


def relabel_picker_counties(counties: List[dict]) -> List[dict]:
    """Relabel Connecticut entries of a counties-by-state list (county_name
    is the label; name and geoid5 are untouched) and list the old counties
    first, then the planning regions. Other states pass through as they are."""
    if not any(is_ct(c.get('geoid5')) for c in counties):
        return counties
    out = []
    for c in counties:
        c = dict(c)
        if geo_type(c.get('geoid5')):
            c['county_name'] = picker_label(c['geoid5'], c.get('county_name', ''))
            c['ct_geography'] = geo_type(c['geoid5'])
        out.append(c)
    order = {OLD_COUNTY: 0, PLANNING_REGION: 1}
    return sorted(out, key=lambda c: (order.get(c.get('ct_geography'), 2), c.get('county_name') or ''))


# ---------------------------------------------------------------------------
# Tract lookups
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _tracts() -> Tuple[Dict[str, Tuple[str, str]], Dict[str, str]]:
    path = Path(__file__).resolve().parents[1] / 'data' / 'ct_tracts.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    t2020 = {k: (v[0], v[1]) for k, v in data['tracts_2020'].items()}
    return t2020, dict(data['tracts_2010'])


@lru_cache(maxsize=1)
def _towns() -> Dict[str, Tuple[str, str]]:
    path = Path(__file__).resolve().parents[1] / 'data' / 'ct_tracts.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    return {k.lower(): (v[0], v[1]) for k, v in data.get('towns', {}).items()}


def town_region(town_name: str) -> Optional[str]:
    """Planning region of a Connecticut town ('Bethel', 'Bethel town')."""
    t = str(town_name or '').strip().lower()
    for suffix in (' town', ' city', ' borough'):
        if t.endswith(suffix):
            t = t[: -len(suffix)]
    hit = _towns().get(t)
    return hit[1] if hit else None


def tract_geographies(tract11) -> Tuple[Optional[str], Optional[str]]:
    """(old county, planning region) of a Connecticut tract code: a 2020 tract
    in either coding, or a 2010 tract. The region of a 2010 tract that spans
    two regions (14 of 839) is None. Non-Connecticut tracts give (None, None)."""
    t = str(tract11 or '').strip()
    if t.isdigit():
        t = t.zfill(11)
    if len(t) != 11 or not t.startswith(CT_STATE_FIPS):
        return None, None
    t2020, t2010 = _tracts()
    if t in t2020:
        return t2020[t]
    prefix = t[:5]
    county = prefix if prefix in CT_OLD_COUNTIES else None
    return county, t2010.get(t)


def with_both_codings(by_tract: Dict[str, dict]) -> Dict[str, dict]:
    """Copy of a {tract11: value} dict where every Connecticut 2020 tract is
    also keyed by its other coding (old-county 090.. and region 091.. share the
    last six digits). shared.census codes Connecticut by region only, while
    HMDA tract codes through 2023 are old-county coded."""
    out = dict(by_tract)
    for tract, value in by_tract.items():
        county, region = tract_geographies(tract)
        if county and region and str(tract).zfill(11) in _tracts()[0]:
            for prefix in (county, region):
                out.setdefault(prefix + str(tract).zfill(11)[5:], value)
    return out


def tracts_in(geoid5) -> List[str]:
    """Every tract code (both 2020 codings, plus mapped 2010 tracts) in an old
    county or planning region. Old counties also match by prefix (see
    sod_predicate), so their 2010 tracts need no list."""
    g = norm(geoid5)
    t2020, t2010 = _tracts()
    if g in CT_OLD_COUNTIES:
        return sorted(t for t, (oc, _) in t2020.items() if oc == g)
    if g in CT_PLANNING_REGIONS:
        return sorted({t for t, (_, rg) in t2020.items() if rg == g} |
                      {t for t, rg in t2010.items() if rg == g})
    return []


def _sql_list(values: Iterable[str]) -> str:
    return ', '.join(f"'{v}'" for v in values)


def hmda_old_county_predicate(geoid5, alias: str = 'h') -> str:
    """SQL condition: the de_hmda row is in this old county. 2018-2023 tracts
    carry the old-county prefix; 2024-2025 region-coded tracts are listed.
    The geoid5 condition keeps BigQuery's clustering pruning (Connecticut only)."""
    g = norm(geoid5)
    a = f'{alias}.' if alias else ''
    ct_geoids = _sql_list(list(CT_OLD_COUNTIES) + list(CT_PLANNING_REGIONS))
    if HMDA_CT_COUNTY_COLUMN:
        return f"({a}geoid5 IN ({ct_geoids}) AND {a}{HMDA_CT_COUNTY_COLUMN} = '{g}')"
    region_coded = [t for t in tracts_in(g) if t[2] == '1']  # 091xx...
    return (f"({a}geoid5 IN ({ct_geoids}) AND (STARTS_WITH({a}census_tract, '{g}')"
            f" OR {a}census_tract IN ({_sql_list(region_coded)})))")


def hmda_geoid_predicate(geoids: Iterable[str], alias: str = 'h') -> str:
    """SQL condition for a list of geoid5s against de_hmda: regions and other
    states by geoid5 (de_hmda's geoid5 is the region for all Connecticut
    rows), Connecticut old counties by tract."""
    gs = sorted({norm(g) for g in geoids if str(g or '').strip()})
    a = f'{alias}.' if alias else ''
    plain = [g for g in gs if not is_old_county(g)]
    parts = [f"{a}geoid5 IN ({_sql_list(plain)})"] if plain else []
    parts += [hmda_old_county_predicate(g, alias) for g in gs if is_old_county(g)]
    return '(' + ' OR '.join(parts) + ')' if parts else 'FALSE'


def sod_predicate(geoids: Iterable[str], alias: str = 's') -> str:
    """SQL condition for a list of geoid5s against SOD branch rows. A
    Connecticut branch is placed by its tract (geoid), so old counties and
    regions both work for every year; a branch with no tract falls back to
    its own geoid5. Other states match on geoid5."""
    gs = sorted({norm(g) for g in geoids if str(g or '').strip()})
    a = f'{alias}.' if alias else ''
    tract = f"LPAD(CAST({a}geoid AS STRING), 11, '0')"
    plain = [g for g in gs if not is_ct(g)]
    parts = [f"CAST({a}geoid5 AS STRING) IN ({_sql_list(plain)})"] if plain else []
    for g in gs:
        if not geo_type(g):
            continue
        listed = f"{tract} IN ({_sql_list(tracts_in(g))})"
        if is_old_county(g):
            listed = f"(STARTS_WITH({tract}, '{g}') OR {listed})"
        parts.append(f"(STARTS_WITH(CAST({a}geoid5 AS STRING), '09') AND ({listed}"
                     f" OR ({a}geoid IS NULL AND CAST({a}geoid5 AS STRING) = '{g}')))")
    return '(' + ' OR '.join(parts) + ')' if parts else 'FALSE'


# ---------------------------------------------------------------------------
# CRA small business years
# ---------------------------------------------------------------------------

def sb_years(geoid5, years: Iterable[int]) -> List[int]:
    """The CRA small business years a Connecticut geography has data for:
    old counties before 2024, planning regions from 2024. Other geographies
    keep every year. The two cannot be converted (no tract detail)."""
    ys = sorted(int(y) for y in years)
    if is_old_county(geoid5):
        return [y for y in ys if y < SB_PLANNING_REGION_FIRST_YEAR]
    if is_planning_region(geoid5):
        return [y for y in ys if y >= SB_PLANNING_REGION_FIRST_YEAR]
    return ys


CT_METHODS_NOTE = (
    'Connecticut can be analyzed by old county or by planning region. The state '
    'abolished county government in 1960, and in 2022 the Census Bureau replaced '
    'its eight old counties with nine planning regions as county equivalents. '
    'Planning region borders do not follow the old county lines, so a region is '
    'not a group of old counties. Records are placed in an old county or region '
    'by census tract, since every tract lies in exactly one of each.'
)

def _span(years: List[int]) -> str:
    if not years:
        return ''
    return str(years[0]) if len(years) == 1 else f'{years[0]} to {years[-1]}'


def ct_sb_note(window: Iterable[int]) -> str:
    """BizSight's Connecticut note, with the years of its analysis window."""
    ys = sorted(int(y) for y in window)
    old = [y for y in ys if y < SB_PLANNING_REGION_FIRST_YEAR]
    new = [y for y in ys if y >= SB_PLANNING_REGION_FIRST_YEAR]
    last_old = SB_PLANNING_REGION_FIRST_YEAR - 1
    text = ('CRA small business data for Connecticut are reported by old county '
            f'through {last_old} and by planning region from '
            f'{SB_PLANNING_REGION_FIRST_YEAR}. The data are lender totals by county '
            'with no tract detail, so one geography cannot be converted to the other.')
    if old and new:
        text += (f' Old county reports cover {_span(old)} and planning region '
                 f'reports cover {_span(new)}.')
    return text
