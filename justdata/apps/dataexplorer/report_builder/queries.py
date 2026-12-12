"""Census ACS housing data queries for the area report builder."""
import logging
import os
import time
from typing import Any, Dict, List, Optional

import pandas as pd
import requests
from requests.exceptions import HTTPError, RequestException, Timeout

from justdata.apps.dataexplorer.report_builder.pooled_medians import MEDIAN_ITEMS, bracket_variables
from justdata.shared.utils import ct_geography
from justdata.shared.utils.acs_vintage import ACS5_LATEST_YEAR, acs5_attempt_years
from justdata.shared.utils.ct_census import census_get

logger = logging.getLogger(__name__)

# ACS B25091 rows holding owners paying 30 percent or more of income: with a mortgage then without.
OWNER_BURDEN_ROWS = (8, 9, 10, 11, 19, 20, 21, 22)


def _census_api_request_with_retry(
    url: str,
    params: dict,
    max_retries: int = 3,
    base_delay: float = 1.0,
    timeout: int = 15,
    description: str = "Census API"
) -> Optional[dict]:
    """
    Make a Census API request with retry logic and exponential backoff.

    Args:
        url: The API endpoint URL
        params: Query parameters for the request
        max_retries: Maximum number of retry attempts
        base_delay: Base delay in seconds for exponential backoff
        timeout: Request timeout in seconds
        description: Description for logging

    Returns:
        Parsed JSON response or None if all retries failed
    """
    last_error = None

    for attempt in range(max_retries):
        try:
            if attempt > 0:
                # Exponential backoff with jitter
                delay = base_delay * (2 ** attempt) + (time.time() % 1)
                logger.info(f"[{description}] Retry {attempt + 1}/{max_retries} after {delay:.1f}s delay...")
                time.sleep(delay)

            # census_get is requests.get for every area except Connecticut, where a
            # county-level answer the Census Bureau does not publish is built from tracts.
            response = census_get(url, params=params, timeout=timeout)

            # No content: the Census Bureau does not publish this figure. Retrying cannot help.
            if response.status_code == 204:
                logger.info(f"[{description}] No content (204), not published for this area and period")
                return None

            # Handle rate limiting (429) and service unavailable (503)
            if response.status_code == 429:
                logger.warning(f"[{description}] Rate limited (429), will retry...")
                last_error = "Rate limited (429)"
                continue

            if response.status_code == 503:
                logger.warning(f"[{description}] Service unavailable (503), will retry...")
                last_error = "Service unavailable (503)"
                continue

            if response.status_code != 200:
                logger.warning(f"[{description}] HTTP {response.status_code}: {response.text[:200]}")
                last_error = f"HTTP {response.status_code}"
                continue

            # Parse JSON response
            try:
                data = response.json()
                if data and len(data) > 1:
                    return data
                else:
                    logger.warning(f"[{description}] Empty or invalid response")
                    last_error = "Empty response"
                    continue
            except Exception as json_err:
                logger.warning(f"[{description}] JSON parse error: {json_err}. Response preview: {response.text[:300]}")
                last_error = f"JSON parse error: {json_err}"
                continue

        except Timeout:
            logger.warning(f"[{description}] Request timed out (timeout={timeout}s)")
            last_error = "Timeout"
            continue
        except RequestException as e:
            logger.warning(f"[{description}] Request failed: {e}")
            last_error = str(e)
            continue
        except Exception as e:
            logger.warning(f"[{description}] Unexpected error: {e}")
            last_error = str(e)
            continue

    logger.error(f"[{description}] All {max_retries} retries failed. Last error: {last_error}")
    return None


# The 2006 to 2010 ACS is published on 2000 census tracts. The tract lookups in
# ct_geography place 2010 and 2020 tracts only, so a Connecticut planning region cannot be
# added up exactly for that period and it is left empty rather than estimated.
_LAST_ACS_YEAR_ON_2000_TRACTS = 2010


def _region_period_not_placeable(geoid5: str, year: int) -> bool:
    return (ct_geography.geo_type(geoid5) == ct_geography.PLANNING_REGION
            and int(year) <= _LAST_ACS_YEAR_ON_2000_TRACTS)


# Delay between Census API calls to avoid rate limiting
_CENSUS_API_DELAY = 0.3  # 300ms between requests


def _newest_acs_year(acs_type):
    from justdata.apps.dataexplorer import cache_utils
    return cache_utils.load_newest_acs_year(acs_type)


def _remember_acs_year(acs_type, year):
    from justdata.apps.dataexplorer import cache_utils
    cache_utils.save_newest_acs_year(acs_type, year)


def _bracket_int(v) -> int:
    try:
        return int(float(v)) if v and v != 'null' else 0
    except (ValueError, TypeError):
        return 0


def _add_median_brackets(result: Dict[str, Dict[str, Any]], api_key: str) -> None:
    """Fill period_data['median_brackets'] for every county in result.

    Bracket counts (B19001, B25075, B25063, B25094) are used only to pool medians across
    several counties. The Census API answers several counties of one state in one request
    (for=county:031,033), so there is one request per state, period (at the year that period
    was fetched in) and table, not one per county. Rows are matched back to counties by the
    county column. A county missing from the answer, or a request that fails, leaves that
    item out, and the combined median for the item is then empty. Connecticut is requested
    one county at a time because its planning regions are built from tracts by census_get.
    """
    groups: Dict[tuple, List[str]] = {}
    for geoid5, county_data in result.items():
        for period_key, period_data in county_data['time_periods'].items():
            year = period_data.get('bracket_year')
            if year is None:
                continue
            state_fips = geoid5[:2]
            key = (period_key, int(year), state_fips, geoid5 if ct_geography.is_ct(geoid5) else '')
            groups.setdefault(key, []).append(geoid5)

    from justdata.apps.dataexplorer import cache_utils

    for (period_key, year, state_fips, _), all_members in groups.items():
        for item in MEDIAN_ITEMS:
            bracket_vars = bracket_variables(item, year)
            table = MEDIAN_ITEMS[item][0]
            # Counties already answered for this year and table come from the cache; only
            # the others are requested. A cache read that fails counts as a miss.
            members = []
            for geoid5 in all_members:
                try:
                    stored = cache_utils.load_bracket_counts(year, 'acs5', table, state_fips, geoid5[2:])
                except Exception:
                    stored = None
                if stored is not None and len(stored) == len(bracket_vars):
                    result[geoid5]['time_periods'][period_key]['median_brackets'][item] = stored
                else:
                    members.append(geoid5)
            if not members:
                continue
            names = ', '.join(members)
            try:
                data = _census_api_request_with_retry(
                    url=f"https://api.census.gov/data/{year}/acs/acs5",
                    params={
                        'get': ','.join(bracket_vars),
                        'for': 'county:' + ','.join(g[2:] for g in members),
                        'in': f'state:{state_fips}',
                        'key': api_key
                    },
                    max_retries=2,
                    base_delay=0.5,
                    timeout=15,
                    description=f"{MEDIAN_ITEMS[item][0]} brackets for state {state_fips} ({year})"
                )
                time.sleep(_CENSUS_API_DELAY)
            except Exception as e:
                logger.warning(f"Could not fetch {MEDIAN_ITEMS[item][0]} brackets for {names} ({year}): {e}")
                continue
            if not data or len(data) < 2:
                logger.warning(f"No {MEDIAN_ITEMS[item][0]} brackets returned for {names} ({year})")
                continue
            header = data[0]
            if 'county' not in header:
                logger.warning(f"{MEDIAN_ITEMS[item][0]} brackets for {names} ({year}) had no county column")
                continue
            by_county = {}
            for row in data[1:]:
                record = dict(zip(header, row))
                by_county[str(record.get('county'))] = record
            for geoid5 in members:
                record = by_county.get(geoid5[2:])
                if record is None:
                    logger.warning(f"{MEDIAN_ITEMS[item][0]} brackets missing for {geoid5} ({year})")
                    continue
                counts = [record.get(v) for v in bracket_vars]
                if all(c is not None for c in counts):
                    ints = [_bracket_int(c) for c in counts]
                    result[geoid5]['time_periods'][period_key]['median_brackets'][item] = ints
                    try:
                        cache_utils.save_bracket_counts(year, 'acs5', table, state_fips, geoid5[2:], ints)
                    except Exception:
                        pass


def _resolve_census_api_key(api_key: Optional[str] = None) -> Optional[str]:
    """The given key, else CENSUS_API_KEY from the unified env or the environment."""
    if api_key is None:
        # Use unified_env to ensure .env file is loaded (same as census population functions)
        try:
            from justdata.shared.utils.unified_env import ensure_unified_env_loaded, get_unified_config
            ensure_unified_env_loaded(verbose=False)
            config = get_unified_config(load_env=True, verbose=False)
            api_key = config.get('CENSUS_API_KEY')
            if api_key:
                logger.info(f"[DEBUG] Got CENSUS_API_KEY from unified_env (length: {len(api_key)})")
        except ImportError:
            logger.warning("Could not import unified_env, falling back to direct env check")

        # Fallback to direct env check
        if not api_key:
            api_key = os.getenv('CENSUS_API_KEY') or os.getenv('census_api_key')
    return api_key


def fetch_acs_housing_data(geoids: List[str], api_key: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """
    Fetch ACS housing data for multiple counties.
    
    Fetches:
    - Median home value (B25077_001E)
    - Median selected monthly owner costs (B25088_001E)
    - Median gross rent (B25064_001E)
    - Owner cost burden (B25091_001E - median selected monthly owner costs as % of income)
    - Rental burden (B25070_001E - gross rent as % of income)
    - Owner occupied units (B25003_002E)
    - Total occupied units (B25003_001E)
    - Total housing units (B25001_001E)
    - 1-unit detached (B25024_002E)
    - 1-unit attached (B25024_003E)
    - 2 units (B25024_004E)
    - 3-4 units (B25024_005E)
    - Mobile home (B25024_010E)
    - Owner occupied by race/ethnicity (B25003B_002E, B25003C_002E, B25003D_002E, B25003E_002E, B25003F_002E, B25003G_002E, B25003H_002E, B25003I_002E)
    
    Args:
        geoids: List of 5-digit GEOID5 codes (counties)
        api_key: Census API key (if None, tries CENSUS_API_KEY env var)
    
    Returns:
        Dictionary mapping geoid5 to housing data with structure:
        {
            'geoid5': {
                'time_periods': {
                    'acs_2006_2010': {...},
                    'acs_2016_2020': {...},
                    'acs_recent': {...}
                }
            }
        }
    """
    api_key = _resolve_census_api_key(api_key)

    if not api_key:
        logger.error("[CRITICAL] CENSUS_API_KEY not set - cannot fetch housing data")
        return {}
    
    if not geoids:
        return {}
    
    # Group geoids by state for efficient processing
    counties_by_state = {}
    for geoid in geoids:
        if len(geoid) != 5:
            continue
        state_fips = geoid[:2]
        county_fips = geoid[2:]
        if state_fips not in counties_by_state:
            counties_by_state[state_fips] = []
        counties_by_state[state_fips].append({
            'geoid5': geoid,
            'county_fips': county_fips
        })
    
    result = {}
    
    # Housing variables to fetch (split into two groups to avoid API issues)
    # Basic housing variables
    housing_vars = [
        'NAME',
        'B25077_001E',  # Median value (dollars) - Owner-occupied housing units
        'B25088_001E',  # Median selected monthly owner costs (dollars) - Owner-occupied housing units
        'B25064_001E',  # Median gross rent (dollars)
        'B19013_001E',  # Median household income (dollars)
        'B25003_001E',  # Total occupied housing units
        'B25003_002E',  # Owner-occupied housing units
        'B25001_001E',  # Total housing units
        'B25024_002E',  # 1-unit, detached
        'B25024_003E',  # 1-unit, attached
        'B25024_004E',  # 2 units
        'B25024_005E',  # 3-4 units
        'B25024_006E',  # 5-9 units
        'B25024_007E',  # 10-19 units
        'B25024_008E',  # 20-49 units
        'B25024_009E',  # 50 or more units
        'B25024_010E',  # Mobile home
        # Owner occupied by race/ethnicity
        'B25003B_002E',  # Black or African American alone - Owner-occupied
        'B25003C_002E',  # American Indian and Alaska Native alone - Owner-occupied
        'B25003D_002E',  # Asian alone - Owner-occupied
        'B25003E_002E',  # Native Hawaiian and Other Pacific Islander alone - Owner-occupied
        'B25003F_002E',  # Some other race alone - Owner-occupied
        'B25003G_002E',  # Two or more races - Owner-occupied
        'B25003H_002E',  # White alone, not Hispanic or Latino - Owner-occupied
        'B25003I_002E',  # Hispanic or Latino - Owner-occupied
        # Total occupied by race/ethnicity (for calculating percentages)
        'B25003B_001E',  # Black or African American alone - Total occupied
        'B25003C_001E',  # American Indian and Alaska Native alone - Total occupied
        'B25003D_001E',  # Asian alone - Total occupied
        'B25003E_001E',  # Native Hawaiian and Other Pacific Islander alone - Total occupied
        'B25003F_001E',  # Some other race alone - Total occupied
        'B25003G_001E',  # Two or more races - Total occupied
        'B25003H_001E',  # White alone, not Hispanic or Latino - Total occupied
        'B25003I_001E',  # Hispanic or Latino - Total occupied
        # NOTE: B25032 variables temporarily removed - may not exist for all ACS years
        # Will add back after testing if they cause API failures
        # NOTE: B25070 and B25091 burden variables removed - will fetch separately
    ]
    
    # Rent burden variables (B25070): Gross rent as percentage of income
    # We need categories to calculate % of renters who are burdened (30%+)
    rent_burden_vars = [
        'B25070_001E',  # Total renters
        'B25070_007E',  # 30.0 to 34.9 percent
        'B25070_008E',  # 35.0 to 39.9 percent
        'B25070_009E',  # 40.0 to 49.9 percent
        'B25070_010E',  # 50.0 percent or more
    ]
    
    # Owner cost burden variables (B25091): Selected monthly owner costs as percentage of income
    # We need categories to calculate % of owners who are burdened (30%+)
    # B25091 rows: _001 total owners; with a mortgage _008 to _011 (30.0 to 34.9, 35.0 to 39.9,
    # 40.0 to 49.9, 50.0 or more); without a mortgage _019 to _022 (same bands). _007 and _018 are
    # 25.0 to 29.9 percent, which is not burdened.
    owner_burden_vars = ['B25091_001E'] + [f'B25091_{n:03d}E' for n in OWNER_BURDEN_ROWS]
    
    
    # Time periods to fetch: 2006-2010, 2016-2020, most recent
    acs_years = [
        (2010, 'acs5', 'acs_2006_2010'),
        (2020, 'acs5', 'acs_2016_2020'),
        (ACS5_LATEST_YEAR, 'acs5', 'acs_recent')  # latest release (shared/utils/acs_vintage.py), then one earlier
    ]
    
    # Process each state
    for state_fips, counties in counties_by_state.items():
        for county_info in counties:
            geoid5 = county_info['geoid5']
            county_fips = county_info['county_fips']
            
            county_data = {
                'geoid5': geoid5,
                'time_periods': {}
            }
            
            # Fetch data for each time period
            for year, acs_type, period_key in acs_years:
                if period_key == 'acs_recent':
                    # Try most recent years first. A year that answered in the last 7 days
                    # is where the walk starts, so a release the API does not serve yet is
                    # not probed again on every report (cache_utils.load_newest_acs_year).
                    attempts = [(y, 'acs5') for y in acs5_attempt_years(2)]
                    try:
                        remembered = _newest_acs_year('acs5')
                    except Exception:
                        remembered = None
                    if remembered in [y for y, _ in attempts]:
                        attempts = attempts[[y for y, _ in attempts].index(remembered):]
                else:
                    attempts = [(year, acs_type)]
                
                data_fetched = False
                for attempt_year, attempt_type in attempts:
                    if _region_period_not_placeable(geoid5, attempt_year):
                        logger.info(f"ACS {attempt_year} housing data left empty for {geoid5}: "
                                    "2000 census tracts cannot be placed in a planning region")
                        continue
                    try:
                        url = f"https://api.census.gov/data/{attempt_year}/acs/{attempt_type}"
                        params = {
                            'get': ','.join(housing_vars),
                            'for': f'county:{county_fips}',
                            'in': f'state:{state_fips}',
                            'key': api_key
                        }

                        logger.info(f"[DEBUG] Fetching ACS {attempt_year} housing data for {geoid5} (state={state_fips}, county={county_fips})")

                        # Use retry helper for robust API calls
                        data = _census_api_request_with_retry(
                            url=url,
                            params=params,
                            max_retries=3,
                            base_delay=1.0,
                            timeout=15,
                            description=f"ACS {attempt_year} housing for {geoid5}"
                        )

                        # Add delay between requests to avoid rate limiting
                        time.sleep(_CENSUS_API_DELAY)

                        if data and len(data) > 1:
                            headers = data[0]
                            row = data[1]
                            record = dict(zip(headers, row))
                            
                            # Extract values
                            def safe_int(v):
                                try:
                                    return int(float(v)) if v and v != 'null' else 0
                                except (ValueError, TypeError):
                                    return 0
                            
                            def safe_float(v):
                                try:
                                    return float(v) if v and v != 'null' else 0.0
                                except (ValueError, TypeError):
                                    return 0.0
                            
                            def opt_int(key):
                                # A figure the tract sums cannot give (a median) arrives as None.
                                # Keep it empty instead of turning it into 0.
                                v = record.get(key, 0)
                                return None if v is None else safe_int(v)

                            period_data = {
                                'year': f"{attempt_year} ACS",
                                'median_home_value': opt_int('B25077_001E'),
                                'median_owner_costs': opt_int('B25088_001E'),
                                'median_rent': opt_int('B25064_001E'),
                                # Burden percentages will be calculated from burden category variables
                                'owner_cost_burden_pct': 0.0,  # Will be calculated from B25091 categories
                                'rental_burden_pct': 0.0,  # Will be calculated from B25070 categories
                                'median_household_income': opt_int('B19013_001E'),
                                'total_occupied_units': safe_int(record.get('B25003_001E', 0)),
                                'owner_occupied_units': safe_int(record.get('B25003_002E', 0)),
                                'total_housing_units': safe_int(record.get('B25001_001E', 0)),
                                'units_1_detached': safe_int(record.get('B25024_002E', 0)),
                                'units_1_attached': safe_int(record.get('B25024_003E', 0)),
                                'units_2': safe_int(record.get('B25024_004E', 0)),
                                'units_3_4': safe_int(record.get('B25024_005E', 0)),
                                'units_5_9': safe_int(record.get('B25024_006E', 0)),
                                'units_10_19': safe_int(record.get('B25024_007E', 0)),
                                'units_20_49': safe_int(record.get('B25024_008E', 0)),
                                'units_50_plus': safe_int(record.get('B25024_009E', 0)),
                                'units_mobile': safe_int(record.get('B25024_010E', 0)),
                                # Owner-occupied by structure type (from B25032). None means the B25032
                                # request failed or returned nothing: missing, not zero.
                                'owner_occupied_1_detached': None,
                                'owner_occupied_1_attached': None,
                                'owner_occupied_2': None,
                                'owner_occupied_3_4': None,
                                # Total occupied by structure type (for denominator), None if not fetched
                                'occupied_1_detached': None,
                                'occupied_1_attached': None,
                                'occupied_2': None,
                                'occupied_3_4': None,
                                # Owner occupied by race
                                'owner_occupied_black': safe_int(record.get('B25003B_002E', 0)),
                                'owner_occupied_native': safe_int(record.get('B25003C_002E', 0)),
                                'owner_occupied_asian': safe_int(record.get('B25003D_002E', 0)),
                                'owner_occupied_pacific': safe_int(record.get('B25003E_002E', 0)),
                                'owner_occupied_other': safe_int(record.get('B25003F_002E', 0)),
                                'owner_occupied_multi': safe_int(record.get('B25003G_002E', 0)),
                                'owner_occupied_white': safe_int(record.get('B25003H_002E', 0)),
                                'owner_occupied_hispanic': safe_int(record.get('B25003I_002E', 0)),
                                # Total occupied by race (for percentages)
                                'total_occupied_black': safe_int(record.get('B25003B_001E', 0)),
                                'total_occupied_native': safe_int(record.get('B25003C_001E', 0)),
                                'total_occupied_asian': safe_int(record.get('B25003D_001E', 0)),
                                'total_occupied_pacific': safe_int(record.get('B25003E_001E', 0)),
                                'total_occupied_other': safe_int(record.get('B25003F_001E', 0)),
                                'total_occupied_multi': safe_int(record.get('B25003G_001E', 0)),
                                'total_occupied_white': safe_int(record.get('B25003H_001E', 0)),
                                'total_occupied_hispanic': safe_int(record.get('B25003I_001E', 0)),
                            }
                            
                            # Fetch B25032 variables separately (occupied units by structure type)
                            # These are needed for calculating % of 1-4 units that are owner-occupied
                            # B25032 rows: _003.._006 owner 1 detached, 1 attached, 2, 3-4;
                            # _014.._017 renter in the same order. Occupied = owner + renter.
                            b25032_vars = [
                                'B25032_003E', 'B25032_004E', 'B25032_005E', 'B25032_006E',
                                'B25032_014E', 'B25032_015E', 'B25032_016E', 'B25032_017E',
                            ]

                            try:
                                b25032_url = f"https://api.census.gov/data/{attempt_year}/acs/{attempt_type}"
                                b25032_params = {
                                    'get': ','.join(b25032_vars),
                                    'for': f'county:{county_fips}',
                                    'in': f'state:{state_fips}',
                                    'key': api_key
                                }

                                # Use retry helper for B25032 data
                                b25032_data = _census_api_request_with_retry(
                                    url=b25032_url,
                                    params=b25032_params,
                                    max_retries=2,
                                    base_delay=0.5,
                                    timeout=15,
                                    description=f"B25032 for {geoid5} ({attempt_year})"
                                )
                                time.sleep(_CENSUS_API_DELAY)

                                if b25032_data and len(b25032_data) > 1:
                                    b25032_headers = b25032_data[0]
                                    b25032_row = b25032_data[1]
                                    b25032_record = dict(zip(b25032_headers, b25032_row))

                                    def _b(code):
                                        return safe_int(b25032_record.get(code, 0))

                                    period_data.update({
                                        'owner_occupied_1_detached': _b('B25032_003E'),
                                        'owner_occupied_1_attached': _b('B25032_004E'),
                                        'owner_occupied_2': _b('B25032_005E'),
                                        'owner_occupied_3_4': _b('B25032_006E'),
                                        'occupied_1_detached': _b('B25032_003E') + _b('B25032_014E'),
                                        'occupied_1_attached': _b('B25032_004E') + _b('B25032_015E'),
                                        'occupied_2': _b('B25032_005E') + _b('B25032_016E'),
                                        'occupied_3_4': _b('B25032_006E') + _b('B25032_017E'),
                                    })
                                    logger.info(f"Successfully fetched B25032 data for {geoid5} ({attempt_year})")
                            except Exception as e:
                                logger.warning(f"Could not fetch B25032 data for {geoid5} ({attempt_year}): {e}")
                            
                            # Fetch rent burden categories (B25070) to calculate % of renters who are burdened
                            try:
                                rent_burden_url = f"https://api.census.gov/data/{attempt_year}/acs/{attempt_type}"
                                rent_burden_params = {
                                    'get': ','.join(rent_burden_vars),
                                    'for': f'county:{county_fips}',
                                    'in': f'state:{state_fips}',
                                    'key': api_key
                                }

                                # Use retry helper for rent burden data
                                rent_burden_data = _census_api_request_with_retry(
                                    url=rent_burden_url,
                                    params=rent_burden_params,
                                    max_retries=2,
                                    base_delay=0.5,
                                    timeout=15,
                                    description=f"B25070 rent burden for {geoid5} ({attempt_year})"
                                )
                                time.sleep(_CENSUS_API_DELAY)

                                if rent_burden_data and len(rent_burden_data) > 1:
                                    rent_burden_headers = rent_burden_data[0]
                                    rent_burden_row = rent_burden_data[1]
                                    rent_burden_record = dict(zip(rent_burden_headers, rent_burden_row))

                                    total_renters = safe_int(rent_burden_record.get('B25070_001E', 0))
                                    burdened_renters = (
                                        safe_int(rent_burden_record.get('B25070_007E', 0)) +  # 30.0-34.9%
                                        safe_int(rent_burden_record.get('B25070_008E', 0)) +  # 35.0-39.9%
                                        safe_int(rent_burden_record.get('B25070_009E', 0)) +  # 40.0-49.9%
                                        safe_int(rent_burden_record.get('B25070_010E', 0))    # 50.0%+
                                    )

                                    # Keep the counts so several counties can be pooled (sum, then divide).
                                    period_data['renter_burdened_households'] = burdened_renters
                                    period_data['renter_burden_base'] = total_renters
                                    if total_renters > 0:
                                        period_data['rental_burden_pct'] = (burdened_renters / total_renters) * 100
                                    logger.info(f"Calculated rental burden for {geoid5} ({attempt_year}): {period_data['rental_burden_pct']:.1f}%")
                            except Exception as e:
                                logger.warning(f"Could not fetch B25070 rent burden data for {geoid5} ({attempt_year}): {e}")
                            
                            # Fetch owner cost burden categories (B25091) to calculate % of owners who are burdened
                            try:
                                owner_burden_url = f"https://api.census.gov/data/{attempt_year}/acs/{attempt_type}"
                                owner_burden_params = {
                                    'get': ','.join(owner_burden_vars),
                                    'for': f'county:{county_fips}',
                                    'in': f'state:{state_fips}',
                                    'key': api_key
                                }

                                # Use retry helper for owner burden data
                                owner_burden_data = _census_api_request_with_retry(
                                    url=owner_burden_url,
                                    params=owner_burden_params,
                                    max_retries=2,
                                    base_delay=0.5,
                                    timeout=15,
                                    description=f"B25091 owner burden for {geoid5} ({attempt_year})"
                                )
                                time.sleep(_CENSUS_API_DELAY)

                                if owner_burden_data and len(owner_burden_data) > 1:
                                    owner_burden_headers = owner_burden_data[0]
                                    owner_burden_row = owner_burden_data[1]
                                    owner_burden_record = dict(zip(owner_burden_headers, owner_burden_row))

                                    total_owners = safe_int(owner_burden_record.get('B25091_001E', 0))
                                    burdened_owners = sum(
                                        safe_int(owner_burden_record.get(f'B25091_{n:03d}E', 0))
                                        for n in OWNER_BURDEN_ROWS)  # 30% or more, with and without a mortgage

                                    period_data['owner_burdened_households'] = burdened_owners
                                    period_data['owner_burden_base'] = total_owners
                                    if total_owners > 0:
                                        period_data['owner_cost_burden_pct'] = (burdened_owners / total_owners) * 100
                                    logger.info(f"Calculated owner cost burden for {geoid5} ({attempt_year}): {period_data['owner_cost_burden_pct']:.1f}%")
                            except Exception as e:
                                logger.warning(f"Could not fetch B25091 owner burden data for {geoid5} ({attempt_year}): {e}")
                            
                            # Bracket counts for the four medians are added afterwards, in
                            # batches, and only when several counties are selected (see
                            # _add_median_brackets). One county uses its published medians.
                            period_data['median_brackets'] = {}
                            period_data['bracket_year'] = int(attempt_year)

                            county_data['time_periods'][period_key] = period_data
                            data_fetched = True
                            if period_key == 'acs_recent':
                                try:
                                    _remember_acs_year(attempt_type, attempt_year)
                                except Exception:
                                    pass
                            logger.info(f"Successfully fetched ACS {attempt_year} housing data for {geoid5}")
                            break
                            
                    except Exception as e:
                        logger.warning(f"Failed to fetch ACS {attempt_year} housing data for {geoid5}: {e}")
                        continue
                
                if not data_fetched and period_key != 'acs_recent':
                    logger.warning(f"Could not fetch {period_key} housing data for {geoid5}")
            
            if county_data['time_periods']:
                result[geoid5] = county_data

    # Bracket counts only feed the pooled medians of a multi-county area.
    if len({g for g in geoids if len(g) == 5}) > 1:
        _add_median_brackets(result, api_key)

    return result


def add_median_brackets_for_counties(result: Dict[str, Dict[str, Any]], geoids: List[str],
                                     api_key: Optional[str] = None) -> None:
    """The bracket pass for a result built one county at a time (housing_fetch.py).

    Same rule as fetch_acs_housing_data: only an area of several counties needs it."""
    if len({g for g in geoids if len(g) == 5}) <= 1 or not result:
        return
    api_key = _resolve_census_api_key(api_key)
    if api_key:
        _add_median_brackets(result, api_key)
