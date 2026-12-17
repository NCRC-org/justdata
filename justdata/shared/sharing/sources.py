"""Where each app keeps a finished report, read for sharing.

DataExplorer: the Firestore job store (report_jobs_<env>), 90-day results. The public
page reads the stored result from there and never queues, reruns or rebuilds a report.

LendSight, BizSight, BranchSight: BigQuery (analysis_results and analysis_result_sections,
shared/utils/analysis_cache.py), with no expiry. When an admin makes a share, the app's
own /report-data answer is read once (the same JSON its page draws from) and copied into
the share's Firestore snapshot, which lasts SIGHT_SHARE_DAYS (90) from creation. The public
page then reads only Firestore: a visitor can never cause a BigQuery query or an AI call.
"""
import inspect
import logging
from typing import Dict, Optional

from justdata.shared.utils.geo_data import place_with_state_abbr
from justdata.shared.utils.lender_names import proper_case

logger = logging.getLogger(__name__)

DATAEXPLORER = "dataexplorer"
SIGHT_APPS = ("lendsight", "bizsight", "branchsight")
SIGHT_SHARE_DAYS = 90        # the same as a DataExplorer stored report
APPS = (DATAEXPLORER,) + SIGHT_APPS


class ReportUnavailable(Exception):
    """The report is not finished, was never stored, or its stored copy is gone."""


class NarrativesPending(Exception):
    """A Sight report whose written summaries are still being prepared (tables first,
    text after): a share copies only a finished report, so it is refused until then."""


NARRATIVES_PENDING_MESSAGE = "This report is still being written. Try sharing again when it finishes."


# ---- plain text for titles and descriptions (stored metadata only, never AI text) ----

def _year_text(years) -> str:
    ys = sorted({int(y) for y in (years or []) if str(y).isdigit()})
    if not ys:
        return ""
    return str(ys[0]) if len(ys) == 1 else f"{ys[0]} to {ys[-1]}"


def _place(metadata: Dict) -> str:
    names = []
    for c in metadata.get("counties") or []:
        if isinstance(c, dict):
            c = c.get("name") or c.get("county_name") or ""
        if c:
            names.append(str(c))
    if not names and metadata.get("county_name"):
        names.append(str(metadata["county_name"]))
    if len(names) > 2:
        return f"{names[0]} and {len(names) - 1} other counties"
    return " and ".join(names) or "the selected area"


def _with_years(text: str, years: str) -> str:
    return f"{text} for {years}." if years else f"{text}."


def describe_sight(app: str, payload: Dict) -> Dict[str, str]:
    md = payload.get("metadata") or {}
    place, years = _place(md), _year_text(md.get("years"))
    if app == "lendsight":
        return {"title": f"LendSight Report: {place}",
                "description": _with_years(f"Mortgage lending by race, ethnicity and income in {place}, "
                                           "from public HMDA data", years)}
    if app == "bizsight":
        return {"title": f"BizSight Report: {place}",
                "description": _with_years(f"Small business lending by banks in {place}, "
                                           "from public CRA small business data", years)}
    return {"title": f"BranchSight Report: {place}",
            "description": _with_years(f"Bank branch locations and changes in {place}, "
                                       "from FDIC Summary of Deposits data", years)}


def describe_dataexplorer(result: Dict) -> Dict[str, str]:
    md = result.get("metadata") or {}
    rd = result.get("report_data") or {}
    if md.get("lender"):
        name = proper_case((md.get("lender") or {}).get("name") or "Lender")
        years = _year_text(rd.get("years") or md.get("years"))
        return {"title": f"Lender Report: {name}",
                "description": _with_years(f"Mortgage lending by {name} compared with peer lenders, "
                                           "from public HMDA data", years)}
    name = md.get("cbsa_name") or ((md.get("county_names") or ["Selected counties"])[0])
    years = _year_text((rd.get("section2") or {}).get("years") or md.get("years"))
    return {"title": f"Area Report: {name}",
            "description": _with_years(f"Mortgage lending, lenders and population in {name}, "
                                       "from public HMDA and Census data", years)}


# ---- share text: one short plain sentence for og:description, X and Bluesky ----
# Built from the stored report metadata only (never AI text), at share creation, and kept
# on the share record so it never changes. No period at the end, by design.

def _places(names) -> str:
    """County names as the share text says them, states as postal abbreviations:
    one, two joined with "and", or the first and how many others."""
    names = [place_with_state_abbr(n) for n in names if n]
    if len(names) > 2:
        return f"{names[0]} and {len(names) - 1} other counties"
    return " and ".join(names) or "the selected area"


def _sight_place(md: Dict) -> str:
    names = []
    for c in md.get("counties") or []:
        if isinstance(c, dict):
            c = c.get("name") or c.get("county_name") or ""
        if c:
            names.append(str(c))
    if not names and md.get("county_name"):
        name, state = str(md["county_name"]), str(md.get("state_name") or "")
        # BizSight keeps the county and its state apart.
        names.append(name if "," in name or not state else f"{name}, {state}")
    return _places(names)


def share_text_sight(app: str, payload: Dict) -> str:
    place = _sight_place(payload.get("metadata") or {})
    if app == "lendsight":
        return f"See mortgage lending in {place}"
    if app == "bizsight":
        return f"See small business lending in {place}"
    return f"See bank branches and the neighborhoods they serve in {place}"


def _possessive(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def de_is_applications(result: Dict) -> bool:
    """de_units.js isApplications: the report counts applications, not originations."""
    rd, md = result.get("report_data") or {}, result.get("metadata") or {}
    f = md.get("filters") or {}
    return rd.get("data_type") == "applications" or md.get("data_type") == "applications" \
        or f.get("actionTaken") == "application"


def de_area_place(md: Dict) -> str:
    """The Area Report's geography as its title line says it (de_area_report.js geoLine):
    the metro name, with "3 of 11 counties" when only some of its counties were chosen;
    otherwise the county names. States as postal abbreviations."""
    n = len(md.get("counties") or [])
    total = md.get("cbsa_total_counties")
    if md.get("cbsa_name"):
        name = place_with_state_abbr(md["cbsa_name"])
        return f"{name}, {n} of {total} counties" if total and n and n < total else name
    return _places([str(c) for c in md.get("county_names") or []])


def share_text_dataexplorer(result: Dict) -> str:
    md = result.get("metadata") or {}
    apps = de_is_applications(result)
    if md.get("lender"):
        name = proper_case(str((md.get("lender") or {}).get("name") or "").strip())
        whose = _possessive(name) if name else "this lender's"
        what = "mortgage applications compare" if apps else "mortgage lending compares"
        return f"See how {whose} {what} with its peers"
    what = "mortgage applications" if apps else "mortgage lending activity"
    return f"See {what} in {de_area_place(md)}"


# ---- DataExplorer: the Firestore job store ------------------------------------

def _de_service():
    from justdata.apps.dataexplorer.job_service import get_job_service
    return get_job_service()


def dataexplorer_stored(job_id: str):
    """(record, result) for a finished, unexpired report on the current report version.
    Raises ReportUnavailable otherwise. Reads Firestore only; never starts or reruns a job."""
    from justdata.apps.dataexplorer.job_service import current_report_version
    from justdata.apps.dataexplorer.job_store import DONE
    svc = _de_service()
    rec = svc.store.get(job_id)
    if not rec or rec.get("status") != DONE or not svc.result_is_unexpired(rec):
        raise ReportUnavailable("not stored")
    if (rec.get("report_version") or 0) < current_report_version():
        # Built on an older calculation: the owner's page would rebuild it, a share never does.
        raise ReportUnavailable("outdated")
    result = svc.load_result(job_id, rec)
    if not result or not result.get("success"):
        raise ReportUnavailable("no result")
    return rec, result


# ---- Sight apps: the app's own /report-data answer --------------------------

def sight_report_json(app: str, job_id: str) -> Optional[Dict]:
    """The JSON the app's /report-data returns for this job, read inside the admin's
    request (one BigQuery read). The view is called without its login decorators, which
    the share route has already passed with the admin check. Raises NarrativesPending
    while the report's narratives are still being written: only a finished report is
    copied. (This is the admin's request, so the app's own orphan restart may run here,
    as it would on the admin's report page; a visitor's request never reaches it.)"""
    from flask import current_app
    view = current_app.view_functions.get(f"{app}.report_data")
    if view is None:
        return None
    raw = inspect.unwrap(view)
    with current_app.test_request_context(f"/{app}/report-data", query_string={"job_id": job_id}):
        resp = current_app.make_response(raw())
    if resp.status_code != 200:
        return None
    body = resp.get_json(silent=True)
    if not body or not body.get("success"):
        return None
    stored_app = str((body.get("metadata") or {}).get("app_name") or "").lower()
    if stored_app and stored_app != app:
        return None
    if body.get("narratives_pending") or body.get("narratives_orphaned"):
        raise NarrativesPending(app)
    return body


def branchsight_extras(payload: Dict) -> Dict:
    """BranchSight's Geography Context table comes from a second request; keep its answer
    with the snapshot so the public page can show it without a query."""
    raw = ((payload.get("data") or {}).get("raw_data")) or []
    geoid5 = str((raw[0] or {}).get("geoid5") or "") if raw else ""
    if len(geoid5) != 5 or not geoid5.isdigit():
        return {}
    try:
        from justdata.apps.branchsight.data_utils import tract_context
        return {"geography_context": {geoid5: tract_context(geoid5)}}
    except Exception as e:  # noqa: BLE001 - the table is optional; the page hides it
        logger.warning("Share: BranchSight geography context not kept: %s", e)
        return {}


def prepare(app: str, job_id: str) -> Dict:
    """What a new share needs: title, description, share_text, expires_at, report_owner, the snapshot
    for a Sight app, and the report data (payload) the preview image is drawn from.
    Called in the admin's request only. Raises ReportUnavailable."""
    if app == DATAEXPLORER:
        rec, result = dataexplorer_stored(job_id)
        info = describe_dataexplorer(result)
        info["share_text"] = share_text_dataexplorer(result)
        info.update(expires_at=(rec.get("result") or {}).get("expires_at"), snapshot=None,
                    report_owner=rec.get("owner"), payload=result,
                    result_sha256=(rec.get("result") or {}).get("sha256"),
                    report_kind="lender" if (result.get("metadata") or {}).get("lender") else "area")
        return info
    if app not in SIGHT_APPS:
        raise ReportUnavailable("unknown app")
    payload = sight_report_json(app, job_id)
    if not payload:
        raise ReportUnavailable("not stored")
    snapshot = {"report": payload}
    if app == "branchsight":
        snapshot.update(branchsight_extras(payload))
    info = describe_sight(app, payload)
    info["share_text"] = share_text_sight(app, payload)
    # Sight results in BigQuery carry no expiry; the share's copy lasts SIGHT_SHARE_DAYS
    # from creation, as long as a DataExplorer stored report (Jay, 2026-12-08).
    from datetime import timedelta
    from justdata.shared.sharing.store import utcnow
    info.update(expires_at=utcnow() + timedelta(days=SIGHT_SHARE_DAYS), snapshot=snapshot,
                report_owner=None, payload=payload, report_kind=app)
    return info
