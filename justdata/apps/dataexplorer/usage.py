"""DataExplorer usage log: one row per report, read by Analytics > DataExplorer (Jay, 2026-12-04).

Each Lender Report or Area Report request writes one row to this deploy's
`usage_log` (the same table the Sight apps use) with app_name 'dataexplorer'.
The row holds who asked (Firebase UID, email, role, and the organization on
their user record at the time), the lender or the area, and the filters.
No IP address or browser string is stored.

Deleting an account (Your account, or Administration) deletes these rows with
the rest of the person's usage history: main/auth/services/account_deletion.py.
Nothing else keeps a copy.

Rows are written with a DML INSERT, not a stream, so a DELETE can remove them
at once. Writing happens on a background thread and never fails a report.
"""
import logging
import threading
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

APP = "dataexplorer"
NO_DATA = "no_data"   # error_message for a lender with no lending in the chosen geography


def _organization(uid: Optional[str]) -> Optional[str]:
    """The organization on the user's Firestore record, or None."""
    if not uid:
        return None
    try:
        from justdata.main.auth.services.firebase_client import get_user_doc
        doc = get_user_doc(uid) or {}
    except Exception as e:  # pragma: no cover - Firestore unavailable
        logger.warning("DataExplorer usage: no user record for %s: %s", uid, e)
        return None
    org = str(doc.get("organization") or doc.get("hubspot_company_name") or "").strip()
    return org or None


def report_params(kind: str, payload: Dict[str, Any], organization: Optional[str]) -> Dict[str, Any]:
    """What one report request asked for, in the shape the Analytics page reads."""
    payload = payload or {}
    params: Dict[str, Any] = {"report": kind, "organization": organization,
                              "filters": payload.get("filters") or {}}
    # The report's code revision, so cost ranges can be tied to the code that produced them
    # (a peer-logic or query change moves the cost; the cost audit refits on a new revision).
    try:
        from justdata.shared.utils.analysis_cache import REPORT_REVISIONS
        params["report_revision"] = int(REPORT_REVISIONS["dataexplorer"])
    except Exception:  # noqa: BLE001 - never block a usage row
        pass
    if kind == "lender":
        lender = payload.get("lender") or {}
        params.update({
            "lender": {"name": lender.get("name"), "lei": lender.get("lei"), "type": lender.get("type")},
            "geography_scope": payload.get("geography_scope"),
            "metro": payload.get("custom_cbsa_name"),
            "cbsa": payload.get("custom_cbsa"),
            "comparison_group": payload.get("comparison_group"),
        })
        peers = payload.get("custom_peers")
        if isinstance(peers, (list, tuple)):
            # Only the count: the LEIs are not needed to price the run, and the list can be 50 long.
            params["custom_peer_count"] = len(peers)
        years = payload.get("years")
        if years:
            params["years"] = years
    else:
        geo = payload.get("geography") or {}
        params.update({
            "metro": geo.get("cbsa_name"),
            "cbsa": geo.get("cbsa"),
            "area_counties": [str(c) for c in (geo.get("counties") or [])],
        })
    return params


def _write(kind, payload, caller, job_id, started_at, error, cache_hit=False) -> None:
    try:
        from justdata.shared.utils.analysis_cache import log_usage
        from justdata.shared.utils.query_context import take_run_cost
        params = report_params(kind, payload, _organization(caller.user_id))
        # What the run cost: BigQuery bytes billed at the on-demand price, from every
        # query the run's thread labelled with this job id. A failed run still spent
        # money, so it is read for both. None means nothing was metered; the row then
        # has no "measured" entry and Analytics shows the cost as not measured.
        costs = take_run_cost(job_id)
        try:   # the measured cost also goes on the shared job record (job_service.record_cost)
            from justdata.apps.dataexplorer.job_service import get_job_service
            get_job_service().record_cost(job_id, costs)
        except Exception as e:
            logger.warning("DataExplorer usage: could not record cost on job %s: %s", job_id, e)
        if costs:
            from justdata.shared.utils.query_context import measured_params
            params = measured_params(params, costs)
        # Outcome for the cost audit: a failed or no-data run still spent money, and the
        # averages leave it out, so the audit needs to tell the three apart.
        params["outcome"] = "ok" if not error else ("no_data" if error == NO_DATA else "failed")
        log_usage(
            user_type=caller.user_type, app_name=APP,
            params=params, costs=costs,
            cache_key="", cache_hit=bool(cache_hit), job_id=job_id,
            response_time_ms=int((time.time() - started_at) * 1000),
            error_message=error, user_id=caller.user_id, user_email=caller.user_email,
            ip_address=None, user_agent=None,
            # The DataExplorer account reads its own dataset only; the general
            # account writes the cache dataset (it already writes signin_refusals).
            credentials_app="",
        )
    except Exception as e:
        logger.warning("DataExplorer usage: could not log job %s: %s", job_id, e)


def log_report(kind: str, payload: Dict[str, Any], caller, job_id: str, started_at: float,
               error: Optional[str] = None, cache_hit: bool = False) -> None:
    """Record one report request in the background. kind is 'lender' or 'area'.
    cache_hit marks a request answered by a stored report (as the Sight apps do)."""
    threading.Thread(target=_write, args=(kind, payload, caller, job_id, started_at, error, cache_hit),
                     daemon=True).start()


def log_report_now(kind: str, payload: Dict[str, Any], caller, job_id: str, started_at: float,
                   error: Optional[str] = None, cache_hit: bool = False) -> None:
    """Same row, written before this returns. For a job worker, which must not leave the
    write to a background thread: once its stream closes the instance may get no CPU.
    Never raises (a usage failure must not fail a report)."""
    _write(kind, payload, caller, job_id, started_at, error, cache_hit)

