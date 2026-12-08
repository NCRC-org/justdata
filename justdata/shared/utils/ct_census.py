"""Census API figures for a Connecticut old county or planning region that the
Census Bureau does not publish for that vintage.

The Census API has old counties (09001-09015) through the 2021 ACS and in the
2010 and 2020 censuses, and planning regions (09110-09190) from the 2022 ACS.
Asked for the other one, it answers 204 No Content. census_get then pulls the
same variables for every Connecticut tract and adds up the tracts that lie in
the selected geography (ct_geography.tract_geographies). Every 2020 tract lies
in exactly one old county and one region, so the sums are exact for counts.

Medians, margins of error and other figures that cannot be added are returned
empty. If a tract with people cannot be placed (a 2010 tract that spans two
planning regions), the request answers 204 rather than undercount.

Every other request goes straight to requests.get.
"""

import logging
import re
from typing import List, Optional

import requests

from justdata.shared.utils import ct_geography

logger = logging.getLogger(__name__)

# Census tables whose estimates are medians, means or ratios: not additive.
NON_ADDITIVE_TABLES = (
    'B01002', 'B19013', 'B19113', 'B19301', 'B19202', 'B25064', 'B25077',
    'B25058', 'B25071', 'B25088', 'B25097', 'B25105', 'B25018', 'B25035',
    'B25039', 'B25092', 'B25119', 'B07011', 'B08303', 'B20002', 'B20017',
)
_YEAR = re.compile(r'/data/(\d{4})/')


class _Response:
    """The parts of requests.Response the census helpers use."""

    def __init__(self, status_code: int, rows: Optional[List[list]] = None):
        self.status_code = status_code
        self._rows = rows
        self.text = '' if rows is None else repr(rows)
        self.ok = status_code < 400

    def json(self):
        if self._rows is None:
            raise ValueError('No content')
        return self._rows

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f'{self.status_code} from Census API')


def _target(params) -> Optional[str]:
    """The Connecticut geoid5 a county-level request asks for, else None."""
    if not isinstance(params, dict):
        return None
    geo_for = str(params.get('for', ''))
    geo_in = str(params.get('in', ''))
    if not geo_for.startswith('county:') or geo_in != f'state:{ct_geography.CT_STATE_FIPS}':
        return None
    geoid5 = ct_geography.CT_STATE_FIPS + geo_for.split(':', 1)[1].zfill(3)
    return geoid5 if ct_geography.geo_type(geoid5) else None


def _empty(response) -> bool:
    if response.status_code == 204:
        return True
    if response.status_code != 200:
        return False
    try:
        return len(response.json()) < 2
    except ValueError:
        return True


def is_additive(variable: str) -> bool:
    v = variable.upper()
    if v in ('NAME', 'GEO_ID', 'STATE', 'COUNTY', 'TRACT'):
        return False
    if v.endswith('M') or v.endswith('EA') or v.endswith('MA'):
        return False  # margins of error and annotations
    return not v.startswith(NON_ADDITIVE_TABLES)


def _uses_2010_tracts(url: str) -> bool:
    """ACS through 2019 and the 2010 census use 2010 tracts."""
    m = _YEAR.search(url)
    return bool(m) and int(m.group(1)) <= 2019


def place_tract(tract11: str, tracts_2010: bool):
    """(old county, region) for a tract, reading the 2010 lookup first for
    2010-tract vintages (a 2010 code can repeat a 2020 code)."""
    if tracts_2010:
        _, t2010 = ct_geography._tracts()
        prefix = tract11[:5]
        if tract11 in t2010 or prefix in ct_geography.CT_OLD_COUNTIES:
            county = prefix if prefix in ct_geography.CT_OLD_COUNTIES else None
            return county, t2010.get(tract11)
    return ct_geography.tract_geographies(tract11)


def aggregate_tract_rows(rows: List[list], geoid5: str, tracts_2010: bool) -> Optional[List[list]]:
    """Add up tract rows ([header, *rows] from a tract:* request) for one
    Connecticut geography. Returns [header, row] shaped like the county
    answer, or None if a populated tract cannot be placed."""
    header, body = rows[0], rows[1:]
    idx = {h: i for i, h in enumerate(header)}
    variables = [h for h in header if h not in ('state', 'county', 'tract')]
    want = ct_geography.geo_type(geoid5)
    totals = {v: 0 for v in variables if is_additive(v)}
    matched = 0
    for r in body:
        tract11 = f"{r[idx['state']]}{r[idx['county']]}{r[idx['tract']]}"
        county, region = place_tract(tract11, tracts_2010)
        home = county if want == ct_geography.OLD_COUNTY else region
        values = {v: _num(r[idx[v]]) for v in totals}
        if home is None:
            if any(values.values()):
                logger.warning('Connecticut tract %s cannot be placed; no aggregate for %s', tract11, geoid5)
                return None
            continue
        if home != geoid5:
            continue
        matched += 1
        for v, x in values.items():
            totals[v] += x
    if not matched:
        return None
    out = []
    for h in header:
        if h == 'state':
            out.append(geoid5[:2])
        elif h == 'county':
            out.append(geoid5[2:])
        elif h == 'tract':
            continue
        elif h.upper() == 'NAME':
            out.append(ct_geography.county_state(geoid5))
        elif h in totals:
            out.append(str(totals[h]))
        else:
            out.append(None)
    return [[h for h in header if h != 'tract'], out]


def _num(value) -> int:
    try:
        x = int(float(value))
    except (TypeError, ValueError):
        return 0
    return x if x > 0 else 0  # Census uses large negatives for "not available"


def census_get(url: str, params=None, timeout: float = 30, **kwargs):
    """requests.get for the Census API, with the Connecticut fallback above."""
    response = requests.get(url, params=params, timeout=timeout, **kwargs)
    geoid5 = _target(params)
    if geoid5 is None or not _empty(response):
        return response
    tract_params = dict(params)
    tract_params['for'] = 'tract:*'
    try:
        tract_response = requests.get(url, params=tract_params, timeout=max(timeout, 30), **kwargs)
        if tract_response.status_code != 200:
            return response
        rows = aggregate_tract_rows(tract_response.json(), geoid5, _uses_2010_tracts(url))
    except (requests.RequestException, ValueError, KeyError) as e:
        logger.warning('Connecticut tract fallback failed for %s: %s', geoid5, type(e).__name__)
        return response
    if rows is None:
        return _Response(204)
    logger.info('Census %s for %s built from tracts', url, geoid5)
    return _Response(200, rows)


def census_lib_get(api_key: str, dataset: str, fields: List[str], geo: dict, year: int) -> List[dict]:
    """Stand-in for the census package's c.<dataset>.get(fields, geo, year=)
    (list of dicts), through census_get. dataset is the API path after the
    year, e.g. 'acs/acs5'."""
    params = dict(geo)
    params['get'] = ','.join(fields)
    if api_key:
        params['key'] = api_key
    response = census_get(f'https://api.census.gov/data/{int(year)}/{dataset}', params=params, timeout=30)
    if response.status_code != 200:
        if response.status_code >= 400:
            response.raise_for_status()
        return []
    rows = response.json()
    if not rows or len(rows) < 2:
        return []
    return [dict(zip(rows[0], r)) for r in rows[1:]]
