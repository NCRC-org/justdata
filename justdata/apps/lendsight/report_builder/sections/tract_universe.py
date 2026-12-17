"""The census tracts of a report area, from the FFIEC tract file (shared.census).

One lookup serves two published methods:

- Minority population quartiles: percentiles of the minority share across ALL
  census tracts of the area, loans or not.
- Population Share: the share of the area's people living in tracts of each
  income or minority category, counting every populated tract of the area.

The area (the "universe"):

- LendSight: the CBSA of the report's county (every county in the same CBSA in
  shared.cbsa_to_county, with the same `antiquated` flag). A county outside any
  CBSA is its own universe.
- DataExplorer Area Report: the selected counties exactly (its coordinator sets
  the scope with set_tract_scope), so the area is whatever the user selected.

Vintage: the FFIEC year is the latest data year in the report (df['year']),
read from shared.census_legacy for 2018-2025 and shared.census for 2026 on
(lmi_definition.census_table). When that year is not loaded, the newest FFIEC
year at or before it is used. A multi-year report is therefore classified on its
latest year's tract boundaries (2020 tracts from 2022 on); earlier-year loans are
placed with the cutoffs by their own reported tract minority share.

Read-only: nothing here creates or changes a BigQuery table or view.
"""
import contextvars
import logging
import time
from typing import Any, Dict, List, Optional

import pandas as pd

logger = logging.getLogger(__name__)

_SCOPE: contextvars.ContextVar = contextvars.ContextVar('tract_universe_scope', default=None)
_CACHE: Dict[Any, Any] = {}
_CACHE_SECONDS = 600
_CACHE_MAX = 32

# Which smaller universe the last lookup for an area used, by (counties, expand, year):
# 'counties' when the metro lookup failed (the selected counties' tracts),
# 'loan_tracts' when the tract file failed (the tracts in the loan data), '' for the
# full universe. Read by tract_universe_note so the table can say so.
_FALLBACK: Dict[Any, str] = {}

FALLBACK_NOTES = {
    'counties': ('The metro area lookup was unavailable, so the minority quartile cutoffs use the tracts of the '
                 'selected counties, not every tract in the CBSA.'),
    'loan_tracts': ('The census tract file was unavailable, so the minority quartile cutoffs use the census tracts '
                    'in the loan data, not every tract in the CBSA.'),
}


def tract_universe_note(df: pd.DataFrame) -> str:
    """One sentence for the tract tables' source line when the lookup used a
    smaller universe than the CBSA (see FALLBACK_NOTES); empty otherwise."""
    scope = _SCOPE.get()
    if scope:
        counties, expand = list(scope['counties']), scope['expand_cbsa']
    else:
        counties, expand = _county_codes(df), True
    return FALLBACK_NOTES.get(_FALLBACK.get((tuple(counties), expand, _report_year(df))), '')


def set_tract_scope(counties: List[str], app_name: str = 'dataexplorer', expand_cbsa: bool = False):
    """Fix the report's universe to these counties (used by the DataExplorer Area
    Report). Returns a token for reset_tract_scope."""
    return _SCOPE.set({'counties': sorted({str(c).zfill(5) for c in counties or []}),
                       'app_name': app_name, 'expand_cbsa': bool(expand_cbsa)})


def reset_tract_scope(token) -> None:
    _SCOPE.reset(token)


def clear_tract_universe_cache() -> None:
    _CACHE.clear()
    _FALLBACK.clear()


def _county_codes(df: pd.DataFrame) -> List[str]:
    """5-digit county codes in the dataframe. LendSight's HMDA rows carry geoid5
    and the 11-digit tract_code, not state_fips and county_fips, so a lookup on
    those alone found no county and every Population Share showed a dash (testing,
    2026-12-06). DataExplorer rows carry state_fips and county_fips."""
    codes = set()
    if 'geoid5' in df.columns:
        codes |= {str(v).zfill(5) for v in df['geoid5'].dropna().unique() if str(v).strip().isdigit()}
    if not codes and 'state_fips' in df.columns and 'county_fips' in df.columns:
        codes |= {f"{int(r.state_fips):02d}{int(r.county_fips):03d}"
                  for r in df[['state_fips', 'county_fips']].dropna().drop_duplicates().itertuples()}
    if not codes and 'tract_code' in df.columns:
        codes |= {str(v).zfill(11)[:5] for v in df['tract_code'].dropna().unique()
                  if str(v).strip().isdigit() and len(str(v).strip()) >= 10}
    if not codes:
        logger.warning("No county codes in dataframe (geoid5, state_fips/county_fips or tract_code). "
                       "Cannot look up tract population.")
    return sorted(codes)


def _report_year(df: pd.DataFrame) -> Optional[int]:
    try:
        return int(pd.to_numeric(df['year'], errors='coerce').max()) if 'year' in df.columns else None
    except (TypeError, ValueError):
        return None


def _cbsa_counties(client, project_id: str, counties: List[str]) -> List[str]:
    """Every county in the same CBSA (and `antiquated` set) as any of `counties`,
    the counties themselves included. Same membership as the shared metro_ctes."""
    from google.cloud import bigquery
    from justdata.shared.reporting.area_comparison import CBSA_TABLE
    sql = f"""
        SELECT DISTINCT LPAD(CAST(g.geoid5 AS STRING), 5, '0') AS geoid5
        FROM `{project_id}.{CBSA_TABLE}` g JOIN (
            SELECT DISTINCT cbsa_code, IFNULL(antiquated, 0) AS antiquated
            FROM `{project_id}.{CBSA_TABLE}`
            WHERE LPAD(CAST(geoid5 AS STRING), 5, '0') IN UNNEST(@counties)
              AND cbsa_code IS NOT NULL AND cbsa_code != '99999' AND omb_metro_micro IS NOT NULL
        ) s ON g.cbsa_code = s.cbsa_code AND IFNULL(g.antiquated, 0) = s.antiquated
    """
    job = client.query(sql, job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ArrayQueryParameter('counties', 'STRING', counties)]))
    return sorted(str(r.geoid5).zfill(5) for r in job.result())


def _in_ct_scope(geoid: str, ct_tracts: set, old_counties: set) -> bool:
    return geoid in ct_tracts or geoid[:5] in old_counties


def get_tract_population_data_for_counties(df: pd.DataFrame, app_name: str = 'lendsight') -> Dict[str, Dict[str, Any]]:
    """
    Every populated census tract of the report's area (see the module notes), from
    the FFIEC census tract file in BigQuery (`shared.census` and `census_legacy`,
    the same files that supply HMDA's tract income and minority fields).

    This replaced a Census API call (ACS 2018 to 2022) that asked for `tract` as a
    data variable. The API rejects that, so every call failed and the population
    shares fell back to tract counts: each minority quartile showed exactly 25%
    (DataExplorer Atlanta Area Report, 2026-12-03).

    Returns:
        Dictionary mapping the 11-digit tract GEOID to {geoid, total_population,
        minority_percentage, income_level (FFIEC 1 to 4, or None)}. Connecticut
        tracts are keyed under both codings with one shared entry. Empty when the
        lookup fails (callers then fall back to the tracts in the loan rows).
    """
    scope = _SCOPE.get()
    if scope:
        counties, expand = list(scope['counties']), scope['expand_cbsa']
        if app_name == 'lendsight':
            app_name = scope['app_name']
    else:
        counties, expand = _county_codes(df), True
    if not counties:
        return {}
    year = _report_year(df)

    cache_key = (tuple(counties), expand, app_name, year)
    note_key = (tuple(counties), expand, year)
    hit = _CACHE.get(cache_key)
    if hit and time.time() - hit[0] < _CACHE_SECONDS:
        return hit[1]

    try:
        from google.cloud import bigquery
        from justdata.apps.lendsight.config import PROJECT_ID
        from justdata.shared.reporting.lmi_definition import CENSUS_TABLE, census_table
        from justdata.shared.utils import ct_geography
        from justdata.shared.utils.bigquery_client import get_bigquery_client

        # Each app's own service account can read justdata-ncrc.shared; the general
        # account used when no app_name is given cannot, so on Cloud Run the lookup
        # failed and the shares fell back to tract counts (testing, 2026-12-03).
        client = get_bigquery_client(PROJECT_ID, app_name=app_name)

        fallback = ''
        if expand:
            try:
                counties = sorted(set(counties) | set(_cbsa_counties(client, PROJECT_ID, counties)))
            except Exception as e:  # the report's own counties are still a valid, smaller universe
                fallback = 'counties'
                logger.warning(f"CBSA county lookup failed, using the report's counties only: {e}")

        # shared.census codes Connecticut tracts by planning region only: for any
        # Connecticut code read the whole state, then keep only the tracts of the
        # area's counties or regions (ct_geography.tracts_in) and key each tract
        # both ways, so old counties and old-county-coded HMDA tracts find their people.
        ct_codes = [c for c in counties if ct_geography.is_ct(c)]
        query_counties = counties
        if ct_codes:
            query_counties = sorted(set(counties) | set(ct_geography.CT_PLANNING_REGIONS))
        ct_tracts = {t for c in ct_codes for t in ct_geography.tracts_in(c)}
        old_counties = {c for c in ct_codes if ct_geography.is_old_county(c)}

        tables = [census_table(year)] if year else [CENSUS_TABLE]
        if tables[0] != CENSUS_TABLE:
            tables.append(CENSUS_TABLE)  # if the year-matched table cannot be read
        year_filter = ' AND CAST(year AS INT64) <= @year' if year else ''
        rows, last_error = None, None
        for table in tables:
            sql = f"""
                SELECT LPAD(CAST(geoid AS STRING), 11, '0') AS geoid, total_persons, minority_population,
                       income_level, CAST(year AS INT64) AS data_year
                FROM `{PROJECT_ID}.{table}`
                WHERE SUBSTR(LPAD(CAST(geoid AS STRING), 11, '0'), 1, 5) IN UNNEST(@counties)
                  AND total_persons > 0
                  -- FFIEC adds a county summary row (tract 999999) for 1,747 counties; it is not a tract.
                  AND SUBSTR(LPAD(CAST(geoid AS STRING), 11, '0'), 6, 6) != '999999'
                  AND CAST(year AS INT64) = (SELECT MAX(CAST(year AS INT64)) FROM `{PROJECT_ID}.{table}`
                                             WHERE TRUE{year_filter})
            """
            params = [bigquery.ArrayQueryParameter('counties', 'STRING', query_counties)]
            if year:
                params.append(bigquery.ScalarQueryParameter('year', 'INT64', year))
            try:
                rows = list(client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result())
                break
            except Exception as e:
                last_error = e
                logger.warning(f"Tract lookup on {table} failed: {e}")
        if rows is None:
            raise last_error

        tract_data = {}
        for row in rows:
            geoid = str(row.geoid)
            if geoid.startswith(ct_geography.CT_STATE_FIPS) and not _in_ct_scope(geoid, ct_tracts, old_counties):
                continue
            level = getattr(row, 'income_level', None)
            tract_data[geoid] = {
                'geoid': geoid,
                'total_population': float(row.total_persons),
                'minority_percentage': float(row.minority_population) if row.minority_population is not None else None,
                'income_level': int(level) if level is not None and 1 <= int(level) <= 4 else None,
            }
        result = ct_geography.with_both_codings(tract_data) if ct_codes else tract_data
        if result:
            if len(_CACHE) >= _CACHE_MAX:
                _CACHE.clear()
                _FALLBACK.clear()
            _CACHE[cache_key] = (time.time(), result)
        _FALLBACK[note_key] = fallback if result else 'loan_tracts'
        return result
    except Exception as e:
        logger.error(f"Tract population lookup failed for {len(counties)} counties ({app_name}): {e}")
        _FALLBACK[note_key] = 'loan_tracts'
        return {}
