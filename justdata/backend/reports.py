"""Analysis-cache lookups and usage logging, shared by the report apps."""

import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from flask import g, has_app_context, request, session

from justdata.main.auth import can_force_refresh, get_current_user, get_user_type
from justdata.shared.utils.analysis_cache import (
    generate_cache_key,
    get_cached_result,
    log_usage,
)
from justdata.shared.utils.progress_tracker import update_progress


@dataclass(frozen=True)
class Caller:
    """Who asked for the analysis, resolved while the request context exists."""
    user_type: str
    user_id: Optional[str] = None
    user_email: Optional[str] = None
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None


@dataclass(frozen=True)
class CachedAnalysis:
    job_id: str
    cache_key: str
    result_data: Dict[str, Any]


def identify_caller() -> Caller:
    """Resolve the caller's tier and identity.

    Must be called inside the request context. Background workers get no request,
    so pass the returned Caller into them rather than calling this again.
    """
    user = get_current_user()
    user_id = user.get('uid') if user else None
    user_email = user.get('email') if user else None

    # Some sign-in paths populate the session without get_current_user seeing it.
    if not user_id and not user_email and 'firebase_user' in session:
        stored = session.get('firebase_user', {})
        user_id = stored.get('uid') or user_id
        user_email = stored.get('email') or user_email

    return Caller(
        user_type=get_user_type(),
        user_id=user_id,
        user_email=user_email,
        # Captured here because the worker thread has no request to read them from.
        ip_address=request.remote_addr,
        user_agent=request.headers.get('User-Agent'),
    )


def lookup_cached_analysis(app_name: str, params: Dict[str, Any], caller: Caller,
                           force_refresh_requested: bool = False,
                           still_available: Optional[Callable[[str], bool]] = None,
                           ) -> Optional[CachedAnalysis]:
    """Return a completed cached analysis, or None to run a fresh one.

    An app whose result lives outside BigQuery (MergerMeter's workbook in GCS)
    passes `still_available(job_id)`; a hit whose result is gone is a miss, so
    the analysis runs again instead of serving a report that cannot load.

    A cache bypass is honoured only for privileged users: regenerating costs a
    full BigQuery scan plus the AI narrative calls, so it stays staff-gated
    regardless of what the client sends.
    """
    # Recorded for run_in_background(): the worker's BigQuery jobs are
    # labelled with the app, and a honoured force refresh also skips
    # BigQuery's own result cache (shared/utils/query_context.py).
    forced = bool(force_refresh_requested and can_force_refresh(caller.user_type))
    if has_app_context():
        g.bq_app = app_name
        g.bq_bypass_cache = forced
    if forced:
        print(f"[INFO] {app_name}: force refresh requested, bypassing cache")
        return None

    cached = get_cached_result(app_name, params, caller.user_type)
    if not cached:
        return None
    if still_available is not None and not still_available(cached['job_id']):
        print(f"[INFO] {app_name}: cached job {cached['job_id']} has no stored result; running again")
        return None

    return CachedAnalysis(
        job_id=cached['job_id'],
        cache_key=cached.get('cache_key') or generate_cache_key(app_name, params),
        result_data=cached.get('result_data') or {},
    )


def record_cache_hit(app_name: str, params: Dict[str, Any], caller: Caller,
                     cached: CachedAnalysis, started_at: float,
                     request_id: Optional[str] = None) -> None:
    """Mark the cached job complete and log the hit.

    The result already lives in BigQuery under this job_id, so /report-data
    resolves it without the analysis running again.
    """
    update_progress(cached.job_id, {
        'percent': 100,
        'step': 'Analysis complete (from cache)',
        'done': True,
        'cached': True,
    })

    _log(app_name, params, caller, cached.cache_key, True, cached.job_id,
         started_at, request_id, costs={'bigquery': 0.0, 'ai': 0.0, 'total': 0.0})


def record_completion(app_name: str, params: Dict[str, Any], caller: Caller,
                      job_id: str, started_at: float,
                      request_id: Optional[str] = None,
                      costs: Optional[Dict[str, float]] = None,
                      error_message: Optional[str] = None) -> None:
    """Log a freshly computed analysis, successful or failed.

    Safe to call from a worker thread. Pass error_message when the analysis
    failed, so the run still appears in usage reporting rather than vanishing.
    """
    # The run's measured cost (BigQuery bytes billed, AI tokens). A failed run
    # still spent money, so this is read whether or not it succeeded. An
    # explicit costs argument still wins.
    if costs is None:
        from justdata.shared.utils.query_context import take_run_cost
        costs = take_run_cost(job_id)
    _log(app_name, params, caller, generate_cache_key(app_name, params), False,
         job_id, started_at, request_id, costs=costs, error_message=error_message)


def record_late_cost(app_name: str, job_id: str, costs: Optional[Dict[str, float]]) -> None:
    """Add cost that arrived after the run's usage row was written (narratives
    written again after a restart, MergerMeter's on-demand summary) to that row.

    One UPDATE of the run's own usage_log row; no new table. Never raises: usage
    logging must not fail a report or a narrative."""
    if not job_id or not costs or not (costs.get('ai') or costs.get('bigquery')):
        return
    try:
        from google.cloud import bigquery
        from justdata.shared.utils.analysis_cache import PROJECT_ID, USAGE_TABLE, get_bigquery_client
        client = get_bigquery_client(PROJECT_ID)
        sql = f"""
        UPDATE `{USAGE_TABLE}`
        SET bigquery_cost_usd = IFNULL(bigquery_cost_usd, 0) + @bq,
            ai_cost_usd = IFNULL(ai_cost_usd, 0) + @ai,
            total_cost_usd = IFNULL(total_cost_usd, 0) + @bq + @ai
        WHERE job_id = @job_id AND app_name = @app AND cache_hit = FALSE
        """
        client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("bq", "FLOAT64", float(costs.get('bigquery') or 0.0)),
            bigquery.ScalarQueryParameter("ai", "FLOAT64", float(costs.get('ai') or 0.0)),
            bigquery.ScalarQueryParameter("job_id", "STRING", job_id),
            bigquery.ScalarQueryParameter("app", "STRING", app_name.lower()),
        ])).result()
    except Exception as e:
        print(f"[WARN] {app_name}: could not add late cost to job {job_id}: {e}")


def _log(app_name, params, caller, cache_key, cache_hit, job_id, started_at,
         request_id, costs=None, error_message=None) -> None:
    # Usage logging is telemetry: a failure here must never surface as a failed
    # analysis to the user.
    try:
        from justdata.shared.utils.query_context import measured_params
        log_usage(
            user_type=caller.user_type,
            app_name=app_name,
            params=measured_params(params, costs),
            cache_key=cache_key,
            cache_hit=cache_hit,
            job_id=job_id,
            response_time_ms=int((time.time() - started_at) * 1000),
            costs=costs,
            error_message=error_message,
            request_id=request_id,
            user_id=caller.user_id,
            user_email=caller.user_email,
            ip_address=caller.ip_address,
            user_agent=caller.user_agent,
        )
    except Exception as e:
        print(f"[WARN] {app_name}: failed to log usage for job {job_id}: {e}")
