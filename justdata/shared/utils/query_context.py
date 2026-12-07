"""Per-analysis context for BigQuery jobs (spec 04 A5).

Every BigQuery job an analysis runs carries labels (app, env, job, refresh) so
bytes billed can be attributed to one run exactly from
INFORMATION_SCHEMA.JOBS, and a staff force-refresh run disables BigQuery's own
result cache so its timings and bytes are real.

How the context gets there:
  1. In the request thread, backend.lookup_cached_analysis() records the app
     and whether a force refresh was honoured on flask.g (request-scoped, so
     nothing leaks between requests on a reused thread).
  2. backend.run_in_background(work, job_id=...) reads those values and sets
     them as context variables inside the new worker thread only.
  3. get_bigquery_client() returns clients whose query() applies them
     (apply_to_job_config), so every app's queries are covered, including
     BizSight's wrapper that calls client.query directly.
Queries outside an analysis (dropdown lookups) get only the env label.

Cost metering: the same wrapper hands each job it submits to a per-run meter
(RunCostMeter), and ai_provider.log_ai_usage adds each AI call's cost to it.
When the run is logged, take_run_cost() returns what the run actually cost:
BigQuery bytes billed times the on-demand price, plus the AI spend. This
replaces the flat estimates the apps used to log.
"""

import contextvars
import os
import re
import threading
import time
from typing import Dict, Optional

_app = contextvars.ContextVar("justdata_bq_app", default=None)
_job = contextvars.ContextVar("justdata_bq_job", default=None)
_bypass_cache = contextvars.ContextVar("justdata_bq_bypass_cache", default=False)

_LABEL_RE = re.compile(r"[^a-z0-9_-]")


def _label(value) -> str:
    """BigQuery label values: lowercase letters, digits, _ and -, max 63."""
    return _LABEL_RE.sub("_", str(value).lower())[:63]


def set_query_context(app: Optional[str] = None, job_id: Optional[str] = None,
                      bypass_cache: bool = False) -> None:
    """Set the context for the current thread. Call only in a worker thread."""
    _app.set(app)
    _job.set(job_id)
    _bypass_cache.set(bool(bypass_cache))


def current_job() -> Optional[str]:
    """The job id of the analysis running in this thread, if any."""
    return _job.get()


def current_app() -> Optional[str]:
    return _app.get()


def current_labels() -> dict:
    labels = {"env": _label(os.getenv("JUSTDATA_ENV") or "local")}
    if _app.get():
        labels["app"] = _label(_app.get())
    if _job.get():
        labels["job"] = _label(_job.get())
    if _bypass_cache.get():
        labels["refresh"] = "forced"
    return labels


def apply_to_job_config(job_config):
    """Add the current labels to a QueryJobConfig (or a new one) and, for a
    forced refresh, turn BigQuery's result cache off. Existing labels win."""
    from google.cloud.bigquery import QueryJobConfig
    job_config = job_config or QueryJobConfig()
    job_config.labels = {**current_labels(), **(job_config.labels or {})}
    if _bypass_cache.get():
        job_config.use_query_cache = False
    return job_config


# BigQuery on-demand analysis price, US dollars per TiB billed (first TiB each
# month is free at the account level; that is ignored so the figure is the
# list-price cost of the run, not what this month's invoice happens to show).
BQ_USD_PER_TIB = 6.25
_BYTES_PER_TIB = 1024 ** 4

# A run's entry is dropped if nobody collects it (a worker that died before it
# logged), so the meter cannot grow without bound.
_ENTRY_TTL_SECONDS = 6 * 3600


class RunCostMeter:
    """Accumulates what one analysis run cost, keyed by its job id.

    BigQuery jobs are kept as objects and read when the run is logged, because
    bytes billed is only known once a job has finished. AI cost is added in
    dollars as each call returns. Thread-safe: narrative calls and queries run
    on several threads of the same run.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._runs: Dict[str, dict] = {}

    def _entry(self, job_id: str) -> dict:
        now = time.time()
        for stale in [k for k, v in self._runs.items()
                      if now - v["started"] > _ENTRY_TTL_SECONDS]:
            del self._runs[stale]
        return self._runs.setdefault(
            job_id, {"started": now, "jobs": [], "ai_usd": 0.0})

    def add_bq_job(self, job_id: Optional[str], query_job) -> None:
        if not job_id or query_job is None:
            return
        with self._lock:
            self._entry(job_id)["jobs"].append(query_job)

    def add_ai_cost(self, job_id: Optional[str], usd: float) -> None:
        if not job_id or not usd:
            return
        with self._lock:
            self._entry(job_id)["ai_usd"] += float(usd)

    def take(self, job_id: Optional[str]) -> Optional[Dict[str, float]]:
        """Remove and return {'bigquery', 'ai', 'total'} for a run, or None if
        nothing was metered for it."""
        if not job_id:
            return None
        with self._lock:
            entry = self._runs.pop(job_id, None)
        if entry is None:
            return None
        billed = 0
        for job in entry["jobs"]:
            try:
                value = job.total_bytes_billed
                if value is None and not job.done():
                    job.reload()
                    value = job.total_bytes_billed
                billed += int(value or 0)
            except Exception:
                # An unreadable job counts as unmetered, never as an error.
                continue
        bq = billed / _BYTES_PER_TIB * BQ_USD_PER_TIB
        ai = entry["ai_usd"]
        return {"bigquery": round(bq, 6), "ai": round(ai, 6),
                "total": round(bq + ai, 6), "bytes_billed": billed,
                "queries": len(entry["jobs"])}


run_costs = RunCostMeter()


def take_run_cost(job_id: Optional[str]) -> Optional[Dict[str, float]]:
    return run_costs.take(job_id)


def add_ai_cost(usd: float) -> None:
    """Add an AI call's cost to the run in this thread, if there is one."""
    run_costs.add_ai_cost(_job.get(), usd)


def instrument_client(client):
    """Wrap client.query once so every job gets apply_to_job_config() and is
    handed to the run's cost meter."""
    if getattr(client, "_justdata_instrumented", False):
        return client
    original = client.query

    def query(sql, job_config=None, *args, **kwargs):
        query_job = original(sql, apply_to_job_config(job_config), *args, **kwargs)
        run_costs.add_bq_job(_job.get(), query_job)
        return query_job

    client.query = query
    client._justdata_instrumented = True
    return client
