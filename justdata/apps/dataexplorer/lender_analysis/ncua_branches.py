"""Branch geography for the Lender Report's "metros with more than 1% of the lender's
branches" option, for credit unions, plus the check that says whether the option can
be used for a given lender.

Banks use FDIC Summary of Deposits (branchsight.sod) by RSSD, in core.py. Credit
unions use NCUA offices in lenderprofile.cu_branches_geo. Mortgage companies do not
report branch offices, so the option is not available for them.

Credit union rule: the credit union is found in lenderprofile.cu_financials by RSSD.
Its US offices with a county in the LATEST cycle only (the single newest cycle_date
in cu_branches_geo, never hard-coded and never mixed with earlier years) are counted
per metro through shared.cbsa_to_county, with the same market key as the bank path.
A metro qualifies when it holds more than 1% of the credit union's offices. The
report then covers every county in the qualifying metros.

All queries use query parameters.
"""
import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from justdata.apps.dataexplorer.config import PROJECT_ID

logger = logging.getLogger(__name__)

KIND_BANK = 'bank'
KIND_CREDIT_UNION = 'credit_union'
KIND_MORTGAGE = 'mortgage'

# The three plain reasons the panel and the server give when the option cannot be used.
REASON_MORTGAGE = "Mortgage companies don't report branch offices, so this option isn't available."
REASON_CREDIT_UNION = 'No NCUA branch record was found for this lender.'
REASON_BANK = 'No FDIC branch record was found for this lender.'

SHARE_THRESHOLD = 0.01  # a metro qualifies above 1% of the lender's offices

LATEST_CYCLE_SQL = """
SELECT MAX(cycle_date) AS cycle_date
FROM `{project}.lenderprofile.cu_branches_geo`
"""

CU_BY_RSSD_SQL = """
SELECT cu_number, ANY_VALUE(cu_name) AS cu_name
FROM `{project}.lenderprofile.cu_financials`
WHERE rssd = @rssd
GROUP BY cu_number
ORDER BY MAX(cycle_date) DESC
LIMIT 1
"""

# US offices that have a county, one cycle, grouped by county.
CU_OFFICES_SQL = """
SELECT county_fips, COUNT(*) AS offices
FROM `{project}.lenderprofile.cu_branches_geo`
WHERE cu_number = @cu_number
  AND cycle_date = @cycle_date
  AND country = 'United States'
  AND county_fips IS NOT NULL
GROUP BY county_fips
"""

# County to market, with the same key the bank path uses (non-metro counties by state).
CROSSWALK_SQL = """
SELECT CAST(geoid5 AS STRING) AS geoid5, {market} AS code
FROM `{project}.shared.cbsa_to_county`
WHERE CAST(geoid5 AS STRING) IN UNNEST(@geoids)
  AND cbsa_code IS NOT NULL
"""

MARKET_COUNTIES_SQL = """
SELECT DISTINCT CAST(geoid5 AS STRING) AS geoid5
FROM `{project}.shared.cbsa_to_county`
WHERE {market} IN UNNEST(@codes)
  AND geoid5 IS NOT NULL
"""

# Latest SOD year, and how many branches the bank has in it (RSSD is stored as text).
SOD_BRANCHES_SQL = """
WITH y AS (SELECT MAX(CAST(year AS STRING)) AS year FROM `{project}.branchsight.sod`)
SELECT y.year AS year, COUNT(s.rssd) AS branches
FROM y
LEFT JOIN `{project}.branchsight.sod` s
  ON CAST(s.year AS STRING) = y.year AND s.rssd IN UNNEST(@rssds)
GROUP BY y.year
"""


def lender_kind(type_name: Optional[str]) -> str:
    """'credit_union', 'mortgage' or 'bank' from the HMDA lender type (lenders18.type_name).
    An unknown type is treated as a bank, which is what the report did before."""
    s = str(type_name or '').lower()
    if 'credit union' in s:
        return KIND_CREDIT_UNION
    if 'mortgage' in s:
        return KIND_MORTGAGE
    return KIND_BANK


def rssd_int(rssd) -> Optional[int]:
    try:
        n = int(str(rssd).strip())
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def rssd_text_variants(rssd) -> List[str]:
    """RSSD as the SOD table may store it: unpadded, 10-digit padded and as given."""
    raw = str(rssd).strip()
    out = []
    n = rssd_int(raw)
    for v in ((str(n), str(n).zfill(10)) if n else ()) + (raw,):
        if v and v not in out:
            out.append(v)
    return out


def format_date(d) -> str:
    """'June 30, 2026' from a date, datetime or ISO string."""
    if isinstance(d, str):
        d = datetime.strptime(d[:10], '%Y-%m-%d')
    months = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
              'September', 'October', 'November', 'December']
    return f'{months[d.month - 1]} {d.day}, {d.year}'


def bank_source_text(year) -> str:
    return f'FDIC Summary of Deposits, as of June 30, {year}'


def credit_union_source_text(cycle_date) -> str:
    return f'NCUA call report branch data, as of {format_date(cycle_date)}'


def _run(client, sql: str, params: List[Any]) -> List[Dict[str, Any]]:
    from google.cloud import bigquery
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params))
    return [dict(r) for r in job.result(timeout=60)]


def _scalar(name, typ, value):
    from google.cloud import bigquery
    return bigquery.ScalarQueryParameter(name, typ, value)


def _array(name, typ, values):
    from google.cloud import bigquery
    return bigquery.ArrayQueryParameter(name, typ, values)


def latest_cycle(client) -> Optional[date]:
    """The newest cycle_date in cu_branches_geo (one date for the whole table)."""
    rows = _run(client, LATEST_CYCLE_SQL.format(project=PROJECT_ID), [])
    d = rows[0].get('cycle_date') if rows else None
    if isinstance(d, str):
        d = datetime.strptime(d[:10], '%Y-%m-%d').date()
    return d


def find_credit_union(client, rssd) -> Optional[Dict[str, Any]]:
    """{'cu_number', 'cu_name'} for the credit union with this RSSD in cu_financials, or None."""
    n = rssd_int(rssd)
    if not n:
        return None
    rows = _run(client, CU_BY_RSSD_SQL.format(project=PROJECT_ID), [_scalar('rssd', 'INT64', n)])
    if not rows or rows[0].get('cu_number') is None:
        return None
    return {'cu_number': int(rows[0]['cu_number']), 'cu_name': rows[0].get('cu_name')}


def latest_offices(client, cu_number: int) -> Dict[str, Any]:
    """{'cycle_date', 'total_offices', 'by_county': {county_fips: offices}} for the latest cycle only."""
    cycle = latest_cycle(client)
    if cycle is None:
        return {'cycle_date': None, 'total_offices': 0, 'by_county': {}}
    rows = _run(client, CU_OFFICES_SQL.format(project=PROJECT_ID), [
        _scalar('cu_number', 'INT64', int(cu_number)), _scalar('cycle_date', 'DATE', cycle)])
    by_county = {str(r['county_fips']): int(r['offices']) for r in rows if r.get('county_fips')}
    return {'cycle_date': cycle, 'total_offices': sum(by_county.values()), 'by_county': by_county}


def select_markets(offices_by_market: Dict[str, int], total_offices: int) -> List[str]:
    """Market codes holding more than 1% of the lender's offices (the bank path's rule)."""
    if not total_offices:
        return []
    return sorted(code for code, n in offices_by_market.items() if n / total_offices > SHARE_THRESHOLD)


def credit_union_branch_geography(client, rssd) -> Dict[str, Any]:
    """Counties for the branch option for a credit union.

    Returns {'available': False, 'reason': ...} when there is no NCUA match or no office,
    otherwise {'available': True, 'cu_number', 'cycle_date', 'total_offices',
    'offices_in_metros', 'cbsa_codes', 'county_geoids', 'source'}.
    """
    from .core import _market_key
    cu = find_credit_union(client, rssd)
    if not cu:
        return {'available': False, 'kind': KIND_CREDIT_UNION, 'reason': REASON_CREDIT_UNION}
    off = latest_offices(client, cu['cu_number'])
    if not off['total_offices']:
        return {'available': False, 'kind': KIND_CREDIT_UNION, 'reason': REASON_CREDIT_UNION}

    cross = _run(client, CROSSWALK_SQL.format(project=PROJECT_ID, market=_market_key(None)),
                 [_array('geoids', 'STRING', sorted(off['by_county']))])
    county_market = {str(r['geoid5']): r['code'] for r in cross if r.get('geoid5') and r.get('code')}
    by_market: Dict[str, int] = {}
    for county, n in off['by_county'].items():
        code = county_market.get(county)
        if code:
            by_market[code] = by_market.get(code, 0) + n
    codes = select_markets(by_market, off['total_offices'])

    counties: List[str] = []
    if codes:
        rows = _run(client, MARKET_COUNTIES_SQL.format(project=PROJECT_ID, market=_market_key(None)),
                    [_array('codes', 'STRING', codes)])
        counties = [str(r['geoid5']) for r in rows if r.get('geoid5')]
    return {
        'available': True, 'kind': KIND_CREDIT_UNION, 'cu_number': cu['cu_number'],
        'cycle_date': off['cycle_date'], 'total_offices': off['total_offices'],
        'offices_in_metros': {c: by_market[c] for c in codes},
        'cbsa_codes': codes, 'county_geoids': counties,
        'source': credit_union_source_text(off['cycle_date']),
    }


def branch_option(client, type_name: Optional[str], rssd) -> Dict[str, Any]:
    """Can the branch option be used for this lender?

    {'available': bool, 'kind': 'bank'|'credit_union'|'mortgage', 'reason': str or None,
     'source': description of the branch data when available}
    """
    kind = lender_kind(type_name)
    if kind == KIND_MORTGAGE:
        return {'available': False, 'kind': kind, 'reason': REASON_MORTGAGE, 'source': None}
    if not rssd_int(rssd):
        return {'available': False, 'kind': kind, 'source': None,
                'reason': REASON_CREDIT_UNION if kind == KIND_CREDIT_UNION else REASON_BANK}
    if kind == KIND_CREDIT_UNION:
        cu = find_credit_union(client, rssd)
        if cu:
            off = latest_offices(client, cu['cu_number'])
            if off['total_offices']:
                return {'available': True, 'kind': kind, 'reason': None,
                        'source': credit_union_source_text(off['cycle_date'])}
        return {'available': False, 'kind': kind, 'reason': REASON_CREDIT_UNION, 'source': None}
    rows = _run(client, SOD_BRANCHES_SQL.format(project=PROJECT_ID),
                [_array('rssds', 'STRING', rssd_text_variants(rssd))])
    row = rows[0] if rows else {}
    if int(row.get('branches') or 0) > 0:
        return {'available': True, 'kind': kind, 'reason': None, 'source': bank_source_text(row.get('year'))}
    return {'available': False, 'kind': kind, 'reason': REASON_BANK, 'source': None}
