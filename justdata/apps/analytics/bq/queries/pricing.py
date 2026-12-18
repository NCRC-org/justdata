"""What JustData costs: the data layer for the Analytics Pricing tab.

For every app and combined: the cost of each ORIGINAL run (a report built new;
cache hits and failed runs left out) split into BigQuery and AI cost, with
totals and averages for the last 30, 60 and 90 days, per-report detail, AI cost
by model and narrative section, and a reconciliation against Google and
Anthropic billing.

Where the numbers come from
  - usage_log (cache for production, cache_testing for testing): each run's
    measured bigquery_cost_usd and ai_cost_usd (shared/utils/query_context.py).
    Rows from before metering are flat estimates; they are counted as
    estimated_runs and never enter a dollar sum or an average.
  - firebase_analytics.ai_usage: one row per AI call, for the model and
    narrative-section split. It is not split by environment and, before
    2026-12-12, held duplicate rows, so the query counts distinct calls.
  - INFORMATION_SCHEMA.JOBS_BY_PROJECT: every BigQuery job, for the check that
    run-level logging captures the project's spend.
  - Anthropic Admin API (ANTHROPIC_ADMIN_KEY) and a Cloud Billing export table
    (BILLING_EXPORT_TABLE) when configured; "not_connected" when not.

build_pricing() takes plain rows so it is tested without BigQuery.
"""
import json
import os
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any, Callable, Dict, Iterable, List, Optional

from justdata.apps.analytics.sql_loader import load_sql
from justdata.apps.analytics.bq import client as _client_module
from justdata.apps.analytics.bq.client import get_bigquery_client, run_query
from justdata.shared.core.environment import CACHE_DATASETS
from justdata.shared.utils.query_context import BQ_USD_PER_TIB

APPS = ["lendsight", "bizsight", "branchsight", "dataexplorer", "mergermeter", "branchmapper"]
LABELS = {
    "lendsight": "LendSight", "bizsight": "BizSight", "branchsight": "BranchSight",
    "dataexplorer": "DataExplorer", "mergermeter": "MergerMeter", "branchmapper": "BranchMapper",
}
WINDOWS = [30, 60, 90]
# Apps whose report run writes AI narratives. A complete report from these has
# AI cost; a run without it (AI off, narratives that never finished) is not complete.
# MergerMeter calls the AI provider only for an optional summary a user asks for
# after the run (api_generate_ai_summary), so its run is complete without AI.
APPS_WITH_AI = ["lendsight", "bizsight", "branchsight"]
COMPLETE_NOTES = {
    "dataexplorer": "no AI narratives",
    "branchmapper": "no AI narratives",
    "mergermeter": "no AI narratives in the run (the AI summary is optional and added when requested)",
}
ENVS = ("all", "production", "staging", "testing")
# usage_log lives in the dataset of the deploy that wrote it.
DATASETS = {name: CACHE_DATASETS[name] for name in ("production", "staging", "testing")}
PROJECT = "justdata-ncrc"
REGION = "region-us"

CACHE_TTL_SECONDS = 300
_BYTES_PER_TIB = 1024 ** 4
ANTHROPIC_BASE = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_KEY_ENV = "ANTHROPIC_ADMIN_KEY"          # secret name: anthropic-admin-key
# Optional, comma separated: the API key id(s) of the JustData key ("justdata-app (testing and
# production)", its own service account since 2026-12-12). When set, the usage report is filtered
# to those keys, so tokens are compared for JustData alone. Anthropic's cost report cannot filter
# by key (it groups only by workspace and description), so dollars stay organization-wide and are
# not flagged. Find the id on the key's page in the Console or with the Admin API's List API Keys.
ANTHROPIC_KEY_IDS_ENV = "ANTHROPIC_API_KEY_IDS"
BILLING_TABLE_ENV = "BILLING_EXPORT_TABLE"

# Prices matched to the cent against Anthropic's own cost report on 2026-12-12.
PRICING_AS_OF = "2026-12-12"
VERIFIED_MODELS = {"claude-opus-5-5", "claude-haiku-5-5"}
PRICING_NOTE = "Opus 5.5 and Haiku 5.5 prices match Anthropic's cost report."

ESTIMATED_NOTE = ("Rows logged before measured costs began on December 2, 2026 are flat estimates "
                  "($2.00 or $3.00 BigQuery and $0.30 or $0.50 AI). They are counted as estimated "
                  "runs and left out of every dollar total and average.")


# ---------------------------------------------------------------- run rows

def _num(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _as_datetime(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def is_estimate_row(row: dict) -> bool:
    """A run logged before costs were measured (the monitor's rule), or one
    carrying the flat placeholder amounts exactly."""
    from justdata.apps.analytics.monitor import is_estimate
    probe = dict(row)
    probe["timestamp"] = _as_datetime(row.get("timestamp"))
    if is_estimate(probe):
        return True
    bq, ai = round(_num(row.get("bigquery_cost_usd")), 6), round(_num(row.get("ai_cost_usd")), 6)
    return bq in (2.0, 3.0) and ai in (0.3, 0.5)


def _params(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def normalize_run(row: dict, env: str) -> Optional[dict]:
    """One usage_log row as the page's run record, plus the fields the
    summaries need (_dt, _failed, _cache_hit). None if the row has no time."""
    from justdata.apps.analytics.monitor import counties_of, group_of, years_of
    ts = _as_datetime(row.get("timestamp"))
    if ts is None:
        return None
    params = _params(row.get("parameters"))
    measured_info = params.get("measured") if isinstance(params.get("measured"), dict) else {}
    bq = _num(row.get("bigquery_cost_usd"))
    ai = _num(row.get("ai_cost_usd"))
    estimate = is_estimate_row({**row, "timestamp": ts})
    billed = _num(measured_info.get("bytes_billed"))
    tib = billed / _BYTES_PER_TIB if billed else bq / BQ_USD_PER_TIB
    try:
        area = "; ".join(label for label, _ in counties_of(str(row.get("app_name")), params)) \
            or str(params.get("bank_name") or "")
    except Exception:  # noqa: BLE001 - an odd parameter shape leaves the area blank
        area = ""
    ms = row.get("response_time_ms")
    user_type = str(row.get("user_type") or "")
    size = ""
    if str(row.get("app_name") or "").lower() == "dataexplorer" and params.get("report") in ("lender", "area"):
        from justdata.apps.analytics.dataexplorer_usage import size_of
        counties = params.get("area_counties")
        size = size_of(params["report"], params, len(counties) if isinstance(counties, (list, tuple)) else 0)
    return {
        "timestamp": ts.astimezone(timezone.utc).isoformat(),
        "app": str(row.get("app_name") or "").lower(),
        "env": env,
        "area": area,
        "years": years_of(params),
        "user_group": group_of(user_type) or user_type,
        "_size": size,
        "queries": int(_num(measured_info.get("queries"))),
        "tib_billed": round(tib, 6),
        "bq_usd": round(bq, 6),
        "ai_calls": int(_num(measured_info.get("ai_calls"))),
        "input_tokens": int(_num(measured_info.get("input_tokens"))),
        "output_tokens": int(_num(measured_info.get("output_tokens"))),
        "ai_usd": round(ai, 6),
        "total_usd": round(bq + ai, 6),
        "seconds": round(_num(ms) / 1000, 1) if ms is not None else 0.0,
        "measured": not estimate,
        "_dt": ts,
        "_failed": bool(row.get("error_message")),
        "_cache_hit": bool(row.get("cache_hit")),
    }


def original_runs(runs: Iterable[dict]) -> List[dict]:
    """Runs that built a report new: no cache hit, no error."""
    return [r for r in runs if not r["_failed"] and not r["_cache_hit"]]


# ---------------------------------------------------------------- summaries

def percentile(values: List[float], q: float) -> float:
    """Linear-interpolation percentile (q from 0 to 1) of a list."""
    xs = sorted(values)
    if not xs:
        return 0.0
    pos = (len(xs) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def complete_runs(runs: List[dict]) -> List[dict]:
    """Measured original runs that are complete reports: with AI cost for an app that
    writes AI narratives, every measured run for the others."""
    return [r for r in runs if r["measured"] and (r["app"] not in APPS_WITH_AI or r["ai_usd"] > 0)]


def window_stats(runs: List[dict]) -> dict:
    """Totals and averages for original runs. Only measured runs carry dollars."""
    measured = [r for r in runs if r["measured"]]
    n = len(measured)
    bq = sum(r["bq_usd"] for r in measured)
    ai = sum(r["ai_usd"] for r in measured)
    with_ai = [r for r in measured if r["ai_usd"] > 0]
    na = len(with_ai)
    ai_when = sum(r["ai_usd"] for r in with_ai)
    tot_when = sum(r["total_usd"] for r in with_ai)

    def avg(x, d):
        return round(x / d, 6) if d else 0.0

    return {
        "runs": len(runs),
        "bq_usd": round(bq, 6), "ai_usd": round(ai, 6), "total_usd": round(bq + ai, 6),
        "avg_bq_usd": avg(bq, n), "avg_ai_usd": avg(ai, n), "avg_total_usd": avg(bq + ai, n),
        "median_total_usd": round(median(r["total_usd"] for r in measured), 6) if n else 0.0,
        "p90_total_usd": round(percentile([r["total_usd"] for r in measured], 0.9), 6),
        "max_total_usd": round(max((r["total_usd"] for r in measured), default=0.0), 6),
        "runs_with_ai": na,
        "share_with_ai": round(na / n, 4) if n else 0.0,
        "avg_ai_usd_when_ai": avg(ai_when, na),
        "avg_total_usd_when_ai": avg(tot_when, na),
        "estimated_runs": len(runs) - n,
        "measured_runs": n,
    }


def build_summary(runs: List[dict], now: datetime) -> dict:
    out: Dict[str, dict] = {}
    for key in APPS + ["combined"]:
        pool = [r for r in runs if key == "combined" or r["app"] == key]
        out[key] = {}
        for days in WINDOWS:
            cutoff = now - timedelta(days=days)
            in_window = [r for r in pool if r["_dt"] >= cutoff]
            stats = window_stats(in_window)
            # The headline: complete reports only (see complete_runs).
            stats["complete"] = window_stats(complete_runs(in_window))
            stats["complete"]["note"] = COMPLETE_NOTES.get(key, "") if key != "combined" else ""
            out[key][str(days)] = stats
    return out


def build_detail(runs: List[dict], ai_rows: List[dict], now: datetime) -> dict:
    """90-day detail per app (and combined): AI by model and report type, and BigQuery."""
    cutoff_day = (now - timedelta(days=90)).date()
    detail: Dict[str, dict] = {}
    from justdata.shared.analysis.ai_provider import AI_PRICING
    for key in APPS + ["combined"]:
        # Per-run averages are over complete reports, the same basis as the headline.
        pool = complete_runs([r for r in runs if key == "combined" or r["app"] == key])
        n = len(pool)
        rows = [a for a in ai_rows
                if (key == "combined" or a["app_name"] == key) and _row_day(a) >= cutoff_day]
        models: Dict[str, dict] = {}
        types: Dict[str, dict] = {}
        for a in rows:
            m = models.setdefault(a["model"], {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
            t = types.setdefault(a["report_type"], {"calls": 0, "cost_usd": 0.0})
            m["calls"] += int(_num(a["calls"]))
            m["input_tokens"] += int(_num(a["input_tokens"]))
            m["output_tokens"] += int(_num(a["output_tokens"]))
            m["cost_usd"] += _num(a["cost_usd"])
            t["calls"] += int(_num(a["calls"]))
            t["cost_usd"] += _num(a["cost_usd"])
        queries = sum(r["queries"] for r in pool)
        tib = sum(r["tib_billed"] for r in pool)
        detail[key] = {
            "models": [
                {"model": name, "calls": v["calls"], "input_tokens": v["input_tokens"],
                 "output_tokens": v["output_tokens"], "cost_usd": round(v["cost_usd"], 6),
                 "price_input_per_m": (AI_PRICING.get(name) or {}).get("input"),
                 "price_output_per_m": (AI_PRICING.get(name) or {}).get("output")}
                for name, v in sorted(models.items(), key=lambda kv: -kv[1]["cost_usd"])],
            "report_types": [
                {"report_type": name, "calls": v["calls"], "cost_usd": round(v["cost_usd"], 6),
                 "avg_per_run_usd": round(v["cost_usd"] / n, 6) if n else 0.0}
                for name, v in sorted(types.items(), key=lambda kv: -kv[1]["cost_usd"])],
            "bq": {"queries": queries, "tib_billed": round(tib, 6),
                   "usd": round(sum(r["bq_usd"] for r in pool), 6),
                   "avg_queries_per_run": round(queries / n, 2) if n else 0.0,
                   "avg_tib_per_run": round(tib / n, 6) if n else 0.0},
        }
    return detail


def build_dataexplorer_sizes(runs: List[dict]) -> List[dict]:
    """DataExplorer cost by report size (a lender's geography, or how many counties an area covers):
    measured original runs only. This is the cost view that used to sit on the DataExplorer tab."""
    from justdata.apps.analytics.dataexplorer_usage import SIZE_ORDER
    pool = [r for r in runs if r["app"] == "dataexplorer" and r["measured"] and r.get("_size")]
    out = []
    for size in sorted({r["_size"] for r in pool},
                       key=lambda s: SIZE_ORDER.index(s) if s in SIZE_ORDER else len(SIZE_ORDER)):
        group = [r for r in pool if r["_size"] == size]
        n = len(group)
        costs = [r["total_usd"] for r in group]
        out.append({
            "size": size, "runs": n,
            "avg_usd": round(sum(costs) / n, 6), "p95_usd": round(percentile(costs, 0.95), 6),
            "max_usd": round(max(costs), 6), "total_usd": round(sum(costs), 6),
            "avg_seconds": round(sum(r["seconds"] for r in group) / n, 1),
            "avg_tib": round(sum(r["tib_billed"] for r in group) / n, 6),
            "avg_queries": round(sum(r["queries"] for r in group) / n, 1),
        })
    return out


def _row_day(row: dict) -> date:
    day = row.get("day")
    if isinstance(day, datetime):
        return day.date()
    if isinstance(day, date):
        return day
    return date.fromisoformat(str(day)[:10])


# ---------------------------------------------------------------- reconciliation

def _not_connected(message: str) -> dict:
    return {"status": "not_connected", "message": message}


def check_billing_table_name(name: str) -> bool:
    """A fully qualified table, project.dataset.table, nothing else (it is placed in SQL text)."""
    return bool(re.fullmatch(r"[A-Za-z0-9_.-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_$-]+", name or ""))


_EXPORT_REQUIRED = {"service": {"description"}, "sku": {"description"}, "project": {"id"},
                    "cost": None, "credits": None, "usage_start_time": None}


def export_schema_problem(schema) -> Optional[str]:
    """None when the table has the standard export columns, else what is missing."""
    fields = {f.name: f for f in schema}
    missing = []
    for name, subs in _EXPORT_REQUIRED.items():
        if name not in fields:
            missing.append(name)
        elif subs:
            have = {s.name for s in (getattr(fields[name], "fields", None) or ())}
            missing += [f"{name}.{s}" for s in sorted(subs - have)]
    return ("The billing export table is missing standard columns: " + ", ".join(missing)) if missing else None


def billing_export(client, table: Optional[str], days: int = 30,
                   runner: Callable = run_query) -> dict:
    """Google's own bill for the project from a Cloud Billing export table (read only)."""
    if not table:
        return _not_connected(
            "No billing export is connected. Set BILLING_EXPORT_TABLE to the Cloud Billing export "
            "table (project.dataset.table) to compare against Google's bill.")
    if not check_billing_table_name(table):
        return {"status": "error",
                "message": "BILLING_EXPORT_TABLE must be a fully qualified table name: project.dataset.table."}
    try:
        problem = export_schema_problem(client.get_table(table).schema)
        if problem:
            return {"status": "error", "message": problem}
        sql = load_sql("pricing_billing_export.sql").format(table=table)
        rows = list(runner(client, sql, {"project": PROJECT, "days": int(days)}).result())
    except Exception as exc:  # noqa: BLE001
        return {"status": "error",
                "message": f"The billing export could not be read ({type(exc).__name__}). "
                           "Check that the table exists and the analytics account can read it."}
    by_service: Dict[str, float] = defaultdict(float)
    credits = 0.0
    analysis_net = analysis_gross = 0.0
    for r in rows:
        cost, cred = _num(r["cost"]), _num(r["credits"])      # credits are negative
        by_service[str(r["service"])] += cost + cred
        credits += cred
        if str(r["service"]) == "BigQuery" and "analysis" in str(r["sku"] or "").lower():
            analysis_net += cost + cred
            analysis_gross += cost
    return {
        "status": "connected",
        "message": f"Cost by service for the last {days} days, net of credits. "
                   "Google's export runs about a day behind.",
        "bigquery_analysis_usd": round(analysis_net, 4),
        "bigquery_analysis_gross_usd": round(analysis_gross, 4),
        "by_service": [{"service": s, "usd": round(v, 4)}
                       for s, v in sorted(by_service.items(), key=lambda kv: -kv[1])],
        "credits_usd": round(credits, 4),
        "free_tier_note": "The first TiB of BigQuery analysis each month is free, so Google bills up to "
                          "$6.25 a month less than the list-price figures logged by JustData.",
    }


class AnthropicError(Exception):
    pass


def _anthropic_pages(path: str, params: List[tuple], key: str, http_get: Callable) -> List[dict]:
    """Every bucket of a paginated Admin API report. Never puts the key in an error."""
    buckets: List[dict] = []
    page = None
    for _ in range(60):
        query = list(params) + ([("page", page)] if page else [])
        resp = http_get(ANTHROPIC_BASE + path, params=query,
                        headers={"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}, timeout=30)
        if getattr(resp, "status_code", 200) != 200:
            raise AnthropicError(f"HTTP {resp.status_code}")
        body = resp.json()
        buckets.extend(body.get("data") or [])
        if not body.get("has_more") or not body.get("next_page"):
            return buckets
        page = body["next_page"]
    raise AnthropicError("too many pages")


def closed_day_window(now: datetime, days: int = 30):
    """(first day, last closed day, starting_at, ending_at) in UTC. Today is partial,
    and the cost report refuses a partial day, so it is left out."""
    today = now.astimezone(timezone.utc).date()
    start = today - timedelta(days=days)
    last = today - timedelta(days=1)
    fmt = "%Y-%m-%dT00:00:00Z"
    return start, last, datetime.combine(start, datetime.min.time()).strftime(fmt), \
        datetime.combine(today, datetime.min.time()).strftime(fmt)


def anthropic_key_ids(raw: Optional[str] = None) -> List[str]:
    """The JustData API key ids to filter Anthropic's usage report to (env, comma separated)."""
    raw = raw if raw is not None else os.environ.get(ANTHROPIC_KEY_IDS_ENV, "")
    return [k.strip() for k in str(raw).split(",") if k.strip()]


def anthropic_admin(logged_by_model: Dict[str, dict], now: datetime,
                    key: Optional[str] = None, http_get: Optional[Callable] = None,
                    days: int = 30, key_ids: Optional[List[str]] = None) -> dict:
    """Compare logged tokens and dollars to Anthropic's usage and cost reports,
    by model, for closed days only. With key_ids, tokens are JustData's own key only;
    the cost report cannot filter by key, so its dollars remain organization-wide."""
    key = key if key is not None else os.environ.get(ANTHROPIC_KEY_ENV)
    key_ids = anthropic_key_ids() if key_ids is None else list(key_ids)
    if not key:
        return _not_connected(
            "No Anthropic Admin API key is connected. Set ANTHROPIC_ADMIN_KEY (Secret Manager secret "
            "anthropic-admin-key) to compare against Anthropic's usage and cost reports.")
    if http_get is None:
        import requests
        http_get = requests.get
    _, _, starting_at, ending_at = closed_day_window(now, days)
    try:
        usage = _anthropic_pages("/v1/organizations/usage_report/messages", [
            ("starting_at", starting_at), ("ending_at", ending_at), ("bucket_width", "1d"),
            ("group_by[]", "model"), ("limit", "31")] + [("api_key_ids[]", k) for k in key_ids],
            key, http_get)
        cost = _anthropic_pages("/v1/organizations/cost_report", [
            ("starting_at", starting_at), ("ending_at", ending_at), ("bucket_width", "1d"),
            ("group_by[]", "description"), ("limit", "31")], key, http_get)
    except Exception as exc:  # noqa: BLE001 - never echo anything that could carry the key
        status = str(exc) if isinstance(exc, AnthropicError) else type(exc).__name__
        return {"status": "error",
                "message": f"Anthropic's reports could not be read ({status}). Check the Admin API key."}

    theirs: Dict[str, dict] = defaultdict(lambda: {"input": 0, "output": 0, "cached": 0, "usd": 0.0})
    for bucket in usage:
        for r in bucket.get("results") or []:
            m = theirs[r.get("model") or "unknown"]
            creation = r.get("cache_creation") or {}
            m["input"] += int(_num(r.get("uncached_input_tokens")))
            m["output"] += int(_num(r.get("output_tokens")))
            m["cached"] += int(_num(r.get("cache_read_input_tokens"))) + \
                sum(int(_num(v)) for v in creation.values()) if isinstance(creation, dict) else \
                int(_num(r.get("cache_read_input_tokens")))
    for bucket in cost:
        for r in bucket.get("results") or []:
            # amount is a decimal string in cents
            theirs[r.get("model") or "unknown"]["usd"] += _num(r.get("amount")) / 100

    by_model = []
    tot = {"input_tokens": 0, "output_tokens": 0, "usd": 0.0}
    for model in sorted(logged_by_model):
        mine, other = logged_by_model[model], theirs.get(model, {"input": 0, "output": 0, "cached": 0, "usd": 0.0})
        by_model.append({
            "model": model,
            "logged_input_tokens": mine["input_tokens"], "logged_output_tokens": mine["output_tokens"],
            "logged_usd": round(mine["usd"], 4),
            "anthropic_input_tokens": other["input"], "anthropic_output_tokens": other["output"],
            "anthropic_cached_input_tokens": other["cached"],
            "anthropic_usd": round(other["usd"], 4),
            "usd_difference": round(other["usd"] - mine["usd"], 4),
            "usd_difference_share": round((other["usd"] - mine["usd"]) / mine["usd"], 4) if mine["usd"] else None,
        })
        tot["input_tokens"] += other["input"]
        tot["output_tokens"] += other["output"]
        tot["usd"] += other["usd"]
    message = "Anthropic's usage and cost reports for the same closed days, for the models JustData logged."
    if key_ids:
        message = ("Tokens are Anthropic's usage report for JustData's own API key. Dollars are Anthropic's cost "
                   "report for the whole organization, which cannot be split by key, so they are shown but not judged.")
    return {"status": "connected", "message": message,
            "key_filtered": bool(key_ids), "usd_scope": "organization" if key_ids else "all_usage",
            "input_tokens": tot["input_tokens"], "output_tokens": tot["output_tokens"],
            "usd": round(tot["usd"], 4), "by_model": by_model}


def logged_ai_by_model(ai_rows: List[dict], first: date, last: date) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for a in ai_rows:
        if first <= _row_day(a) <= last:
            m = out.setdefault(a["model"], {"input_tokens": 0, "output_tokens": 0, "usd": 0.0})
            m["input_tokens"] += int(_num(a["input_tokens"]))
            m["output_tokens"] += int(_num(a["output_tokens"]))
            m["usd"] += _num(a["cost_usd"])
    return out


def build_reconciliation(runs: List[dict], ai_rows: List[dict], jobs: Optional[dict], now: datetime,
                         billing: dict, anthropic: Callable[[Dict[str, dict]], dict]) -> dict:
    cutoff = now - timedelta(days=30)
    logged_bq = sum(r["bq_usd"] for r in runs if r["measured"] and r["_dt"] >= cutoff)
    jobs_usd = (_num((jobs or {}).get("billed")) / _BYTES_PER_TIB) * BQ_USD_PER_TIB
    unattributed = max(jobs_usd - logged_bq, 0.0)
    first, last, _, _ = closed_day_window(now, 30)
    by_model = logged_ai_by_model(ai_rows, first, last)
    total = {"input_tokens": sum(m["input_tokens"] for m in by_model.values()),
             "output_tokens": sum(m["output_tokens"] for m in by_model.values()),
             "usd": round(sum(m["usd"] for m in by_model.values()), 4)}
    return {
        "bigquery": {
            "window_days": 30,
            "logged_usd": round(logged_bq, 4),
            "jobs_list_usd": round(jobs_usd, 4),
            "unattributed_usd": round(unattributed, 4),
            "unattributed_share": round(unattributed / jobs_usd, 4) if jobs_usd else 0.0,
            "billing_export": billing,
        },
        "anthropic": {"logged": total, "admin_api": anthropic(by_model)},
    }


# ---------------------------------------------------------------- the whole payload

def build_notes(runs: List[dict], recon: dict, logged_models: Iterable[str]) -> List[str]:
    notes = [
        "An original run is a report built new. Cache hits and failed runs are left out.",
        ESTIMATED_NOTE,
        "The headline figures are complete reports: for LendSight, BizSight and BranchSight, original "
        "runs with AI narratives (AI cost above zero). DataExplorer, BranchMapper and MergerMeter have no "
        "AI narratives in the run, so every original run counts. The all-runs figures, which include runs "
        "without AI (AI switched off or narratives that did not finish), are shown separately.",
        "BigQuery cost is bytes billed at $6.25 per TiB, the list price. The first TiB each month is "
        "free at the account level, so Google bills less than these figures.",
        "AI cost by model and narrative section comes from the per-call log. It does not record the "
        "environment, so it covers production and testing together. Duplicate rows written before "
        "December 12, 2026 are removed by counting distinct calls.",
        "BranchMapper logs one run for each county or bank a user loads on the map. MergerMeter's AI "
        "summary is added to its run when a user asks for it.",
    ]
    bq = recon["bigquery"]
    if bq["jobs_list_usd"]:
        notes.append(
            f"BigQuery jobs in the last 30 days cost ${bq['jobs_list_usd']:,.2f} at list price. "
            f"${bq['logged_usd']:,.2f} is tied to a report run. The rest ({bq['unattributed_share']:.0%}) "
            "is lookups, logging, analytics queries and runs before metering began.")
    unverified = sorted(set(logged_models) - VERIFIED_MODELS)
    if unverified:
        notes.append("These model prices are not yet checked against Anthropic's cost report: "
                     + ", ".join(unverified) + ".")
    adm = recon["anthropic"]["admin_api"]
    if adm["status"] == "not_connected":
        notes.append("Anthropic is not connected, so logged AI cost is not checked against Anthropic's bill.")
    else:
        notes.append("Anthropic's cost report accepts whole closed days only, so the comparison stops at "
                     "yesterday's midnight UTC. JustData has its own Anthropic key (the service account key "
                     "\"justdata-app (testing and production)\"), but the other keys in the same organization "
                     "(CRA extraction, the codebot VM and others) share the cost report, which cannot be split "
                     "by key. Set ANTHROPIC_API_KEY_IDS to JustData's key id to compare tokens for that key "
                     "alone; until it is set, a difference can come from another key's use of the same model.")
    if recon["bigquery"]["billing_export"]["status"] == "not_connected":
        notes.append("Google billing is not connected, so BigQuery cost is not checked against Google's bill.")
    return notes


def build_pricing(usage_rows: List[dict], ai_rows: List[dict], jobs: Optional[dict], env: str,
                  now: Optional[datetime] = None, billing: Optional[dict] = None,
                  anthropic: Optional[Callable[[Dict[str, dict]], dict]] = None,
                  env_of_row: Optional[Callable[[dict], str]] = None) -> dict:
    """The page's data. usage_rows: usage_log rows (each with an "env" key naming its
    dataset's environment), ai_rows: deduplicated per-call rows grouped by day, model,
    app and report type, jobs: {"billed": bytes} from JOBS_BY_PROJECT."""
    from justdata.shared.analysis.ai_provider import AI_PRICING
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    runs_all = [r for r in (normalize_run(row, row.get("env") or env) for row in usage_rows) if r]
    cutoff90 = now - timedelta(days=90)
    runs_all = [r for r in runs_all if r["_dt"] >= cutoff90 and r["app"] in APPS]
    originals = original_runs(runs_all)
    billing = billing if billing is not None else _not_connected(
        "No billing export is connected. Set BILLING_EXPORT_TABLE to the Cloud Billing export table.")
    anthropic = anthropic or (lambda by_model: anthropic_admin(by_model, now))
    recon = build_reconciliation(runs_all, ai_rows, jobs, now, billing, anthropic)

    logged_models = sorted({a["model"] for a in ai_rows})
    newest = sorted(originals, key=lambda r: r["_dt"], reverse=True)
    measured = [r for r in newest if r["measured"]]
    public = lambda r: {k: v for k, v in r.items() if not k.startswith("_")}   # noqa: E731
    return {
        "generated_at": now.isoformat(),
        "env": env,
        "windows": WINDOWS,
        "apps": APPS,
        "apps_with_ai": APPS_WITH_AI,
        "labels": LABELS,
        "summary": build_summary(originals, now),
        "detail": build_detail(originals, ai_rows, now),
        "dataexplorer_sizes": build_dataexplorer_sizes(originals),
        "runs": [public(r) for r in newest[:500]],
        "top_runs": [public(r) for r in sorted(measured, key=lambda r: -r["total_usd"])[:10]],
        "assumptions": {
            "bq_usd_per_tib": BQ_USD_PER_TIB,
            "bq_note": "BigQuery cost is bytes billed at the on-demand list price. The first TiB per "
                       "month is free and is ignored: figures are list price.",
            "ai_pricing": {m: {"input": p["input"], "output": p["output"]} for m, p in AI_PRICING.items()},
            "pricing_as_of": PRICING_AS_OF,
            "pricing_note": PRICING_NOTE,
            "verify": sorted(set(logged_models) - VERIFIED_MODELS),
            "estimated_note": ESTIMATED_NOTE,
        },
        "reconciliation": recon,
        "notes": build_notes(runs_all, recon, logged_models),
    }


# ---------------------------------------------------------------- BigQuery loading and cache

def clean_env(value: Optional[str]) -> str:
    value = (value or "all").strip().lower()
    return value if value in ENVS else "all"


def load_usage_rows(client, env: str, days: int = 90, runner: Callable = run_query) -> List[dict]:
    rows: List[dict] = []
    for name in (list(DATASETS) if env == "all" else [env]):
        sql = load_sql("pricing_usage_runs.sql").format(dataset=DATASETS[name])
        for r in runner(client, sql, {"days": int(days), "apps": APPS}).result():
            rows.append({**dict(r.items()), "env": name})
    return rows


def load_ai_rows(client, days: int = 90, runner: Callable = run_query) -> List[dict]:
    return [dict(r.items()) for r in runner(client, load_sql("pricing_ai_calls.sql"), {"days": int(days)}).result()]


def load_jobs_total(client, env: str, days: int = 30, runner: Callable = run_query) -> dict:
    sql = load_sql("pricing_jobs_total.sql").format(project=PROJECT, region=REGION)
    rows = list(runner(client, sql, {"days": int(days), "env": env}).result())
    return dict(rows[0].items()) if rows else {"billed": 0, "labeled_billed": 0, "jobs": 0}


def _cached(key: str):
    hit = _client_module._cache.get(key)
    if hit and datetime.utcnow() - hit[1] < timedelta(seconds=CACHE_TTL_SECONDS):
        return hit[0]
    return None


def get_pricing(env: str = "all", skip_cache: bool = False) -> Dict[str, Any]:
    """The Pricing tab's data, cached for five minutes."""
    env = clean_env(env)
    key = _client_module._cache_key("get_pricing", env=env)
    if not skip_cache:
        hit = _cached(key)
        if hit is not None:
            return hit
    client = get_bigquery_client()
    usage = load_usage_rows(client, env)
    ai = load_ai_rows(client)
    try:
        jobs = load_jobs_total(client, env)
    except Exception as exc:  # noqa: BLE001 - the JOBS view is a check, not the figures
        print(f"[PRICING] JOBS_BY_PROJECT failed: {type(exc).__name__}")
        jobs = None
    billing = billing_export(client, os.environ.get(BILLING_TABLE_ENV))
    data = build_pricing(usage, ai, jobs, env, billing=billing)
    _client_module._set_cached(key, data)
    return data
