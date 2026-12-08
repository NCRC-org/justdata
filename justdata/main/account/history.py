"""Section 4, "Your reports": the user's own runs, by UID.

LendSight, BizSight, BranchSight and MergerMeter runs come from usage_log. Only
runs whose stored result still exists are listed (joined to analysis_results),
so every Open link opens a report. Runs that failed are left out.

DataExplorer reports come from the DataExplorer job store (Firestore), owner
equality only, filtered in Python: finished, stored, unexpired and on the current
report version. Everything is merged newest first and cut to LIMIT.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Dict, List
from urllib.parse import quote

from justdata.main.account.content import ap_date
from justdata.shared.utils.no_data import NO_DATA

logger = logging.getLogger(__name__)

LIMIT = 25
APP_NAMES = {"lendsight": "LendSight", "bizsight": "BizSight",
             "branchsight": "BranchSight", "mergermeter": "MergerMeter"}

QUERY = """
SELECT u.job_id, u.app_name, ANY_VALUE(u.parameters_json) AS parameters_json,
       MAX(u.timestamp) AS ran_at
FROM `{usage}` u
JOIN (SELECT DISTINCT job_id FROM `{results}`) r ON r.job_id = u.job_id
WHERE u.user_id = @uid AND u.error_message IS NULL AND u.job_id IS NOT NULL
GROUP BY u.job_id, u.app_name
ORDER BY ran_at DESC
LIMIT {limit}
"""


def geography(app: str, params: Dict) -> str:
    """The place a run covered, from its logged parameters."""
    if not isinstance(params, dict):
        return NO_DATA
    if app == "bizsight":
        county = params.get("county_data")
        if isinstance(county, dict):
            return county.get("county_name") or county.get("name") or NO_DATA
        return NO_DATA
    counties = params.get("counties")
    if isinstance(counties, str) and counties.strip():
        return "; ".join(c.strip() for c in counties.split(";") if c.strip())
    if isinstance(counties, list) and counties:
        return "; ".join(str(c) for c in counties)
    return NO_DATA


def fetch_rows(uid: str) -> List[Dict]:
    """Raw rows from BigQuery. Separate so tests can replace it."""
    from google.cloud import bigquery
    from justdata.shared.utils import analysis_cache
    from justdata.shared.utils.bigquery_client import get_bigquery_client

    client = get_bigquery_client(analysis_cache.PROJECT_ID, app_name="cache")
    sql = QUERY.format(usage=analysis_cache.USAGE_TABLE, results=analysis_cache.RESULTS_TABLE, limit=LIMIT)
    job = client.query(sql, job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("uid", "STRING", uid)]))
    return [dict(row) for row in job.result()]


DATAEXPLORER = "dataexplorer"
DE_READ_CAP = 200   # most records read from the job store for one person


def _aware(value):
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _counties(n: int) -> str:
    return "1 county" if n == 1 else f"{n} counties"


def dataexplorer_geography(report_type: str, request) -> str:
    """What a stored DataExplorer report covers, from its saved request."""
    req = request if isinstance(request, dict) else {}
    if report_type == "lender":
        lender = req.get("lender") if isinstance(req.get("lender"), dict) else {}
        name = str(lender.get("name") or "").strip() or "Lender Report"
        scope = req.get("geography_scope")
        if scope == "custom":
            place = str(req.get("custom_cbsa_name") or "").strip() or "one metro"
        else:
            place = {"loan_cbsas": "metros with at least 1% of its loans",
                     "branch_cbsas": "metros with more than 1% of its branches",
                     "all_cbsas": "nationwide"}.get(scope, "")
        return f"{name}, {place}" if place else name
    geo = req.get("geography") if isinstance(req.get("geography"), dict) else {}
    metro = str(geo.get("cbsa_name") or "").strip()
    counties = geo.get("counties") if isinstance(geo.get("counties"), list) else []
    if metro and counties:
        return f"{metro}, {_counties(len(counties))}"
    if metro:
        return metro
    if counties:
        return _counties(len(counties))
    return NO_DATA


def dataexplorer_rows(uid: str) -> List[Dict]:
    """The person's own finished DataExplorer reports that can still be opened.
    Any error reading the store is logged by type and gives []."""
    try:
        from justdata.apps.dataexplorer import job_service as js_mod
        svc = js_mod.get_job_service()
        records = svc.store.list_by_owner(uid, DE_READ_CAP)
        out = []
        for rec in records:
            if not rec or rec.get("owner") != uid or rec.get("status") != js_mod.DONE:
                continue
            if not svc.result_is_current(rec):
                continue
            ran_at = _aware(rec.get("created_at"))
            until = ap_date(_aware((rec.get("result") or {}).get("expires_at")))
            out.append({
                "app": DATAEXPLORER,
                "app_name": "DataExplorer",
                "geography": dataexplorer_geography(rec.get("report_type"), rec.get("request")),
                "ran_at": ran_at,
                "ran_on": ap_date(ran_at) or NO_DATA,
                "available_until": f"Available until {until}" if until else None,
                "url": f"/dataexplorer/report/{quote(str(rec['job_id']), safe='')}",
            })
        return out
    except Exception as e:
        logger.warning("Account page: DataExplorer reports unavailable: %s", type(e).__name__)
        return []


def _sight_rows(uid: str, openable_apps) -> List[Dict]:
    try:
        rows = fetch_rows(uid)
    except Exception as e:
        logger.warning("Account page: report history unavailable: %s", type(e).__name__)
        return []
    out = []
    for row in rows:
        app = row.get("app_name")
        if app not in APP_NAMES or app not in openable_apps:
            continue
        try:
            params = json.loads(row.get("parameters_json") or "{}")
        except (TypeError, ValueError):
            params = {}
        out.append({
            "app": app,
            "app_name": APP_NAMES[app],
            "geography": geography(app, params),
            "ran_at": row.get("ran_at"),
            "ran_on": ap_date(row.get("ran_at")) or NO_DATA,
            "available_until": None,
            "url": f"/{app}/report?job_id={quote(str(row['job_id']), safe='')}",
        })
    return out


def report_history(uid: str, openable_apps) -> List[Dict]:
    """[{app, app_name, geography, ran_at, ran_on, available_until, url}], newest first,
    at most LIMIT. A source that can't be read leaves its rows out and the rest show.
    `openable_apps` is the set of app keys the user can open now; a run in an
    app they can no longer open is left out, since its link would not work."""
    if not uid:
        return []
    rows = _sight_rows(uid, openable_apps)
    if DATAEXPLORER in openable_apps:
        rows += dataexplorer_rows(uid)
    floor = datetime.min.replace(tzinfo=timezone.utc)
    rows.sort(key=lambda r: _aware(r.get("ran_at")) or floor, reverse=True)
    return rows[:LIMIT]
