"""Stored reports (the cache) for the Tester Monitor.

The cache grows with every new county and year a tester pulls, so the monitor
never loads all of it (Jay, 2026-12-01). The main page shows counts and the
newest few; /analytics/stored-reports searches, filters and pages through the
rest, and /analytics/stored-reports.csv exports the same filtered list.
Counting, filtering, search and paging all run in BigQuery, and every value is
a query parameter.
"""
import re
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from justdata.shared.utils.analysis_cache import REPORT_REVISIONS

from .monitor import APP_LABELS, SIGHT_APPS, _county_index, _when, cache_row

PREVIEW = 10          # rows on the main page
PAGE_SIZE = 25        # rows per page on the browse page
CSV_MAX = 20000       # most rows one export holds
VERSIONS = ("all", "current", "old")
MAX_SEARCH_COUNTIES = 100

_REGEX_SPECIAL = set("\\.+*?()|[]{}^$")


def _escape(text: str) -> str:
    return "".join("\\" + c if c in _REGEX_SPECIAL else c for c in text)


def search_pattern(q: str) -> Tuple[Optional[str], bool]:
    """(regex, capped) for a search box entry, matched against the report's
    parameters in lower case. The typed text matches as written (LendSight and
    BranchSight store county names). A BizSight report stores only the county's
    FIPS code, so counties whose name contains the text, or a typed 5-digit
    FIPS code, match by code too. capped: more counties matched than we search."""
    q = (q or "").strip().lower()[:80]
    if not q:
        return None, False
    tokens = [_escape(q)]
    if q.isdigit() and len(q) == 5:
        fips = [q]
    else:
        fips = [f for f, label in _county_index()["by_fips"].items() if q in label.lower()]
    capped = len(fips) > MAX_SEARCH_COUNTIES
    tokens += [f"(?:^|[^0-9]){f}(?:[^0-9]|$)" for f in fips[:MAX_SEARCH_COUNTIES]]
    return "|".join(tokens), capped


def _stale_sql() -> Tuple[str, Dict[str, object]]:
    """SQL for 'stored under an older report version' (same rule as monitor.cache_row)."""
    parts, values = [], {}
    for i, app in enumerate(a for a in SIGHT_APPS if REPORT_REVISIONS.get(a) is not None):
        parts.append(f"(app_name = @sa{i} AND SAFE_CAST(JSON_VALUE(parameters_json, '$.revision') AS INT64) < @sr{i})")
        values[f"sa{i}"] = app
        values[f"sr{i}"] = int(REPORT_REVISIONS[app])
    return ("COALESCE(" + " OR ".join(parts) + ", FALSE)" if parts else "FALSE"), values


def _where(apps: List[str], q: str, version: str) -> Tuple[str, dict, bool]:
    where, values = ["app_name IN UNNEST(@apps)"], {"apps": list(apps)}
    stale, stale_values = _stale_sql()
    if version == "old":
        where.append(stale)
        values.update(stale_values)
    elif version == "current":
        where.append(f"NOT {stale}")
        values.update(stale_values)
    pattern, capped = search_pattern(q)
    if pattern:
        where.append("REGEXP_CONTAINS(LOWER(TO_JSON_STRING(parameters_json)), @pattern)")
        values["pattern"] = pattern
    return " AND ".join(where), values, capped


def load_page(client, ds: str, apps: List[str], q: str = "", version: str = "all",
              page: int = 1, size: int = PAGE_SIZE) -> dict:
    """One page of stored reports, newest first, plus the total that match."""
    from .bq.client import run_query

    where, values, capped = _where(apps, q, version if version in VERSIONS else "all")
    page = max(int(page), 1)
    values.update(limit=int(size), offset=(page - 1) * int(size))
    sql = f"""
        SELECT cache_key, app_name, TO_JSON_STRING(parameters_json) AS parameters, created_at,
               created_by_user_type, last_accessed, access_count, expires_at, COUNT(*) OVER() AS total
        FROM `{ds}.analysis_cache`
        WHERE {where}
        ORDER BY created_at DESC, cache_key
        LIMIT @limit OFFSET @offset
    """
    raw = [dict(r.items()) for r in run_query(client, sql, values).result()]
    built_by = {}
    keys = [r["cache_key"] for r in raw if r.get("cache_key")]
    if keys:
        builder_sql = f"""
            SELECT cache_key, ARRAY_AGG(user_email ORDER BY timestamp LIMIT 1)[OFFSET(0)] AS email
            FROM `{ds}.usage_log`
            WHERE NOT cache_hit AND error_message IS NULL AND user_email IS NOT NULL
              AND cache_key IN UNNEST(@keys)
            GROUP BY cache_key
        """
        built_by = {r["cache_key"]: r["email"]
                    for r in run_query(client, builder_sql, {"keys": keys}).result()}
    total = raw[0]["total"] if raw else 0
    return {"raw": raw, "built_by": built_by, "total": total, "page": page, "size": int(size),
            "pages": max(-(-total // int(size)), 1), "capped": capped}


def rows_of(page: dict) -> List[dict]:
    return [r for r in (cache_row(row, page["built_by"]) for row in page["raw"]) if r]


def load_summary(client, ds: str, apps: List[str]) -> dict:
    """Counts for the whole cache: totals, old-version count, oldest and newest."""
    from .bq.client import run_query

    sql = f"""
        SELECT app_name, SAFE_CAST(JSON_VALUE(parameters_json, '$.revision') AS INT64) AS revision,
               COUNT(*) AS n, MIN(created_at) AS oldest, MAX(created_at) AS newest
        FROM `{ds}.analysis_cache`
        WHERE app_name IN UNNEST(@apps)
        GROUP BY app_name, revision
    """
    return summarize_stored([dict(r.items()) for r in run_query(client, sql, {"apps": list(apps)}).result()])


def summarize_stored(rows: List[dict]) -> dict:
    """rows: app_name, revision, n, oldest, newest (one per app and revision)."""
    per = defaultdict(lambda: {"n": 0, "stale": 0})
    oldest = newest = None
    for r in rows:
        app = r.get("app_name")
        if app not in SIGHT_APPS:
            continue
        current, revision = REPORT_REVISIONS.get(app), r.get("revision")
        per[app]["n"] += r["n"]
        if current is not None and revision is not None and revision < current:
            per[app]["stale"] += r["n"]
        if r.get("oldest") and (oldest is None or r["oldest"] < oldest):
            oldest = r["oldest"]
        if r.get("newest") and (newest is None or r["newest"] > newest):
            newest = r["newest"]
    return {"total": sum(v["n"] for v in per.values()), "stale": sum(v["stale"] for v in per.values()),
            "apps": [{"app": APP_LABELS[a], "n": per[a]["n"], "stale": per[a]["stale"]}
                     for a in SIGHT_APPS if a in per],
            "oldest": _when(oldest) if oldest else "", "newest": _when(newest) if newest else ""}
