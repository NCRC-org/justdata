"""Read-only lookups for the DataExplorer report panel (report_panel.html).

lender_markets: where a lender made loans in the latest HMDA year, by metro,
ranked by loan count, so the "One metro" list shows the lender's own metros
first. lender_market_counties: every county in one metro (or one state's
non-metro counties) with the lender's loans in each.

Counts are all originations (action taken 1) in LATEST_HMDA_YEAR with no other
filters. 2025 is clear of the 2018-2023 Connecticut duplication in de_hmda.
Non-metro counties (CBSA 99999) are grouped by state under the code
'99999-<state FIPS>', the same convention as the Lender Report.
"""
from justdata.shared.utils.geo_data import place_label
import re
from typing import Any, Dict, List, Optional

from justdata.apps.dataexplorer.config import PROJECT_ID

LEI_RE = re.compile(r'^[A-Z0-9]{20}$')
MARKET_RE = re.compile(r'^(\d{5}|99999-\d{2})$')

# One scan of de_hmda per lender and year: loans by county. The table is not
# partitioned or clustered (about 33 GB), so the result is cached in memory and
# both lookups below reuse it. The crosswalk queries are small.
COUNTY_LOANS_SQL = """
SELECT geoid5, COUNT(*) AS loans
FROM `{project}.shared.de_hmda`
WHERE lei = @lei AND activity_year = @year AND action_taken = '1'
  AND loan_purpose IN ('1', '31', '32', '2', '4')  -- loan purpose 5 (not applicable) is never counted
GROUP BY geoid5
"""

COUNTY_MARKETS_SQL = """
SELECT geoid5,
  IF(ANY_VALUE(cbsa_code) = '99999' OR ANY_VALUE(cbsa_code) IS NULL,
     CONCAT('99999-', COALESCE(ANY_VALUE(state_code), SUBSTR(geoid5, 1, 2))), ANY_VALUE(cbsa_code)) AS code,
  IF(ANY_VALUE(cbsa_code) = '99999' OR ANY_VALUE(cbsa_code) IS NULL,
     CONCAT(COALESCE(ANY_VALUE(state), 'Unknown state'), ' non-metro'), ANY_VALUE(cbsa)) AS name
FROM `{project}.shared.cbsa_to_county`
WHERE geoid5 IN UNNEST(@geoids)
GROUP BY geoid5
"""

# Connecticut: HMDA 2024 onward uses the planning regions (09110 to 09190), so the
# legacy county codes 09001 to 09015 are left out, as get_counties_for_metro does.
MARKET_COUNTIES_SQL = """
SELECT geoid5 AS geoid, CONCAT(ANY_VALUE(county), ', ', ANY_VALUE(state)) AS name
FROM `{project}.shared.cbsa_to_county`
WHERE ((@code NOT LIKE '99999-%' AND cbsa_code = @code)
    OR (@code LIKE '99999-%' AND cbsa_code = '99999' AND state_code = SUBSTR(@code, 7)))
  AND NOT (geoid5 BETWEEN '09001' AND '09015')
GROUP BY geoid5
"""

_CACHE_SECONDS = 6 * 3600
_CACHE_MAX = 256
_county_cache: Dict[Any, Any] = {}


def _county_loans(client, lei: str, year: int) -> Dict[str, int]:
    """{geoid5: loans} for one lender and year, cached for six hours."""
    import time
    from google.cloud import bigquery
    key = (lei, year)
    hit = _county_cache.get(key)
    if hit and time.time() - hit[0] < _CACHE_SECONDS:
        return hit[1]
    rows = _run(client, COUNTY_LOANS_SQL.format(project=PROJECT_ID), [
        bigquery.ScalarQueryParameter('lei', 'STRING', lei),
        bigquery.ScalarQueryParameter('year', 'INT64', year),
    ])
    counts = {str(r['geoid5']): int(r.get('loans') or 0) for r in rows if r.get('geoid5')}
    if len(_county_cache) >= _CACHE_MAX:
        _county_cache.pop(next(iter(_county_cache)))
    _county_cache[key] = (time.time(), counts)
    return counts


def _latest_year() -> int:
    from justdata.shared.core.hmda_years import LATEST_HMDA_YEAR
    return LATEST_HMDA_YEAR


def _client(client=None):
    if client is not None:
        return client
    from justdata.shared.utils.bigquery_client import get_bigquery_client
    return get_bigquery_client(PROJECT_ID, app_name='DATAEXPLORER')


def _run(client, sql: str, params: List[Any]) -> List[Dict[str, Any]]:
    from google.cloud import bigquery
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params))
    return [dict(r) for r in job.result(timeout=60)]


def lender_markets(lei: str, year: Optional[int] = None, client=None) -> Dict[str, Any]:
    """{'year', 'total_loans', 'markets': [{'code', 'name', 'loans', 'share_pct'}]} ranked by loans."""
    from google.cloud import bigquery
    if not LEI_RE.match(lei or ''):
        raise ValueError('A 20-character LEI is required')
    year = int(year or _latest_year())
    client = _client(client)
    counts = _county_loans(client, lei, year)
    total = sum(counts.values())
    by_market: Dict[str, Dict[str, Any]] = {}
    if counts:
        rows = _run(client, COUNTY_MARKETS_SQL.format(project=PROJECT_ID), [
            bigquery.ArrayQueryParameter('geoids', 'STRING', sorted(counts))])
        for r in rows:
            m = by_market.setdefault(r['code'], {'code': r['code'], 'name': place_label(r['name']), 'loans': 0})
            m['loans'] += counts.get(str(r['geoid5']), 0)
    markets = sorted(by_market.values(), key=lambda m: (-m['loans'], m['name'] or ''))
    for m in markets:
        m['share_pct'] = round(m['loans'] / total * 100, 1) if total else None
    return {'year': year, 'total_loans': total, 'markets': markets}


def lender_market_counties(lei: str, code: str, year: Optional[int] = None, client=None) -> Dict[str, Any]:
    """{'year', 'code', 'counties': [{'geoid', 'name', 'loans'}]}: every county in the market."""
    from google.cloud import bigquery
    if not LEI_RE.match(lei or ''):
        raise ValueError('A 20-character LEI is required')
    if not MARKET_RE.match(code or ''):
        raise ValueError('A 5-digit metro code is required')
    year = int(year or _latest_year())
    client = _client(client)
    counts = _county_loans(client, lei, year)
    rows = _run(client, MARKET_COUNTIES_SQL.format(project=PROJECT_ID), [
        bigquery.ScalarQueryParameter('code', 'STRING', code)])
    counties = [{'geoid': r['geoid'], 'name': place_label(r['name']), 'loans': counts.get(str(r['geoid']), 0)} for r in rows]
    counties.sort(key=lambda c: (-c['loans'], c['name'] or ''))
    return {'year': year, 'code': code, 'counties': counties}


# Type and RSSD come from lenders18 by LEI, not from the browser.
LENDER_TYPE_SQL = """
SELECT ANY_VALUE(type_name) AS type_name, ANY_VALUE(respondent_rssd) AS rssd
FROM `{project}.lendsight.lenders18`
WHERE lei = @lei
"""


def lender_branch_option(lei: str, client=None) -> Dict[str, Any]:
    """Whether the 'branches' geography can be used for this lender, with a plain reason if not.
    {'available', 'kind', 'reason', 'source'}"""
    from google.cloud import bigquery
    from justdata.apps.dataexplorer.lender_analysis import ncua_branches
    if not LEI_RE.match(lei or ''):
        raise ValueError('A 20-character LEI is required')
    client = _client(client)
    rows = _run(client, LENDER_TYPE_SQL.format(project=PROJECT_ID), [
        bigquery.ScalarQueryParameter('lei', 'STRING', lei)])
    row = rows[0] if rows else {}
    return ncua_branches.branch_option(client, row.get('type_name'), row.get('rssd'))
