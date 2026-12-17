"""Place FDIC Summary of Deposits branches in Connecticut planning regions.

DataExplorer reports Connecticut by planning region only (Jay, 2026-12-08).
SOD codes a Connecticut branch's geoid5 by old county through 2023, by planning
region from 2024 (with errors in 2024), so geoid5 cannot place a branch for
every year. The census tract (geoid) can: every 2020 tract is in exactly one
planning region (justdata/shared/utils/ct_geography.py). A branch with no usable
tract gets NULL here: it belongs to no region and no metro and is counted in
totals only, the same rule as loans.
"""
from justdata.shared.utils import ct_geography


def sod_region_geoid5_sql(alias: str = 's') -> str:
    """SQL expression for the county-level geoid5 of a SOD branch row.

    Non-Connecticut rows keep their own geoid5 (CAST to STRING). Connecticut
    rows (geoid5 starting 09) get the planning region found from the tract, or
    NULL when the tract is missing or maps to no single region."""
    a = f'{alias}.' if alias else ''
    geoid5 = f'CAST({a}geoid5 AS STRING)'
    tract = f"LPAD(CAST({a}geoid AS STRING), 11, '0')"
    whens = ' '.join(
        f"WHEN {tract} IN ({', '.join(repr(t) for t in ct_geography.tracts_in(region))}) THEN '{region}'"
        for region in ct_geography.CT_PLANNING_REGIONS)
    return (f"IF(STARTS_WITH({geoid5}, '{ct_geography.CT_STATE_FIPS}'), "
            f"CASE {whens} ELSE NULL END, {geoid5})")


def ct_old_county_list_sql() -> str:
    """Quoted, comma separated old county codes, for NOT IN filters."""
    return ', '.join(f"'{g}'" for g in ct_geography.CT_OLD_COUNTIES)
