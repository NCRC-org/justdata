"""Tester Monitor: who pulls which county in which Sight app, and what is stored.

The admin landing page of Analytics (Jay, 2026-12-01). It reads the deploy's
own logs only: on the testing site `cache_testing.usage_log`,
`cache_testing.analysis_cache` and `cache_testing.signin_refusals`; elsewhere
the `cache` dataset. Production and staging activity never reaches the testing
page and the other way round. Counts start at `DEFAULT_SINCE` unless the page
asks for another date; nothing is deleted.

The logic below takes plain rows, so it is tested without BigQuery
(tests/apps/analytics/test_monitor.py). `load_monitor()` runs the queries.
"""
import csv
import json
import os
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from statistics import median
from typing import Dict, Iterable, List, Optional, Tuple

from justdata.shared.utils.analysis_cache import REPORT_REVISIONS

SIGHT_APPS = ("lendsight", "bizsight", "branchsight")
APP_LABELS = {"lendsight": "LendSight", "bizsight": "BizSight", "branchsight": "BranchSight"}
# Counting starts the day external testing opened (Jay, 2026-12-01).
DEFAULT_SINCE = date(2026, 12, 1)

# Who filter: any combination of the three (Jay, 2026-12-01). On the testing
# site every non-staff role that can sign in is a tester.
ROLE_GROUPS = {
    "testers": ("tester", "member", "member_premium", "non_member_org", "public_registered"),
    "staff": ("staff", "senior_executive"),
    "admins": ("admin",),
}
DEFAULT_GROUPS = ("testers", "staff")
GROUP_LABELS = {"testers": "Early access user", "staff": "Staff", "admins": "Admin"}

# Each report run now logs what it measurably cost: BigQuery bytes billed at the
# on-demand price, plus AI tokens (shared/utils/query_context.py). Before that,
# the apps logged flat guesses ($2.00 BigQuery and $0.30 AI per build, $3.00 and
# $0.50 for MergerMeter), and BranchSight logged nothing. Those rows are not
# costs, so they are left out of the cost table and counted as estimates.
# #297 was merged at 2026-12-02 00:12 UTC and its testing deploy finished soon
# after. Anything logged between the merge and the deploy still carries the
# placeholder pair, which the check below catches.
MEASURED_COSTS_FROM = datetime(2026, 12, 2, 0, 30, tzinfo=timezone.utc)
_PLACEHOLDER_COSTS = {(2.0, 0.3), (3.0, 0.5)}


def is_estimate(row: dict) -> bool:
    """True for a request logged before costs were measured."""
    ts = row.get("timestamp")
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts < MEASURED_COSTS_FROM:
            return True
    pair = (round(row.get("bigquery_cost_usd") or 0.0, 6), round(row.get("ai_cost_usd") or 0.0, 6))
    return pair in _PLACEHOLDER_COSTS

_STATES = {
    "01": ("AL", "Alabama"), "02": ("AK", "Alaska"), "04": ("AZ", "Arizona"), "05": ("AR", "Arkansas"),
    "06": ("CA", "California"), "08": ("CO", "Colorado"), "09": ("CT", "Connecticut"), "10": ("DE", "Delaware"),
    "11": ("DC", "District of Columbia"), "12": ("FL", "Florida"), "13": ("GA", "Georgia"), "15": ("HI", "Hawaii"),
    "16": ("ID", "Idaho"), "17": ("IL", "Illinois"), "18": ("IN", "Indiana"), "19": ("IA", "Iowa"),
    "20": ("KS", "Kansas"), "21": ("KY", "Kentucky"), "22": ("LA", "Louisiana"), "23": ("ME", "Maine"),
    "24": ("MD", "Maryland"), "25": ("MA", "Massachusetts"), "26": ("MI", "Michigan"), "27": ("MN", "Minnesota"),
    "28": ("MS", "Mississippi"), "29": ("MO", "Missouri"), "30": ("MT", "Montana"), "31": ("NE", "Nebraska"),
    "32": ("NV", "Nevada"), "33": ("NH", "New Hampshire"), "34": ("NJ", "New Jersey"), "35": ("NM", "New Mexico"),
    "36": ("NY", "New York"), "37": ("NC", "North Carolina"), "38": ("ND", "North Dakota"), "39": ("OH", "Ohio"),
    "40": ("OK", "Oklahoma"), "41": ("OR", "Oregon"), "42": ("PA", "Pennsylvania"), "44": ("RI", "Rhode Island"),
    "45": ("SC", "South Carolina"), "46": ("SD", "South Dakota"), "47": ("TN", "Tennessee"), "48": ("TX", "Texas"),
    "49": ("UT", "Utah"), "50": ("VT", "Vermont"), "51": ("VA", "Virginia"), "53": ("WA", "Washington"),
    "54": ("WV", "West Virginia"), "55": ("WI", "Wisconsin"), "56": ("WY", "Wyoming"), "72": ("PR", "Puerto Rico"),
}
_ABBR_BY_NAME = {name.lower(): abbr for abbr, name in _STATES.values()}
_ABBR_BY_FIPS = {fips: abbr for fips, (abbr, _) in _STATES.items()}
_ABBRS = {abbr for abbr, _ in _STATES.values()}

_COUNTY_CSV = os.path.join(os.path.dirname(__file__), "demo_data", "county_centroids_2024.csv")
_counties: Optional[Dict[str, Dict[str, str]]] = None


def _county_index() -> Dict[str, Dict[str, str]]:
    """{'by_name': {'richmond city|va': '51760'}, 'by_fips': {'51760': 'Richmond city, VA'}} from the
    Census gazetteer file in the repo (no BigQuery call)."""
    global _counties
    if _counties is None:
        by_name, by_fips = {}, {}
        with open(_COUNTY_CSV, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                fips = row["county_fips"].zfill(5)
                by_name[f"{row['county_name_normalized'].lower()}|{row['state_code'].lower()}"] = fips
                by_fips[fips] = f"{row['county_name']}, {row['state_code']}"
        _counties = {"by_name": by_name, "by_fips": by_fips}
    return _counties


def _state_abbr(value) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    if s.isdigit():
        return _ABBR_BY_FIPS.get(s.zfill(2))
    if s.upper() in _ABBRS:
        return s.upper()
    return _ABBR_BY_NAME.get(s.lower())


def _from_name(name: str, state_hint=None) -> Tuple[str, Optional[str]]:
    """A county written as 'Richmond city, Virginia' (or a bare name plus a state hint)."""
    name = str(name).strip()
    county, _, state = name.rpartition(",")
    if not county:
        county, state = name, state_hint
    abbr = _state_abbr(state) or _state_abbr(state_hint)
    index = _county_index()
    fips = index["by_name"].get(f"{county.strip().lower()}|{(abbr or '').lower()}")
    if fips:
        return index["by_fips"][fips], fips
    return (f"{county.strip()}, {abbr}" if abbr else name), None


def counties_of(app: str, params) -> List[Tuple[str, Optional[str]]]:
    """[(label, fips)] for one request's parameters, whichever shape the app logs.

    BizSight logs county_data.geoid5 (its cache key, a bare geoid5); LendSight a 'County, State' string plus a
    state FIPS; BranchSight a list of names plus a state name.
    """
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            return []
    if not isinstance(params, dict):
        return []
    data = params.get("county_data")
    if isinstance(data, dict) and data.get("geoid5"):
        fips = str(data["geoid5"]).zfill(5)
        label = _county_index()["by_fips"].get(fips) or data.get("name") or fips
        return [(label, fips)]
    if params.get("geoid5"):   # BizSight's cache key holds the county as a bare geoid5
        fips = str(params["geoid5"]).zfill(5)
        return [(_county_index()["by_fips"].get(fips) or fips, fips)]
    counties = params.get("counties")
    if counties is None:
        return []
    if isinstance(counties, str):
        counties = [c for c in counties.split(";") if c.strip()]
    return [_from_name(c, params.get("state_code")) for c in counties]


def years_of(params) -> str:
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            return ""
    if not isinstance(params, dict):
        return ""
    years = params.get("years")
    if isinstance(years, str):
        years = [y for y in years.split(",") if y.strip()]
    try:
        ys = sorted(int(y) for y in years or [])
    except (TypeError, ValueError):
        return ""
    if not ys:
        return ""
    return str(ys[0]) if len(ys) == 1 else f"{ys[0]}–{ys[-1]}"


def group_of(user_type: str) -> Optional[str]:
    for group, roles in ROLE_GROUPS.items():
        if user_type in roles:
            return group
    return None


def user_types_for(groups: Iterable[str]) -> List[str]:
    return [role for g in groups if g in ROLE_GROUPS for role in ROLE_GROUPS[g]]


def _money(v: float) -> str:
    return f"${v:,.2f}"


def _seconds(ms) -> str:
    if ms is None:
        return "—"
    s = ms / 1000
    return f"{s:.1f} s" if s < 10 else f"{s:.0f} s"


def _when(ts: datetime) -> str:
    """'Dec. 1, 3:12 pm' in ET (AP style)."""
    if ts is None:
        return "—"
    try:
        from zoneinfo import ZoneInfo
        et = ts.astimezone(ZoneInfo("America/New_York"))
    except Exception:  # pragma: no cover - zoneinfo missing
        et = ts
    months = {1: "Jan.", 2: "Feb.", 3: "March", 4: "April", 5: "May", 6: "June", 7: "July",
              8: "Aug.", 9: "Sept.", 10: "Oct.", 11: "Nov.", 12: "Dec."}
    hour = et.hour % 12 or 12
    ampm = "am" if et.hour < 12 else "pm"
    return f"{months[et.month]} {et.day}, {hour}:{et.minute:02d} {ampm}"


def cache_row(row: dict, built_by: Dict[str, str]) -> Optional[dict]:
    """One stored report as the page shows it, or None if it is not a Sight app's."""
    app = row.get("app_name")
    if app not in SIGHT_APPS:
        return None
    params = row.get("parameters")
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            params = {}
    params = params or {}
    current = REPORT_REVISIONS.get(app)
    revision = params.get("revision")
    is_stale = current is not None and revision is not None and int(revision) < current
    return {
        "app": APP_LABELS[app], "county": "; ".join(label for label, _ in counties_of(app, params)) or "—",
        "years": years_of(params) or "—", "built": _when(row.get("created_at")),
        "by": built_by.get(row.get("cache_key")) or GROUP_LABELS.get(group_of(row.get("created_by_user_type") or ""), "—"),
        "opens": row.get("access_count") or 0, "last": _when(row.get("last_accessed")),
        "stale": is_stale,
        "state": "Old version, rebuilds on next request" if is_stale else "Current",
        "state_class": "is-stale" if is_stale else "is-current",
    }


RECENT_LIMIT = 10
_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


def summarize(usage: List[dict], cache: List[dict], refusals: int, built_by: Dict[str, str],
              stored: Optional[dict] = None) -> dict:
    """Everything the page shows, from plain rows.

    usage rows: timestamp, user_email, user_type, app_name, parameters (dict or
    JSON), cache_hit, response_time_ms, bigquery_cost_usd, ai_cost_usd,
    error_message, cache_key. cache rows: cache_key, app_name, parameters,
    created_at, created_by_user_type, last_accessed, access_count, expires_at.
    built_by: cache_key -> email of the request that built it. stored: the
    counts for the whole cache (stored_reports.summarize_stored); `cache` is
    only the newest few rows. Without it the counts come from `cache` itself.
    """
    feed, people, counties = [], {}, {}
    by_app = {a: {"built": 0, "cached": 0, "failed": 0, "bq": 0.0, "ai": 0.0, "ms": [],
                  "measured_built": 0, "estimated": 0} for a in SIGHT_APPS}
    failures = []
    for row in usage:
        app = row.get("app_name")
        if app not in SIGHT_APPS:
            continue
        params = row.get("parameters")
        places = counties_of(app, params)
        failed = bool(row.get("error_message"))
        hit = bool(row.get("cache_hit"))
        result = "Failed" if failed else ("From cache" if hit else "Built new")
        email = row.get("user_email") or "(no email)"
        group = group_of(row.get("user_type") or "")
        stats = by_app[app]
        if failed:
            stats["failed"] += 1
            failures.append(row)
        elif hit:
            stats["cached"] += 1
        else:
            stats["built"] += 1
        if is_estimate(row):
            if not hit and not failed:
                stats["estimated"] += 1
        else:
            stats["bq"] += row.get("bigquery_cost_usd") or 0.0
            stats["ai"] += row.get("ai_cost_usd") or 0.0
            if not hit and not failed:
                stats["measured_built"] += 1
        if row.get("response_time_ms") is not None and not failed:
            stats["ms"].append(row["response_time_ms"])
        feed.append({
            "when": _when(row.get("timestamp")), "email": email,
            "role": GROUP_LABELS.get(group, row.get("user_type") or ""),
            "app": APP_LABELS[app], "county": "; ".join(label for label, _ in places) or "—",
            "years": years_of(params) or "—", "result": result,
            "result_class": {"Failed": "is-failed", "From cache": "is-cached", "Built new": "is-built"}[result],
            "note": (row.get("error_message") or "")[:120] if failed else "",
            "load": "—" if failed else _seconds(row.get("response_time_ms")),
            "_ts": row.get("timestamp"),
        })
        person = people.setdefault(email, {
            "email": email, "role": GROUP_LABELS.get(group, ""), "n": 0, "last": row.get("timestamp"),
            "apps": {a: [] for a in SIGHT_APPS}})
        person["n"] += 1
        if row.get("timestamp") and (person["last"] is None or row["timestamp"] > person["last"]):
            person["last"] = row["timestamp"]
        for label, fips in places:
            if label not in person["apps"][app]:
                person["apps"][app].append(label)
            key = fips or label
            c = counties.setdefault(key, {"label": label, "fips": fips or "—",
                                          "counts": Counter(), "people": set()})
            c["counts"][app] += 1
            c["people"].add(email)

    people_rows = sorted(people.values(), key=lambda p: p["last"] or datetime.min.replace(tzinfo=timezone.utc),
                         reverse=True)
    for p in people_rows:
        p["last_label"] = _when(p["last"])
        for a in SIGHT_APPS:
            p[a] = ", ".join(p["apps"][a]) or "—"

    county_rows = []
    for c in counties.values():
        total = sum(c["counts"].values())
        county_rows.append({"label": c["label"], "fips": c["fips"], "total": total, "people": len(c["people"]),
                            "who": ", ".join(sorted(c["people"])),
                            **{a: c["counts"].get(a, 0) for a in SIGHT_APPS}})
    county_rows.sort(key=lambda c: (-c["total"], c["label"]))

    cache_rows = [r for r in (cache_row(row, built_by) for row in cache) if r]
    stale = sum(r["stale"] for r in cache_rows)

    costs = []
    totals = {"built": 0, "cached": 0, "bq": 0.0, "ai": 0.0, "measured_built": 0, "estimated": 0}
    for app in SIGHT_APPS:
        s = by_app[app]
        total = s["bq"] + s["ai"]
        # Nothing is shown until a build with a measured cost exists: $0.00
        # would read as "free" when it means "not measured yet".
        has = s["measured_built"] > 0
        costs.append({"app": APP_LABELS[app], "built": s["built"], "cached": s["cached"],
                      "estimated": s["estimated"],
                      "bq": _money(s["bq"]) if has else "—", "ai": _money(s["ai"]) if has else "—",
                      "total": _money(total) if has else "—",
                      "per": _money(total / s["measured_built"]) if has else "—"})
        for k in ("built", "cached", "bq", "ai", "measured_built", "estimated"):
            totals[k] += s[k]
    t = totals["bq"] + totals["ai"]
    has = totals["measured_built"] > 0
    costs.append({"app": "All three", "built": totals["built"], "cached": totals["cached"],
                  "estimated": totals["estimated"],
                  "bq": _money(totals["bq"]) if has else "—", "ai": _money(totals["ai"]) if has else "—",
                  "total": _money(t) if has else "—",
                  "per": _money(t / totals["measured_built"]) if has else "—",
                  "is_total": True})

    testers = {p["email"] for p in people_rows if p["role"] == GROUP_LABELS["testers"]}
    medians = [f"{APP_LABELS[a]} {_seconds(median(by_app[a]['ms']))}" for a in SIGHT_APPS if by_app[a]["ms"]]
    slowest = max(((r.get("response_time_ms") or 0, r) for r in usage
                   if r.get("app_name") in SIGHT_APPS and not r.get("error_message")),
                  default=(0, None), key=lambda x: x[0])
    last_failure = max(failures, key=lambda r: r.get("timestamp") or datetime.min.replace(tzinfo=timezone.utc),
                       default=None)
    health = [
        {"label": "Testers with a report", "value": str(len(testers)), "unit": "people",
         "detail": f"{len(people_rows)} people in all pulled {len(feed)} reports"},
        {"label": "Refused sign-ins", "value": str(refusals), "unit": "since the start date",
         "detail": "Usually a HubSpot contact without the tester box ticked.", "alert": refusals > 0},
        {"label": "Failed reports", "value": str(len(failures)), "unit": "since the start date",
         "detail": (f"Latest: {APP_LABELS[last_failure['app_name']]}, {_when(last_failure.get('timestamp'))}"
                    if last_failure else "None."), "alert": bool(failures)},
        {"label": "Slowest report", "value": _seconds(slowest[0]) if slowest[1] else "—",
         "unit": APP_LABELS.get((slowest[1] or {}).get("app_name"), ""),
         "detail": ("Median: " + " · ".join(medians)) if medians else "No reports yet."},
    ]
    # The page shows only the newest few reports; the CSV keeps the whole feed.
    recent = sorted(feed, key=lambda f: f["_ts"] or _EPOCH, reverse=True)[:RECENT_LIMIT]
    return {"health": health, "feed": feed, "recent": recent, "people": people_rows, "counties": county_rows,
            "cache": cache_rows, "cache_stale": stale, "costs": costs,
            "stored": stored or {"total": len(cache_rows), "stale": stale, "apps": [], "oldest": "", "newest": ""}}


def dataset() -> str:
    from justdata.shared.core.environment import cache_dataset
    return cache_dataset()


def load_monitor(since: date, groups: Iterable[str], apps: Iterable[str]) -> dict:
    """Query the deploy's own logs and summarize. Every value is a query parameter."""
    from . import stored_reports
    from .bq.client import get_bigquery_client, run_query

    client = get_bigquery_client()
    ds = f"justdata-ncrc.{dataset()}"
    values = {"since": since.isoformat(), "apps": list(apps), "types": user_types_for(groups)}
    usage_sql = f"""
        SELECT timestamp, user_email, user_type, app_name, TO_JSON_STRING(parameters_json) AS parameters,
               cache_hit, response_time_ms, bigquery_cost_usd, ai_cost_usd, error_message, cache_key
        FROM `{ds}.usage_log`
        WHERE timestamp >= TIMESTAMP(@since, 'America/New_York')
          AND app_name IN UNNEST(@apps) AND user_type IN UNNEST(@types)
        ORDER BY timestamp DESC
        LIMIT 5000
    """
    refusal_sql = f"""
        SELECT COUNT(*) AS n FROM `{ds}.signin_refusals`
        WHERE refused_at >= TIMESTAMP(@since, 'America/New_York')
    """
    usage = [dict(r.items()) for r in run_query(client, usage_sql, values).result()]
    newest = stored_reports.load_page(client, ds, list(apps), size=stored_reports.PREVIEW)
    stored = stored_reports.load_summary(client, ds, list(apps))
    try:
        refusals = next(iter(run_query(client, refusal_sql, values).result()))["n"]
    except Exception:  # the table is created by the first refusal
        refusals = 0
    return summarize(usage, newest["raw"], refusals, newest["built_by"], stored=stored)
