#!/usr/bin/env python3
"""
BranchSight-specific data utilities for BigQuery and county reference.
Adapted from ncrc-test-apps branchsight.
"""

from justdata.shared.utils.bigquery_client import get_bigquery_client, escape_sql_string
from functools import lru_cache
from typing import List, Dict
from .config import PROJECT_ID
from justdata.shared.utils import ct_geography

# App name for per-app credential support
APP_NAME = 'BRANCHSIGHT'


def exact_county_matches(client, county_input: str) -> List[str]:
    """county_state values equal to county_input, ignoring case."""
    from google.cloud.bigquery import QueryJobConfig, ScalarQueryParameter
    job_config = QueryJobConfig(query_parameters=[
        ScalarQueryParameter('county', 'STRING', county_input.strip())])
    rows = client.query(
        "SELECT DISTINCT county_state FROM shared.cbsa_to_county "
        "WHERE LOWER(county_state) = LOWER(@county) ORDER BY county_state",
        job_config=job_config).result()
    return [row.county_state for row in rows]


def find_exact_county_match(county_input: str) -> list:
    """
    Find all possible county matches from the database.

    Args:
        county_input: County input in format "County, State" or "County State"

    Returns:
        List of possible county names from database (empty if none found).
        A Connecticut old county or planning region comes back as itself;
        execute_branch_query places its branches by tract.
    """
    try:
        ct_geo = ct_geography.geoid5_for_county_state(county_input)
        if ct_geo:
            return [ct_geography.county_state(ct_geo)]

        # For non-Connecticut counties, use BigQuery lookup
        client = get_bigquery_client(PROJECT_ID, app_name=APP_NAME)

        # The picker sends the exact county_state, so match it exactly first.
        # A substring match is wrong for 35 counties: "Kansas" is inside
        # "Arkansas" and "Smith County" inside "Deaf Smith County", and the
        # first sorted match was used (Johnson County, Kansas ran as Johnson
        # County, Arkansas).
        exact = exact_county_matches(client, county_input)
        if exact:
            return exact[:1]

        # Parse county and state
        if ',' in county_input:
            county_name, state = county_input.split(',', 1)
            county_name = county_name.strip()
            state = state.strip()
        else:
            parts = county_input.strip().split()
            if len(parts) >= 2:
                state = parts[-1]
                county_name = ' '.join(parts[:-1])
            else:
                county_name = county_input.strip()
                state = None

        # Escape apostrophes in county and state names for SQL
        escaped_county_name = escape_sql_string(county_name)
        escaped_state = escape_sql_string(state) if state else None

        # Build query to find matches
        if state:
            county_query = f"""
            SELECT DISTINCT county_state
        FROM shared.cbsa_to_county
        WHERE LOWER(county_state) LIKE LOWER('%{escaped_county_name}%')
        AND LOWER(county_state) LIKE LOWER('%{escaped_state}%')
        ORDER BY county_state
            """
        else:
            county_query = f"""
            SELECT DISTINCT county_state
        FROM shared.cbsa_to_county
        WHERE LOWER(county_state) LIKE LOWER('%{escaped_county_name}%')
        ORDER BY county_state
            """

        county_job = client.query(county_query)
        county_results = list(county_job.result())
        matches = [row.county_state for row in county_results]
        # Free-text input only: an ambiguous substring match is not a match.
        return matches if len(matches) == 1 else []
    except Exception as e:
        print(f"Error finding county match for {county_input}: {e}")
        import traceback
        traceback.print_exc()
        return []


def get_available_counties() -> List[str]:
    """Get list of available counties from the database."""
    try:
        print("Attempting to connect to BigQuery...")
        client = get_bigquery_client(PROJECT_ID, app_name=APP_NAME)
        query = """
        SELECT DISTINCT county_state
        FROM shared.cbsa_to_county
        ORDER BY county_state
        """
        print("Executing county query...")
        query_job = client.query(query)
        results = query_job.result()
        counties = [row.county_state for row in results]
        print(f"Fetched {len(counties)} counties from BigQuery")
        return counties
    except Exception as e:
        print(f"BigQuery not available: {e}")
        print("Using fallback county list...")
        # Return fallback list
        return get_fallback_counties()


def get_fallback_counties() -> List[str]:
    """Get a fallback list of counties for local development when BigQuery is not available."""
    return [
        "Montgomery County, Maryland",
        "Prince George's County, Maryland",
        "Baltimore County, Maryland",
        "Anne Arundel County, Maryland",
        "Los Angeles County, California",
        "San Diego County, California",
        "Orange County, California",
        "Cook County, Illinois",
        "DuPage County, Illinois",
        "Lake County, Illinois",
        "Harris County, Texas",
        "Dallas County, Texas",
        "Tarrant County, Texas",
        "Miami-Dade County, Florida",
        "Broward County, Florida",
        "Palm Beach County, Florida",
        "King County, Washington",
        "Pierce County, Washington",
        "Maricopa County, Arizona",
        "Pima County, Arizona",
        "New York County, New York",
        "Kings County, New York",
        "Queens County, New York",
        "Bronx County, New York",
        "Nassau County, New York",
        "Suffolk County, New York",
        "Philadelphia County, Pennsylvania",
        "Allegheny County, Pennsylvania",
        "Montgomery County, Pennsylvania",
        "Fulton County, Georgia",
        "Gwinnett County, Georgia",
        "Cobb County, Georgia",
        "Wayne County, Michigan",
        "Oakland County, Michigan",
        "Cuyahoga County, Ohio",
        "Franklin County, Ohio",
        "Hamilton County, Ohio"
    ]


def get_available_states() -> List[Dict[str, str]]:
    """
    Get list of all available states from the database.

    Returns:
        List of dictionaries with 'name' and 'code' keys
    """
    try:
        print("Attempting to get states from BigQuery...")
        client = get_bigquery_client(PROJECT_ID, app_name=APP_NAME)
        query = """
        SELECT DISTINCT
            TRIM(ARRAY_REVERSE(SPLIT(county_state, ','))[SAFE_OFFSET(0)]) as state_name
        FROM shared.cbsa_to_county
        WHERE county_state LIKE '%,%'
        ORDER BY state_name
        """
        print("Executing state query...")
        query_job = client.query(query)
        results = query_job.result()
        states = []
        for row in results:
            if row.state_name:
                states.append({'name': row.state_name, 'code': row.state_name})
        print(f"Fetched {len(states)} states from BigQuery")
        return states
    except Exception as e:
        print(f"BigQuery not available for states: {e}")
        print("Using fallback state list...")
        return get_fallback_states()


def get_fallback_states() -> List[Dict[str, str]]:
    """Get a comprehensive fallback list of all US states."""
    states = [
        {'name': 'Alabama', 'code': 'Alabama'},
        {'name': 'Alaska', 'code': 'Alaska'},
        {'name': 'Arizona', 'code': 'Arizona'},
        {'name': 'Arkansas', 'code': 'Arkansas'},
        {'name': 'California', 'code': 'California'},
        {'name': 'Colorado', 'code': 'Colorado'},
        {'name': 'Connecticut', 'code': 'Connecticut'},
        {'name': 'Delaware', 'code': 'Delaware'},
        {'name': 'District of Columbia', 'code': 'District of Columbia'},
        {'name': 'Florida', 'code': 'Florida'},
        {'name': 'Georgia', 'code': 'Georgia'},
        {'name': 'Hawaii', 'code': 'Hawaii'},
        {'name': 'Idaho', 'code': 'Idaho'},
        {'name': 'Illinois', 'code': 'Illinois'},
        {'name': 'Indiana', 'code': 'Indiana'},
        {'name': 'Iowa', 'code': 'Iowa'},
        {'name': 'Kansas', 'code': 'Kansas'},
        {'name': 'Kentucky', 'code': 'Kentucky'},
        {'name': 'Louisiana', 'code': 'Louisiana'},
        {'name': 'Maine', 'code': 'Maine'},
        {'name': 'Maryland', 'code': 'Maryland'},
        {'name': 'Massachusetts', 'code': 'Massachusetts'},
        {'name': 'Michigan', 'code': 'Michigan'},
        {'name': 'Minnesota', 'code': 'Minnesota'},
        {'name': 'Mississippi', 'code': 'Mississippi'},
        {'name': 'Missouri', 'code': 'Missouri'},
        {'name': 'Montana', 'code': 'Montana'},
        {'name': 'Nebraska', 'code': 'Nebraska'},
        {'name': 'Nevada', 'code': 'Nevada'},
        {'name': 'New Hampshire', 'code': 'New Hampshire'},
        {'name': 'New Jersey', 'code': 'New Jersey'},
        {'name': 'New Mexico', 'code': 'New Mexico'},
        {'name': 'New York', 'code': 'New York'},
        {'name': 'North Carolina', 'code': 'North Carolina'},
        {'name': 'North Dakota', 'code': 'North Dakota'},
        {'name': 'Ohio', 'code': 'Ohio'},
        {'name': 'Oklahoma', 'code': 'Oklahoma'},
        {'name': 'Oregon', 'code': 'Oregon'},
        {'name': 'Pennsylvania', 'code': 'Pennsylvania'},
        {'name': 'Puerto Rico', 'code': 'Puerto Rico'},
        {'name': 'Rhode Island', 'code': 'Rhode Island'},
        {'name': 'South Carolina', 'code': 'South Carolina'},
        {'name': 'South Dakota', 'code': 'South Dakota'},
        {'name': 'Tennessee', 'code': 'Tennessee'},
        {'name': 'Texas', 'code': 'Texas'},
        {'name': 'Utah', 'code': 'Utah'},
        {'name': 'Vermont', 'code': 'Vermont'},
        {'name': 'Virginia', 'code': 'Virginia'},
        {'name': 'Washington', 'code': 'Washington'},
        {'name': 'West Virginia', 'code': 'West Virginia'},
        {'name': 'Wisconsin', 'code': 'Wisconsin'},
        {'name': 'Wyoming', 'code': 'Wyoming'}
    ]
    return states


def expand_state_to_counties(state_code: str) -> List[str]:
    """
    Expand a state code/name to a list of counties in that state.

    Args:
        state_code: State name (e.g., "Delaware", "Maryland")

    Returns:
        List of county names in "County, State" format
    """
    try:
        all_counties = get_available_counties()
        # Filter counties by state name (state_code is the state name from the dropdown)
        # County format is "County Name, State"
        filtered = []
        for county in all_counties:
            if ',' in county:
                county_name, state_name = county.split(',', 1)
                state_name = state_name.strip()
                # Match by state name (case-insensitive)
                if state_name.lower() == state_code.lower():
                    filtered.append(county)
        return filtered
    except Exception as e:
        print(f"Error expanding state to counties: {e}")
        return []


def expand_metro_to_counties(metro_code: str) -> List[str]:
    """
    Expand a metro area code to a list of counties in that metro area.

    Args:
        metro_code: Metro area/CBSA code

    Returns:
        List of county names in "County, State" format
    """
    try:
        # For now, return empty list as metro expansion is not yet implemented
        # This can be implemented by querying the shared.cbsa_to_county table
        print(f"Metro expansion not yet implemented for code: {metro_code}")
        return []
    except Exception as e:
        print(f"Error expanding metro to counties: {e}")
        return []


def get_available_metro_areas() -> List[Dict[str, str]]:
    """
    Get list of all available metro areas (CBSAs) from the database.

    Returns:
        List of dictionaries with 'name' and 'code' keys
    """
    try:
        print("Attempting to get metro areas from BigQuery...")
        client = get_bigquery_client(PROJECT_ID, app_name=APP_NAME)
        query = """
        SELECT DISTINCT
            cbsa_name as metro_name,
            cbsa_code as metro_code
        FROM shared.cbsa_to_county
        WHERE cbsa_name IS NOT NULL AND cbsa_code IS NOT NULL
        ORDER BY cbsa_name
        """
        print("Executing metro areas query...")
        query_job = client.query(query)
        results = query_job.result()
        metros = []
        for row in results:
            if row.metro_name and row.metro_code:
                metros.append({'name': row.metro_name, 'code': str(row.metro_code)})
        print(f"Fetched {len(metros)} metro areas from BigQuery")
        return metros
    except Exception as e:
        print(f"BigQuery not available for metro areas: {e}")
        return []


def execute_branch_query(sql_template: str, county: str, years: List[int]) -> List[dict]:
    """
    Run the branch query for one county and all its years in one BigQuery job.

    Args:
        sql_template: SQL with @county (STRING) and @years (ARRAY<STRING>)
                      query parameters
        county: Exact county_state, as resolved by find_exact_county_match
        years: Years to include

    Returns:
        List of dictionaries containing query results
    """
    from google.cloud.bigquery import ArrayQueryParameter, QueryJobConfig, ScalarQueryParameter
    client = get_bigquery_client(PROJECT_ID, app_name=APP_NAME)
    params = [
        ScalarQueryParameter('county', 'STRING', county),
        ArrayQueryParameter('years', 'STRING', [str(y) for y in years]),
    ]
    ct_geo = ct_geography.geoid5_for_county_state(county)
    if ct_geo:
        sql_template = ct_branch_sql(sql_template, ct_geo)
        params.append(ScalarQueryParameter('ct_geoid5', 'STRING', ct_geo))
    job_config = QueryJobConfig(query_parameters=params)
    rows = client.query(sql_template, job_config=job_config).result(timeout=120)
    return [dict(row.items()) for row in rows]


def ct_branch_sql(sql_template: str, ct_geo: str) -> str:
    """branch_report.sql for a Connecticut old county or planning region.

    SOD codes Connecticut branches by old county through 2023 and by planning
    region from 2024, so matching the county name would give an old county no
    branches after 2023 and a region none before 2024 (JD-BS-301). Every branch
    is placed by its census tract instead (ct_geography.sod_predicate), and the
    rows carry the selected geography's geoid5 and name."""
    body = sql_template.replace('WHERE c.county_state = @county',
                                f'WHERE {ct_geography.sod_predicate([ct_geo], "s")}')
    if body == sql_template:
        raise ValueError('branch_report.sql no longer filters on c.county_state = @county')
    head, sep, order = body.rpartition('ORDER BY')
    return (f"SELECT * REPLACE(@ct_geoid5 AS geoid5, @county AS county_state) FROM (\n{head}\n)\n"
            f"{sep}{order}")


def area_comparison_sql(geoid5: str, year: int, ct_members: List[str] = None, project: str = PROJECT_ID) -> str:
    """Section 2's one query (Jay, 2026-12-10): branch counts for the county,
    the rest of its metro, its state and the nation in one year, in a single
    scan of the year's SOD table with conditional sums.

    Branches are unique uninumbr, and the tract types are Table 1's flags
    (br_lmi, br_minority), so the county figures equal Table 1's. The metro is
    the other counties of the county's CBSA (shared metro_ctes); the subject
    columns match METRO_SELECT's names so shared metro_info() reads the row.
    other_counties counts every county in `members`, with branches or not.
    A Connecticut geography is placed by tract, as in branch_report.sql;
    ct_members are the other geographies of its CBSA (see area_comparison)."""
    from justdata.shared.core.sod_years import SOD_LATEST_YEAR
    from justdata.shared.reporting.area_comparison import metro_ctes
    g5 = str(geoid5).zfill(5)
    table = 'sod' if int(year) == SOD_LATEST_YEAR else 'sod_legacy'
    if ct_geography.is_ct(g5):
        in_county = ct_geography.sod_predicate([g5], 'b')
        in_metro = ct_geography.sod_predicate(ct_members, 'b') if ct_members else 'FALSE'
    else:
        in_county = f"b.geoid5 = '{g5}'"
        in_metro = "b.geoid5 IN (SELECT geoid5 FROM members)"

    def sums(area: str, flag: str) -> str:
        return (f"SUM(IF({flag}, 1, 0)) AS {area}_total,\n"
                f"            SUM(IF({flag} AND b.lmi = 1 AND b.mmct = 0, 1, 0)) AS {area}_lmi_only,\n"
                f"            SUM(IF({flag} AND b.lmi = 0 AND b.mmct = 1, 1, 0)) AS {area}_mmct_only,\n"
                f"            SUM(IF({flag} AND b.lmi = 1 AND b.mmct = 1, 1, 0)) AS {area}_both")
    return metro_ctes(project, g5) + f""",
        branches AS (
            SELECT uninumbr, ANY_VALUE(geoid5) AS geoid5, ANY_VALUE(geoid) AS geoid,
                   MAX(br_lmi) AS lmi, MAX(br_minority) AS mmct
            FROM `{project}.branchsight.{table}`
            WHERE year = '{int(year)}'
            GROUP BY uninumbr
        ),
        b AS (
            SELECT lmi, mmct, {in_county} AS in_county, {in_metro} AS in_metro,
                   SUBSTR(geoid5, 1, 2) = '{g5[:2]}' AS in_state
            FROM branches b
        )
        SELECT
            (SELECT cbsa_code FROM subject) AS cbsa_code,
            (SELECT cbsa FROM subject) AS cbsa_name,
            (SELECT omb_metro_micro FROM subject) AS metro_micro,
            (SELECT COUNT(*) FROM members) AS other_counties,
            {sums('county', 'b.in_county')},
            {sums('metro', 'b.in_metro')},
            {sums('state', 'b.in_state')},
            {sums('national', 'TRUE')}
        FROM b"""


def geoid5_for_county(county_state: str) -> str:
    """The five-digit geoid5 of an exact county_state ('' when not found)."""
    ct_geo = ct_geography.geoid5_for_county_state(county_state)
    if ct_geo:
        return ct_geo
    from google.cloud.bigquery import QueryJobConfig, ScalarQueryParameter
    client = get_bigquery_client(PROJECT_ID, app_name=APP_NAME)
    rows = list(client.query(
        "SELECT LPAD(CAST(geoid5 AS STRING), 5, '0') AS geoid5 FROM shared.cbsa_to_county "
        "WHERE county_state = @county ORDER BY IFNULL(antiquated, 0), geoid5 LIMIT 1",
        job_config=QueryJobConfig(query_parameters=[ScalarQueryParameter('county', 'STRING', county_state)])
    ).result(timeout=60))
    return rows[0].geoid5 if rows else ''


def area_comparison_sums(geoid5: str, year: int) -> Dict:
    """Run area_comparison_sql and return its one row as a dict. A Connecticut
    geography first reads the other geographies of its CBSA (a small lookup),
    since SOD codes its branches by tract, not by the CBSA's county codes."""
    from justdata.shared.reporting.area_comparison import metro_ctes
    client = get_bigquery_client(PROJECT_ID, app_name=APP_NAME)
    g5 = str(geoid5).zfill(5)
    members = None
    if ct_geography.is_ct(g5):
        members = [r.geoid5 for r in client.query(
            metro_ctes(PROJECT_ID, g5) + "\nSELECT geoid5 FROM members ORDER BY geoid5").result(timeout=60)]
    rows = list(client.query(area_comparison_sql(g5, year, members)).result(timeout=120))
    return dict(rows[0].items()) if rows else {}


def get_available_years() -> List[int]:
    """
    Get list of available years from the FDIC SOD data.

    Returns:
        List of years as integers
    """
    try:
        client = get_bigquery_client(PROJECT_ID, app_name=APP_NAME)
        from justdata.shared.core.sod_years import sod_all_years
        query = f"""
        SELECT DISTINCT year
        FROM {sod_all_years(PROJECT_ID)}
        WHERE year IS NOT NULL
        ORDER BY year DESC
        """
        query_job = client.query(query)
        results = query_job.result()
        years = [int(row.year) for row in results]
        print(f"Fetched {len(years)} years from BigQuery: {years}")
        return years
    except Exception as e:
        print(f"BigQuery not available for years: {e}")
        # Return fallback years, newest first
        from justdata.shared.core.sod_years import sod_available_years
        return sorted(sod_available_years(), reverse=True)


# ACS 5-year vintage for the Geography Context table (the page states it).
@lru_cache(maxsize=512)
def tract_context(geoid5: str) -> Dict:
    """Census tract counts and population for one county, by LMI and
    majority-minority status, from the FFIEC census file (shared.census,
    latest year). These are the same definitions the SOD branch flags use:
    br_lmi is FFIEC income level low or moderate (tract median family income
    below 80% of the area median), and br_minority is a minority share of
    50% or more (checked against every 2025 branch, 2026-10-13). Tracts with
    no population are left out, and so is the FFIEC county summary row
    (tract 999999), which repeats the county totals and would double them.
    """
    from google.cloud.bigquery import QueryJobConfig, ScalarQueryParameter
    client = get_bigquery_client(PROJECT_ID, app_name=APP_NAME)
    job_config = QueryJobConfig(query_parameters=[ScalarQueryParameter('geoid5', 'STRING', geoid5)])
    # shared.census codes Connecticut tracts by planning region only; an old
    # county takes its tracts from the Connecticut tract lookup.
    where = "CONCAT(state_code, county_code) = @geoid5 "
    if ct_geography.is_old_county(geoid5):
        tracts = ', '.join(f"'{t}'" for t in ct_geography.tracts_in(geoid5))
        where = f"LPAD(CAST(geoid AS STRING), 11, '0') IN ({tracts}) "
    rows = list(client.query(
        "SELECT year, income_level, minority_population, total_persons FROM shared.census "
        "WHERE " + where +
        "AND NOT ENDS_WITH(LPAD(CAST(geoid AS STRING), 11, '0'), '999999') "
        "AND year = (SELECT MAX(year) FROM shared.census)",
        job_config=job_config).result())
    groups = {k: {'tracts': 0, 'population': 0} for k in ('all', 'lmi_only', 'mmct_only', 'both')}
    for row in rows:
        pop = int(row.total_persons or 0)
        if pop <= 0:
            continue
        is_lmi = row.income_level in (1, 2)
        is_mmct = row.minority_population is not None and row.minority_population >= 50
        key_ = 'both' if is_lmi and is_mmct else 'lmi_only' if is_lmi else 'mmct_only' if is_mmct else None
        for k in ('all', key_):
            if k:
                groups[k]['tracts'] += 1
                groups[k]['population'] += pop
    return {'ffiec_year': int(rows[0].year) if rows else None, 'groups': groups}
