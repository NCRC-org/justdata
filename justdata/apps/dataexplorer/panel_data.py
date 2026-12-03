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
import re
from typing import Any, Dict, List, Optional

from justdata.apps.dataexplorer.config import PROJECT_ID

LEI_RE = re.compile(r'^[A-Z0-9]{20}$')
MARKET_RE = re.compile(r'^(\d{5}|99999-\d{2})$')

LENDER_MARKETS_SQL = """
WITH xw AS (
  SELECT geoid5, ANY_VALUE(cbsa_code) AS cbsa_code, ANY_VALUE(cbsa) AS cbsa,
         ANY_VALUE(state) AS state, ANY_VALUE(state_code) AS state_code
  FROM `{project}.shared.cbsa_to_county`
  GROUP BY geoid5
)
SELECT
  IF(xw.cbsa_code = '99999' OR xw.cbsa_code IS NULL,
     CONCAT('99999-', COALESCE(xw.state_code, SUBSTR(h.geoid5, 1, 2))), xw.cbsa_code) AS code,
  IF(xw.cbsa_code = '99999' OR xw.cbsa_code IS NULL,
     CONCAT(COALESCE(xw.state, 'Unknown state'), ' non-metro'), xw.cbsa) AS name,
  COUNT(*) AS loans
FROM `{project}.shared.de_hmda` h
LEFT JOIN xw ON xw.geoid5 = h.geoid5
WHERE h.lei = @lei AND h.activity_year = @year AND h.action_taken = '1'
GROUP BY code, name
ORDER BY loans DESC, name
"""

# Connecticut: HMDA 2024 onward uses the planning regions (09110 to 09190), so the
# legacy county codes 09001 to 09015 are left out, as get_counties_for_metro does.
MARKET_COUNTIES_SQL = """
WITH area AS (
  SELECT geoid5, ANY_VALUE(county) AS county, ANY_VALUE(state) AS state
  FROM `{project}.shared.cbsa_to_county`
  WHERE (@code NOT LIKE '99999-%' AND cbsa_code = @code)
     OR (@code LIKE '99999-%' AND cbsa_code = '99999' AND state_code = SUBSTR(@code, 7))
  GROUP BY geoid5
),
lend AS (
  SELECT geoid5, COUNT(*) AS loans
  FROM `{project}.shared.de_hmda`
  WHERE lei = @lei AND activity_year = @year AND action_taken = '1'
  GROUP BY geoid5
)
SELECT area.geoid5 AS geoid, CONCAT(area.county, ', ', area.state) AS name,
       COALESCE(lend.loans, 0) AS loans
FROM area
LEFT JOIN lend USING (geoid5)
WHERE NOT (area.geoid5 BETWEEN '09001' AND '09015')
ORDER BY loans DESC, name
"""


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
    rows = _run(_client(client), LENDER_MARKETS_SQL.format(project=PROJECT_ID), [
        bigquery.ScalarQueryParameter('lei', 'STRING', lei),
        bigquery.ScalarQueryParameter('year', 'INT64', year),
    ])
    total = sum(int(r.get('loans') or 0) for r in rows)
    markets = [{
        'code': r['code'],
        'name': r['name'],
        'loans': int(r.get('loans') or 0),
        'share_pct': round(int(r.get('loans') or 0) / total * 100, 1) if total else None,
    } for r in rows]
    return {'year': year, 'total_loans': total, 'markets': markets}


def lender_market_counties(lei: str, code: str, year: Optional[int] = None, client=None) -> Dict[str, Any]:
    """{'year', 'code', 'counties': [{'geoid', 'name', 'loans'}]}: every county in the market."""
    from google.cloud import bigquery
    if not LEI_RE.match(lei or ''):
        raise ValueError('A 20-character LEI is required')
    if not MARKET_RE.match(code or ''):
        raise ValueError('A 5-digit metro code is required')
    year = int(year or _latest_year())
    rows = _run(_client(client), MARKET_COUNTIES_SQL.format(project=PROJECT_ID), [
        bigquery.ScalarQueryParameter('lei', 'STRING', lei),
        bigquery.ScalarQueryParameter('code', 'STRING', code),
        bigquery.ScalarQueryParameter('year', 'INT64', year),
    ])
    counties = [{'geoid': r['geoid'], 'name': r['name'], 'loans': int(r.get('loans') or 0)} for r in rows]
    return {'year': year, 'code': code, 'counties': counties}
