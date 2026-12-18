"""The cost audit: is the cost each run logged the cost BigQuery and Anthropic billed?

The Pricing tab shows what runs cost and checks the totals. This module checks run
by run, and against a budget, so a metering defect (a thread whose queries carry no
label, a run killed before its cost was read) shows up by name instead of as a vague
"unattributed" share.

Three checks, each built from plain rows so they are tested without BigQuery:

  run_audit      each logged run's bytes billed against what INFORMATION_SCHEMA says the
                 jobs labelled with that run's id billed. They should match.
  dark_spend     BigQuery spend carrying no app label, by day and service account.
  ai_variance    logged AI tokens and dollars against Anthropic's reports, flagged when
                 the difference passes a tolerance.
  budget_status  each app's mean, 95th percentile and highest run against a per-run budget.

Reads only cost columns of usage_log. It never selects who ran a report.
"""
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

from justdata.apps.analytics.bq.client import get_bigquery_client, run_query
from justdata.apps.analytics.bq import client as _client_module
from justdata.apps.analytics.sql_loader import load_sql
from justdata.shared.utils.query_context import BQ_USD_PER_TIB

PROJECT = "justdata-ncrc"
REGION = "region-us"
_BYTES_PER_TIB = 1024 ** 4

# A run matches when logged and billed bytes agree within this share of the larger of the two,
# or within MATCH_FLOOR_BYTES (rounding and tiny queries). Tight on purpose: the two are
# the same jobs counted two ways, so any real gap is a metering problem. The query counts
# (logged_jobs against billed_jobs) are shown beside every gap, because the floor can hide
# a few small missing jobs.
MATCH_TOLERANCE = 0.02
MATCH_FLOOR_BYTES = 50 * 1024 ** 2
# INFORMATION_SCHEMA lags a little; a run younger than this is not judged yet.
SETTLE_MINUTES = 20
AI_TOLERANCE = 0.02
CACHE_TTL_SECONDS = 600

# Per-run budget in US dollars, by app, set by the research director. Empty until set:
# the page then shows each app's actual figures and "no budget set". Example:
#   COST_BUDGETS_USD = {"lendsight": 1.00, "dataexplorer": 2.50}
COST_BUDGETS_USD: Dict[str, float] = {}


def _num(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _dt(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            d = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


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


def run_label(job_id: Any) -> str:
    """The BigQuery label value for a run id (query_context._label)."""
    return re.sub(r"[^a-z0-9_-]", "_", str(job_id).lower())[:63]


def usd(nbytes: float) -> float:
    return nbytes / _BYTES_PER_TIB * BQ_USD_PER_TIB


def percentile(values: List[float], q: float) -> float:
    xs = sorted(values)
    if not xs:
        return 0.0
    pos = (len(xs) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


# ------------------------------------------------------------ per-run BigQuery check

def run_audit(usage_rows: Iterable[dict], job_rows: Iterable[dict], now: Optional[datetime] = None,
              tolerance: float = MATCH_TOLERANCE, floor_bytes: int = MATCH_FLOOR_BYTES) -> dict:
    """Compare each logged run's bytes billed to what its labelled jobs billed."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    # A run id is a UUID, so (environment, run label) identifies a run. The app label is not part
    # of the key: a run that labelled its jobs under another app name would otherwise look unmetered.
    billed_by_run: Dict[tuple, dict] = {}
    for j in job_rows:
        if not j.get("run_label"):
            continue
        k = (str(j.get("label_env") or "unlabeled"), str(j["run_label"]))
        if k in billed_by_run:      # the same run under two app labels: add them, never overwrite
            billed_by_run[k] = {**billed_by_run[k], "jobs": _num(billed_by_run[k]["jobs"]) + _num(j.get("jobs")),
                                "billed": _num(billed_by_run[k]["billed"]) + _num(j.get("billed"))}
        else:
            billed_by_run[k] = j
    rows: List[dict] = []
    for u in usage_rows:
        params = _params(u.get("parameters"))
        measured = params.get("measured") if isinstance(params.get("measured"), dict) else None
        ts = _dt(u.get("timestamp"))
        if ts is None:
            continue
        app = str(u.get("app_name") or "").lower()
        label = run_label(u.get("job_id"))
        theirs = billed_by_run.get((str(u.get("env") or ""), label))
        logged = int(_num((measured or {}).get("bytes_billed")))
        billed = int(_num((theirs or {}).get("billed")))
        if measured is None:
            status = "not_metered"
        elif now - ts < timedelta(minutes=SETTLE_MINUTES):
            status = "too_new"
        elif theirs is None:
            # No labelled job at all. Nothing logged either means no query ran under this run's
            # label, which is a finding of its own (a thread that lost the label, or a run that
            # failed before its first query), not a match.
            status = "no_queries" if logged == 0 else "no_jobs_found"
        else:
            gap = billed - logged
            ok = abs(gap) <= max(tolerance * max(billed, logged), floor_bytes)
            status = "match" if ok else ("under_logged" if gap > 0 else "over_logged")
            if status == "match" and int(_num((measured or {}).get("unsettled_queries"))) > 0:
                # The bytes agree, but queries were still running when the run was logged, so the
                # logged figure is a floor. Never report that as a plain match.
                status = "unsettled"
        rows.append({
            "app": app, "timestamp": ts.isoformat(), "run": label, "status": status,
            "failed": bool(u.get("error_message")),
            "logged_bytes": logged, "billed_bytes": billed,
            "logged_jobs": int(_num((measured or {}).get("queries"))),
            "billed_jobs": int(_num((theirs or {}).get("jobs"))),
            "unsettled_jobs": int(_num((measured or {}).get("unsettled_queries"))),
            "gap_usd": round(usd(billed - logged), 6),
            "logged_usd": round(usd(logged), 6), "billed_usd": round(usd(billed), 6),
        })
    judged = [r for r in rows if r["status"] not in ("not_metered", "too_new", "no_queries")]
    by_app: Dict[str, dict] = {}

    def entry(app):
        return by_app.setdefault(app, {"runs": 0, "matched": 0, "under_logged": 0, "over_logged": 0,
                                       "no_jobs_found": 0, "unsettled": 0, "no_queries": 0,
                                       "logged_bytes": 0, "billed_bytes": 0, "failed_runs": 0})
    for r in rows:
        if r["status"] == "no_queries":      # a run with no labelled query at all: count it, never let it pass as a match
            entry(r["app"])["no_queries"] += 1
    for r in judged:
        a = entry(r["app"])
        a["runs"] += 1
        if r["unsettled_jobs"] > 0 and r["status"] != "unsettled":
            a["unsettled"] += 1               # a gap run that also had unfinished queries: count both facts
        if r["status"] == "match":
            a["matched"] += 1
        else:
            a[r["status"]] += 1
        a["failed_runs"] += 1 if r["failed"] else 0
        a["logged_bytes"] += r["logged_bytes"]
        a["billed_bytes"] += r["billed_bytes"]
    for app, a in by_app.items():
        a["match_share"] = round(a["matched"] / a["runs"], 4) if a["runs"] else None
        a["billed_to_logged"] = round(a["billed_bytes"] / a["logged_bytes"], 3) if a["logged_bytes"] else None
        a["gap_usd"] = round(usd(a["billed_bytes"] - a["logged_bytes"]), 4)
        all_runs = a["runs"] + a["no_queries"]
        a["no_queries_share"] = round(a["no_queries"] / all_runs, 4) if all_runs else None
        # Flagged when runs do not match, or when too many runs show no labelled query at all
        # (a thread that lost its label looks exactly like that).
        a["unsettled_share"] = round(a["unsettled"] / a["runs"], 4) if a["runs"] else None
        a["flag"] = bool((a["match_share"] is not None and a["match_share"] < 0.95)
                         or (a["no_queries_share"] or 0) > 0.05
                         or (a["unsettled_share"] or 0) > 0.05)
    worst = sorted((r for r in judged if r["status"] != "match"), key=lambda r: -abs(r["gap_usd"]))[:25]
    return {
        "tolerance": tolerance, "settle_minutes": SETTLE_MINUTES,
        "runs_checked": len(judged),
        "runs_not_yet_judged": sum(1 for r in rows if r["status"] == "too_new"),
        "unmetered_runs": sum(1 for r in rows if r["status"] == "not_metered"),
        "runs_with_no_queries": sum(1 for r in rows if r["status"] == "no_queries"),
        "by_app": by_app, "worst": worst,
        "message": ("Each run's logged bytes against the bytes BigQuery billed for the jobs labelled with that run. "
                    "They are the same jobs counted two ways, so a mismatch means queries the app ran but did not "
                    "meter, or queries still running when the run was logged."),
    }


def dark_spend(unlabeled_rows: Iterable[dict], logged_usd: float = 0.0) -> dict:
    """Spend by queries with no app label, by day and account."""
    days: Dict[str, dict] = {}
    accounts: Dict[str, float] = defaultdict(float)
    total = 0.0
    for r in unlabeled_rows:
        cost = usd(_num(r.get("billed")))
        total += cost
        accounts[str(r.get("account") or "unknown")] += cost
        d = days.setdefault(str(r.get("day")), {"day": str(r.get("day")), "usd": 0.0, "jobs": 0})
        d["usd"] += cost
        d["jobs"] += int(_num(r.get("jobs")))
    return {
        "unlabeled_usd": round(total, 4),
        "by_account": [{"account": a, "usd": round(v, 4)} for a, v in sorted(accounts.items(), key=lambda kv: -kv[1])],
        "by_day": [{**d, "usd": round(d["usd"], 4)} for d in sorted(days.values(), key=lambda d: d["day"], reverse=True)],
        "message": "BigQuery spend with no app label at list price. A report app showing up here is running "
                   "queries its cost meter cannot see.",
    }


# ------------------------------------------------------------ Anthropic variance

def ai_variance(admin_api: dict, tolerance: float = AI_TOLERANCE) -> dict:
    """Flag models whose logged AI dollars differ from Anthropic's by more than the tolerance."""
    if not admin_api or admin_api.get("status") != "connected":
        return {"status": (admin_api or {}).get("status", "not_connected"), "flags": [],
                "message": (admin_api or {}).get("message", "Anthropic is not connected.")}
    flags = []
    for m in admin_api.get("by_model", []):
        share = m.get("usd_difference_share")
        if admin_api.get("usd_scope") == "organization":
            share = None          # dollars are organization-wide when tokens are filtered to one key
        # Input and output tokens are priced differently, so each is compared on its own. The
        # denominator is the larger side, so Anthropic billing tokens nothing logged is flagged.
        def gap(theirs, mine):
            top = max(theirs, mine)
            return abs(theirs - mine) / top if top else 0.0
        token_share = max(gap(m["anthropic_input_tokens"], m["logged_input_tokens"]),
                          gap(m["anthropic_output_tokens"], m["logged_output_tokens"]))
        if admin_api.get("usd_scope") != "organization" and m.get("usd_difference_share") is None \
                and m.get("usd_difference"):
            share = 1.0           # Anthropic billed dollars where nothing was logged
        if (share is not None and abs(share) > tolerance) or token_share > tolerance:
            flags.append({"model": m["model"], "usd_difference": m["usd_difference"],
                          "usd_difference_share": share, "token_difference_share": round(token_share, 4)})
    dollars_judged = admin_api.get("usd_scope") != "organization"
    return {"status": "connected", "tolerance": tolerance, "flags": flags, "window_days": 30,
            "dollars_judged": dollars_judged, "message": admin_api.get("message"),
            "models_checked": len(admin_api.get("by_model", []))}


# ------------------------------------------------------------ budget versus actual

def budget_status(runs: Iterable[dict], budgets: Optional[Dict[str, float]] = None) -> dict:
    """Per app: how many completed runs, their mean, 95th percentile and highest cost,
    against the app's per-run budget. runs: usage rows (cost columns and error_message)."""
    budgets = COST_BUDGETS_USD if budgets is None else budgets
    by_app: Dict[str, List[float]] = defaultdict(list)
    failed: Dict[str, int] = defaultdict(int)
    for u in runs:
        app = str(u.get("app_name") or "").lower()
        total = _num(u.get("total_cost_usd")) or (_num(u.get("bigquery_cost_usd")) + _num(u.get("ai_cost_usd")))
        error = u.get("error_message")
        if error and error != "no_data":      # a lender with no lending there is an answer, not a failure
            failed[app] += 1
        elif error:
            continue
        elif not u.get("cache_hit") and (total > 0 or isinstance(_params(u.get("parameters")).get("measured"), dict)):
            by_app[app].append(total)         # a measured run that cost nothing still counts
    out = {}
    for app in sorted(set(by_app) | set(failed) | set(budgets)):
        xs = by_app.get(app, [])
        budget = budgets.get(app)
        over = [x for x in xs if budget is not None and x > budget]
        out[app] = {
            "runs": len(xs), "failed_runs": failed.get(app, 0),
            "mean_usd": round(sum(xs) / len(xs), 4) if xs else None,
            "p95_usd": round(percentile(xs, 0.95), 4) if xs else None,
            "highest_usd": round(max(xs), 4) if xs else None,
            "budget_usd": budget,
            "runs_over_budget": len(over),
            "status": ("no_budget_set" if budget is None else
                       "over_budget" if over else "within_budget"),
        }
    return out


# ------------------------------------------------------------ loading

def _cached(key: str):
    hit = _client_module._cache.get(key)
    if hit and datetime.utcnow() - hit[1] < timedelta(seconds=CACHE_TTL_SECONDS):
        return hit[0]
    return None


def get_cost_audit(env: str = "all", days: int = 14, skip_cache: bool = False,
                   runner: Callable = run_query, client=None) -> Dict[str, Any]:
    """The audit's data for the Pricing tab. Cached for ten minutes."""
    from justdata.apps.analytics.bq.queries import pricing
    env = pricing.clean_env(env)
    days = max(1, min(int(days), 30))
    key = _client_module._cache_key("get_cost_audit", env=env, days=days)
    if not skip_cache:
        hit = _cached(key)
        if hit is not None:
            return hit
    client = client or get_bigquery_client()
    usage_rows: List[dict] = []
    for name in (list(pricing.DATASETS) if env == "all" else [env]):
        sql = load_sql("cost_audit_usage_runs.sql").format(dataset=pricing.DATASETS[name])
        usage_rows += [{**dict(r.items()), "env": name} for r in runner(client, sql, {"days": days}).result()]
    fmt = {"project": PROJECT, "region": REGION}
    jobs = [dict(r.items()) for r in runner(client, load_sql("cost_audit_run_jobs.sql").format(**fmt),
                                            {"days": days + 1, "env": env}).result()]
    unlabeled = [dict(r.items()) for r in runner(client, load_sql("cost_audit_unlabeled.sql").format(**fmt),
                                                 {"days": days, "env": env}).result()]
    now = datetime.now(timezone.utc)
    try:    # the Pricing tab's own Anthropic comparison (cached there), judged against a tolerance
        admin = pricing.get_pricing(env=env)["reconciliation"]["anthropic"]["admin_api"]
    except Exception:  # noqa: BLE001 - the AI check is one panel; the BigQuery checks still stand
        admin = {"status": "error", "message": "The Anthropic comparison could not be read."}
    data = {
        "generated_at": now.isoformat(), "env": env, "days": days,
        "runs": run_audit(usage_rows, jobs, now),
        "dark_spend": dark_spend(unlabeled),
        "budget": budget_status(usage_rows),
        "ai": ai_variance(admin),
    }
    _client_module._set_cached(key, data)
    return data
