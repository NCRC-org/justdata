"""Cost metering for an app whose work is one web request, not a background job.

The Sight apps and MergerMeter run an analysis on a worker thread and log one
usage row when it ends (backend.reports.record_completion). BranchMapper has no
worker: each map action is one request that runs BigQuery queries and returns.
metered_request() gives such a request the same treatment. It labels the
request's BigQuery jobs with the app and a fresh job id, and when the view
returns it reads what those jobs cost (query_context.take_run_cost) and writes
one usage_log row through the same log_usage the other apps use. No new table.

A request that ran no BigQuery query writes no row (nothing was built or
billed), and an error response is logged as a failed run, which the cost
reports leave out of the averages.
"""

import functools
import logging
import threading
import time
import uuid
from typing import Callable, Dict, Optional

from justdata.shared.utils.query_context import set_query_context, take_run_cost

logger = logging.getLogger(__name__)


def _failure(response) -> Optional[str]:
    """An error text when the view's response is a failure, else None."""
    from flask import make_response
    try:
        resp = make_response(response)
    except Exception:
        return None
    if resp.status_code >= 400:
        return f"HTTP {resp.status_code}"
    return None


def write_usage_row(app_name: str, params: Dict, caller, job_id: str, started_at: float,
                    costs: Dict, error: Optional[str]) -> None:
    """One usage_log row. Never raises: usage logging must not fail a request."""
    try:
        from justdata.shared.utils.analysis_cache import log_usage
        from justdata.shared.utils.query_context import measured_params
        log_usage(
            user_type=caller.user_type, app_name=app_name,
            params=measured_params(params, costs),
            cache_key="", cache_hit=False, job_id=job_id,
            response_time_ms=int((time.time() - started_at) * 1000),
            costs=costs, error_message=error,
            user_id=caller.user_id, user_email=caller.user_email,
            ip_address=caller.ip_address, user_agent=caller.user_agent,
            # The app's own account may not write the cache dataset; the
            # general account does (DataExplorer logs the same way).
            credentials_app="",
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("%s usage: could not log job %s: %s", app_name, job_id, e)


def metered_request(app_name: str, params_fn: Callable[[], Dict],
                    writer: Callable = write_usage_row,
                    background: bool = True):
    """Decorator for a Flask view. params_fn() returns the run's parameters from
    the request (it is called inside the request). writer and background are
    parameters so tests can observe the row without BigQuery."""
    def decorate(view):
        @functools.wraps(view)
        def wrapper(*args, **kwargs):
            from justdata.backend.reports import identify_caller
            job_id = str(uuid.uuid4())
            started = time.time()
            try:
                caller = identify_caller()
                params = params_fn() or {}
            except Exception:  # noqa: BLE001 - metering never blocks the view
                return view(*args, **kwargs)
            set_query_context(app=app_name, job_id=job_id)
            error = None
            try:
                response = view(*args, **kwargs)
                error = _failure(response)
                return response
            except Exception as e:  # noqa: BLE001
                error = f"{type(e).__name__}"
                raise
            finally:
                # Back to the app label only: the next request on this thread
                # must not inherit this run's job id.
                set_query_context(app=app_name, job_id=None)
                costs = take_run_cost(job_id)
                if costs is not None:
                    args_ = (app_name, params, caller, job_id, started, costs, error)
                    if background:
                        threading.Thread(target=writer, args=args_, daemon=True).start()
                    else:
                        writer(*args_)
        return wrapper
    return decorate
