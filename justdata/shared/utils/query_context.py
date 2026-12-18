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

# Longest total wait, when a run is logged, for its BigQuery jobs that are still
# running (a failed or killed run). Jobs still unfinished after this are counted
# in unsettled_queries so the audit can see that the run's cost is a floor.
SETTLE_SECONDS = 30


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
            job_id, {"started": now, "jobs": [], "ai_usd": 0.0,
                     "ai_calls": 0, "input_tokens": 0, "output_tokens": 0})

    def add_bq_job(self, job_id: Optional[str], query_job) -> None:
        if not job_id or query_job is None:
            return
        with self._lock:
            self._entry(job_id)["jobs"].append(query_job)

    def add_ai_cost(self, job_id: Optional[str], usd: float,
                    input_tokens: int = 0, output_tokens: int = 0) -> None:
        if not job_id or not usd:
            return
        with self._lock:
            entry = self._entry(job_id)
            entry["ai_usd"] += float(usd)
            entry["ai_calls"] += 1
            entry["input_tokens"] += int(input_tokens or 0)
            entry["output_tokens"] += int(output_tokens or 0)

    def mark_unsettled_work(self, job_id: Optional[str]) -> None:
        """A worker of this run was still going when the run had to be logged, so queries it
        has not submitted yet are missing from the cost. Counted in unsettled_queries."""
        if not job_id:
            return
        with self._lock:
            self._entry(job_id)["unsettled_work"] = self._entry(job_id).get("unsettled_work", 0) + 1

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
        unsettled = int(entry.get("unsettled_work", 0))
        deadline = time.time() + SETTLE_SECONDS
        for job in entry["jobs"]:
            try:
                value = job.total_bytes_billed
                if value is None and not job.done():
                    # A run that failed or was cut short can leave queries still
                    # running. Their bytes are real spend, so wait for them to finish
                    # instead of counting them as zero, but never past the total budget:
                    # once it is spent, the rest are counted as unsettled without waiting.
                    remaining = deadline - time.time()
                    if remaining <= 0:
                        unsettled += 1
                        continue
                    try:
                        job.result(timeout=remaining)
                    except Exception:
                        pass
                    job.reload()
                    value = job.total_bytes_billed
                if value is None:
                    unsettled += 1      # still running or unreadable: its cost is unknown
                billed += int(value or 0)
            except Exception:
                # An unreadable job counts as unmetered, never as an error.
                unsettled += 1
                continue
        bq = billed / _BYTES_PER_TIB * BQ_USD_PER_TIB
        ai = entry["ai_usd"]
        return {"bigquery": round(bq, 6), "ai": round(ai, 6),
                "total": round(bq + ai, 6), "bytes_billed": billed,
                "queries": len(entry["jobs"]), "unsettled_queries": unsettled,
                "ai_calls": entry["ai_calls"],
                "input_tokens": entry["input_tokens"],
                "output_tokens": entry["output_tokens"]}


run_costs = RunCostMeter()


def take_run_cost(job_id: Optional[str]) -> Optional[Dict[str, float]]:
    return run_costs.take(job_id)


def mark_unsettled_work() -> None:
    """Note that a worker of the run in this thread was still going when the run was logged."""
    run_costs.mark_unsettled_work(_job.get())


def measured_params(params: Optional[dict], costs: Optional[dict]) -> dict:
    """params plus a "measured" entry (BigQuery bytes and queries, AI calls and
    tokens) for the usage row, so Analytics can show them per run. Returns
    params unchanged when nothing was metered."""
    params = dict(params or {})
    if costs:
        params["measured"] = {k: costs.get(k, 0) for k in
                              ("bytes_billed", "queries", "unsettled_queries", "ai_calls",
                                      "input_tokens", "output_tokens")}
    return params


def add_ai_cost(usd: float, input_tokens: int = 0, output_tokens: int = 0) -> None:
    """Add an AI call's cost (and tokens) to the run in this thread, if there is one."""
    run_costs.add_ai_cost(_job.get(), usd, input_tokens, output_tokens)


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


def in_current_context(fn):
    """Wrap fn so it runs inside a copy of the caller's context.

    A worker thread starts with an empty context, so a BigQuery job it submits
    carries no app or job label and never reaches the run's cost meter. Wrap
    the callable on the thread that owns the run, then hand the wrapper to the
    pool or thread:  pool.submit(in_current_context(fn), arg).
    Each call gets its own copy, so one wrapper may be submitted several times.
    """
    ctx = contextvars.copy_context()

    def run(*args, **kwargs):
        return ctx.copy().run(fn, *args, **kwargs)

    run.__name__ = getattr(fn, "__name__", "run")
    return run
