"""Connecticut rows in the area the user chose, for MergerMeter's queries.

Connecticut has two sets of county-level codes, old counties and planning
regions, and neither is made of the other (shared/utils/ct_geography.py).
MergerMeter used to widen a choice to every code of the other kind that touched
it, so Litchfield County pulled in three whole planning regions.

Here a Connecticut loan or branch is placed by its census tract. The functions
return what follows FROM: the table itself when no Connecticut area is chosen,
so every other query is unchanged, or the table with geoid5 replaced by the
chosen area the row lies in (NULL when it lies in none). The queries then
filter, join and group on geoid5 as they do for any county, and each row counts
once. If a planning region and an old county that overlap are both chosen, a row
in both counts in the region.

CRA small business data has no tract, so it cannot be placed: see sb_geoids.
"""

from typing import Dict, Iterable, List

from justdata.shared.core.sod_years import sod_all_years
from justdata.shared.utils import ct_geography as ct

HMDA_TABLE = 'justdata-ncrc.shared.de_hmda'

# SOD gives a village, not its town, for some branches. Used only for a branch
# with no census tract.
_VILLAGE_TOWNS = {'cos cob': 'greenwich'}


def _norm(geoids: Iterable) -> List[str]:
    return sorted({ct.norm(g) for g in geoids if str(g or '').strip()})


def ct_choice(geoids: Iterable) -> List[str]:
    """The Connecticut areas in a list, planning regions before old counties."""
    gs = _norm(geoids)
    return [g for g in gs if ct.is_planning_region(g)] + [g for g in gs if ct.is_old_county(g)]


def _quoted(values: Iterable[str]) -> str:
    return ', '.join(f"'{v}'" for v in values)


def _hmda_in(geoid5: str) -> str:
    """SQL condition: the de_hmda row lies in this area. geoid5 is the planning
    region in every year, except on rows whose tract could not be placed in one
    (about 0.1% a year through 2023), which keep an old-county code."""
    if ct.is_old_county(geoid5):
        return ct.hmda_old_county_predicate(geoid5, '')
    tracts = [t for t in ct.tracts_in(geoid5) if t[2] == '0']
    return (f"(geoid5 = '{geoid5}' OR (geoid5 IN ({_quoted(ct.CT_OLD_COUNTIES)})"
            f" AND census_tract IN ({_quoted(tracts)})))")


def hmda_source(geoids: Iterable) -> str:
    """de_hmda for a FROM clause, Connecticut loans in the chosen area."""
    chosen = ct_choice(geoids)
    if not chosen:
        return f'`{HMDA_TABLE}`'
    whens = ' '.join(f"WHEN {_hmda_in(g)} THEN '{g}'" for g in chosen)
    return (f"(SELECT * REPLACE(CASE WHEN NOT STARTS_WITH(geoid5, '09') THEN geoid5 {whens} END AS geoid5) "
            f"FROM `{HMDA_TABLE}`)")


def _towns_in(geoid5: str) -> List[str]:
    """Lower-case towns (and known villages) of an old county or region."""
    side = 0 if ct.is_old_county(geoid5) else 1
    towns = {t for t, pair in ct._towns().items() if pair[side] == geoid5}
    return sorted(towns | {v for v, t in _VILLAGE_TOWNS.items() if t in towns})


def _sod_in(geoid5: str) -> str:
    """SQL condition: the SOD branch lies in this area. By tract; a branch with
    no tract by its town, or by its own code when the town is not known."""
    tract = "LPAD(CAST(geoid AS STRING), 11, '0')"
    by_tract = f'{tract} IN ({_quoted(ct.tracts_in(geoid5))})'
    if ct.is_old_county(geoid5):
        by_tract = f"(STARTS_WITH({tract}, '{geoid5}') OR {by_tract})"
    town = "LOWER(TRIM(IFNULL(city, '')))"
    known = _quoted(sorted(set(ct._towns()) | set(_VILLAGE_TOWNS)))
    return (f"({by_tract} OR (geoid IS NULL AND ({town} IN ({_quoted(_towns_in(geoid5))})"
            f" OR ({town} NOT IN ({known}) AND CAST(geoid5 AS STRING) = '{geoid5}'))))")


def sod_source(geoids: Iterable, project: str = 'justdata-ncrc') -> str:
    """Every SOD year for a FROM clause, Connecticut branches in the chosen area."""
    chosen = ct_choice(geoids)
    if not chosen:
        return sod_all_years(project)
    whens = ' '.join(f"WHEN {_sod_in(g)} THEN '{g}'" for g in chosen)
    return (f"(SELECT * REPLACE(CASE WHEN NOT STARTS_WITH(CAST(geoid5 AS STRING), '09') "
            f"THEN CAST(geoid5 AS STRING) {whens} END AS geoid5) FROM {sod_all_years(project)})")


def sod_region_source(project: str = 'justdata-ncrc') -> str:
    """SOD for building assessment areas from branches: every Connecticut branch
    under its planning region, the coding SOD itself uses from 2024."""
    return sod_source(ct.CT_PLANNING_REGIONS, project)


def hhi_groups(geoids: Iterable) -> List[List[str]]:
    """The county lists to run market concentration on. One branch can belong to
    an old county and a region that are both listed, and each market needs all its
    deposits, so old counties run on their own."""
    gs = _norm(geoids)
    old = [g for g in gs if ct.is_old_county(g)]
    rest = [g for g in gs if not ct.is_old_county(g)]
    if old and any(ct.is_planning_region(g) for g in rest):
        return [rest, old]
    return [gs] if gs else []


def _whole_state(geoids: Iterable) -> bool:
    gs = set(_norm(geoids))
    return gs >= set(ct.CT_OLD_COUNTIES) or gs >= set(ct.CT_PLANNING_REGIONS)


def sb_geoids(geoids: Iterable) -> List[str]:
    """Codes to read from CRA small business data, which reports Connecticut by
    old county through 2023 and by planning region from 2024. Only the whole
    state is the same area under both codings, so only then are both read."""
    gs = _norm(geoids)
    if _whole_state(gs):
        return sorted(set(gs) | set(ct.CT_OLD_COUNTIES) | set(ct.CT_PLANNING_REGIONS))
    return gs


def sb_missing_years(geoids: Iterable, years: Iterable) -> List[int]:
    """Years with no small business data for at least one chosen Connecticut area."""
    if _whole_state(geoids):
        return []
    ys = {int(y) for y in years}
    return sorted({y for g in ct_choice(geoids) for y in ys - set(ct.sb_years(g, ys))})


def sb_year_weights(geoids: Iterable, years: Iterable) -> Dict[str, float]:
    """How much each year's Connecticut small business loans count toward goals.

    Goals divide by every year of the run, but a chosen area has no data for the
    years reported under the other kind of code. Each kind's loans are scaled by
    run years over reported years, so its goal rests on the average of the years
    that have data. A year's loans are all of one kind, so the year decides. Empty
    when nothing is missing."""
    ys = sorted({int(y) for y in years})
    if not sb_missing_years(geoids, ys):
        return {}
    first = ct.SB_PLANNING_REGION_FIRST_YEAR
    weights = {str(y): len(ys) / sum((z < first) == (y < first) for z in ys) for y in ys}
    return weights if any(w != 1 for w in weights.values()) else {}


def sb_goal_columns_sql(geoids: Iterable, years: Iterable) -> str:
    """Extra columns for the goals query: the counts goals are set on. Empty when
    no Connecticut year is missing, which leaves the query as it was."""
    weights = sb_year_weights(geoids, years)
    if not weights:
        return ''
    whens = ' '.join(f"WHEN fs.year = '{y}' THEN {w!r}" for y, w in weights.items())
    weight = f"IF(STARTS_WITH(fs.geoid5, '09'), CASE {whens} ELSE 1 END, 1)"
    return ''.join(f',\n                    SUM(fs.{src} * {weight}) as {out}' for src, out in (
        ('sb_loans_count', 'sb_loans_total_goal'), ('lmict_loans_count', 'lmict_count_goal'),
        ('loans_rev_under_1m', 'loans_rev_under_1m_count_goal')))


def ct_note(geoids: Iterable) -> str:
    """Notes sheet text for a run with Connecticut areas; '' without any."""
    if not ct_choice(geoids):
        return ''
    return (
        "Connecticut has eight old counties and nine planning regions, and a region is not a group of old "
        "counties. Mortgage loans and bank branches are placed in the area chosen by census tract, or by town "
        "for a branch with no tract. If an old county and a region that overlap are both chosen for a bank, a "
        "loan or branch in both counts once, in the region. About 0.1% of mortgage loans a year through 2023 have "
        "no tract that lies in one region and are left out of planning region figures. Small business data are reported by old county "
        "through 2023 and by planning region from 2024, with no tract, so an area has small business figures "
        "only for the years reported under its own kind of code. The whole state has figures for every year.")


def sb_gap_warning(geoids: Iterable, years: Iterable, baseline_years: Iterable) -> str:
    """Warning when a chosen Connecticut area has no small business data for
    some years of the run; '' when none is missing."""
    missing = sb_missing_years(geoids, list(years) + list(baseline_years))
    if not missing:
        return ''
    text = (f"Connecticut small business data are missing for {', '.join(map(str, missing))} in at least one chosen "
            "area: the data use old counties through 2023 and planning regions from 2024.")
    if sb_missing_years(geoids, baseline_years):
        text += (" Connecticut goals for small business loan counts use the average of the baseline years that have "
                 "data. An area with no data in any baseline year has no goal.")
    return text
