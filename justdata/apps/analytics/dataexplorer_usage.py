"""Analytics > DataExplorer: which lenders and places people pull, and who (Jay, 2026-12-04).

Reads this deploy's `usage_log` rows with app_name 'dataexplorer', written by
apps/dataexplorer/usage.py. One row is one Lender Report or Area Report request.

The page answers: who pulled which lender, who pulled which place, with which
filters; which lenders and places draw more than one organization (the shared
interest a coalition can start from); and one organization's full history.
Counts are by distinct organization first, because one person re-running a
report is not new interest.

The logic takes plain rows, so it is tested without BigQuery
(tests/apps/analytics/test_dataexplorer_usage.py). load() runs the query.
"""
import json
from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Dict, Iterable, List, Optional

from .monitor import GROUP_LABELS, RECENT_LIMIT, _EPOCH, _county_index, _when, dataset, group_of, user_types_for

# Logging started with this page (2026-12-04); nothing earlier exists.
DEFAULT_SINCE = date(2026, 12, 4)
# Only staff and admins can open DataExplorer today, so all three are shown by default.
DEFAULT_GROUPS = ("testers", "staff", "admins")
NO_ORG = "No organization on file"

# The report panel's defaults (static/js/de_panel_payload.js DEFAULT_FILTERS).
# A filter shows as a tag only when it differs from these.
DEFAULT_FILTERS = {
    "actionTaken": "origination",
    "occupancy": ["owner-occupied"],
    "totalUnits": "1-4",
    "construction": ["site-built", "manufactured"],
    "loanPurpose": ["home-purchase", "refinance", "home-equity"],
    "loanType": ["conventional", "fha", "va", "rhs"],
    "reverseMortgage": True,
}
_LIST_LABELS = {"occupancy": "Occupancy", "construction": "Construction",
                "loanPurpose": "Purpose", "loanType": "Loan type"}
_SCOPES = {"loan_cbsas": None, "branch_cbsas": "Branch metros", "custom": "One metro", "all_cbsas": "Nationwide"}
_COMPARE = {"peers": None, "all": "Compared with all lenders", "banks": "Compared with banks",
            "mortgage": "Compared with mortgage companies", "credit_unions": "Compared with credit unions"}


def _params(row: dict) -> dict:
    p = row.get("parameters")
    if isinstance(p, str):
        try:
            p = json.loads(p)
        except ValueError:
            p = {}
    return p if isinstance(p, dict) else {}


def _words(values) -> str:
    return ", ".join(str(v).replace("-", " ") for v in values) or "none"


def filter_tags(params: dict) -> List[str]:
    """Short labels for every choice that differs from the panel's defaults."""
    f = params.get("filters") or {}
    tags = []
    if f.get("actionTaken") and f["actionTaken"] != DEFAULT_FILTERS["actionTaken"]:
        tags.append("Applications" if f["actionTaken"] == "application" else str(f["actionTaken"]))
    if f.get("totalUnits") and f["totalUnits"] != DEFAULT_FILTERS["totalUnits"]:
        tags.append(f"{f['totalUnits']} units")
    for key, label in _LIST_LABELS.items():
        if key in f and sorted(f[key] or []) != sorted(DEFAULT_FILTERS[key]):
            tags.append(f"{label}: {_words(f[key] or [])}")
    if f.get("reverseMortgage") is False:
        tags.append("No reverse mortgages")
    if params.get("report") == "lender":
        scope = _SCOPES.get(params.get("geography_scope"))
        if scope:
            tags.append(f"{scope}: {params['metro']}" if scope == "One metro" and params.get("metro") else scope)
        compare = _COMPARE.get(params.get("comparison_group"))
        if compare:
            tags.append(compare)
    return tags


def place_of(params: dict) -> Optional[dict]:
    """{'key', 'label', 'counties'} for an Area Report, or None."""
    if params.get("report") != "area":
        return None
    fips = [str(c).zfill(5) for c in params.get("area_counties") or []]
    names = [_county_index()["by_fips"].get(c, c) for c in fips]
    label = params.get("metro") or ("; ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else ""))
    key = f"cbsa:{params['cbsa']}" if params.get("cbsa") else "counties:" + ",".join(sorted(fips))
    return {"key": key, "label": label or "Unknown area", "counties": names}


def _result(row: dict):
    err = row.get("error_message")
    if not err:
        return "Finished", "is-built"
    if err == "no_data":
        return "No lending found", "is-cached"
    return "Failed", "is-failed"


# --- Cost of each report (Jay, 2026-12-07) -------------------------------------------
# Each report's measured BigQuery cost is logged with its usage row by
# apps/dataexplorer/usage.py: bytes billed at the on-demand price, summed over every
# query the run sent. A row from before this logging, or a run with no metered
# queries, has no "measured" entry and shows as not measured, never as $0.
# Cloud Run compute is not metered per report. The run time is shown so it can be
# priced separately.

_LENDER_SIZES = {"loan_cbsas": "Lender, metros with 1% of loans", "branch_cbsas": "Lender, branch metros",
                 "custom": "Lender, one metro", "all_cbsas": "Lender, nationwide"}
SIZE_ORDER = ["Lender, one metro", "Lender, metros with 1% of loans", "Lender, branch metros",
              "Lender, nationwide", "Lender, other", "Area, 1 county", "Area, 2 to 5 counties",
              "Area, 6 to 10 counties", "Area, 11 or more counties"]


def size_of(kind: str, params: dict, county_count: int = 0) -> str:
    """The size class a report is costed under: the lender's geography, or the number of counties."""
    if kind == "lender":
        return _LENDER_SIZES.get(params.get("geography_scope") or "loan_cbsas", "Lender, other")
    if county_count <= 1:
        return "Area, 1 county"
    if county_count <= 5:
        return "Area, 2 to 5 counties"
    if county_count <= 10:
        return "Area, 6 to 10 counties"
    return "Area, 11 or more counties"


def money(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"${value:,.2f}" if value >= 0.01 or value == 0 else f"${value:,.4f}"


def run_time(seconds: Optional[float]) -> str:
    if seconds is None:
        return "—"
    seconds = int(round(seconds))
    return f"{seconds // 60} min {seconds % 60:02d} s" if seconds >= 60 else f"{seconds} s"


def scanned(num_bytes: Optional[float]) -> str:
    if num_bytes is None:
        return "—"
    return f"{num_bytes / 1e9:,.1f} GB" if num_bytes >= 1e8 else f"{num_bytes / 1e6:,.0f} MB"


def measure(row: dict, params: dict) -> Optional[dict]:
    """{'cost', 'bytes', 'queries', 'seconds'} for a report with a measured cost, else None."""
    m = params.get("measured")
    if not isinstance(m, dict):
        return None
    ms = row.get("response_time_ms")
    return {"cost": float(row.get("total_cost_usd") or 0.0), "bytes": float(m.get("bytes_billed") or 0),
            "queries": int(m.get("queries") or 0), "seconds": (ms / 1000.0) if ms is not None else None}


def _average(values: List[float]) -> Optional[float]:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def cost_summary(runs: List[dict], total_reports: int) -> dict:
    """What reports cost: the total, the average, and the average by report size.
    runs: one {'size', 'm'} per report, m from measure() (None when not measured)."""
    measured = [r for r in runs if r["m"]]

    def line(label: str, group: List[dict]) -> dict:
        costs = [r["m"]["cost"] for r in group]
        return {"label": label, "reports": len(group), "average": money(_average(costs)),
                "highest": money(max(costs)), "total": money(sum(costs)),
                "average_time": run_time(_average([r["m"]["seconds"] for r in group])),
                "average_scanned": scanned(_average([r["m"]["bytes"] for r in group])),
                "average_queries": f"{_average([r['m']['queries'] for r in group]):,.0f}"}

    sizes = sorted({r["size"] for r in measured},
                   key=lambda s: SIZE_ORDER.index(s) if s in SIZE_ORDER else len(SIZE_ORDER))
    total = sum(r["m"]["cost"] for r in measured)
    return {
        "measured": len(measured), "not_measured": total_reports - len(measured),
        "total": money(total) if measured else "—",
        "average": money(_average([r["m"]["cost"] for r in measured])),
        "by_size": [line(s, [r for r in measured if r["size"] == s]) for s in sizes],
    }


def summarize(rows: List[dict], org: str = "") -> dict:
    """Everything the page shows. rows: timestamp, user_email, user_type, parameters.
    org: when set, only that organization's rows (its own view)."""
    items = []
    for row in rows:
        p = _params(row)
        kind = p.get("report")
        if kind not in ("lender", "area"):
            continue
        email = row.get("user_email") or "(no email)"
        organization = p.get("organization") or NO_ORG
        items.append({"row": row, "p": p, "kind": kind, "email": email, "org": organization,
                      # Without an organization each person counts on their own.
                      "org_key": organization.lower() if organization != NO_ORG else f"person:{email.lower()}"})
    org_names = sorted({i["org"] for i in items})
    if org:
        items = [i for i in items if i["org"].lower() == org.lower()]

    feed, lenders, places, orgs, runs = [], {}, {}, {}, []
    for i in items:
        row, p = i["row"], i["p"]
        result, result_class = _result(row)
        ts = row.get("timestamp")
        place = place_of(p)
        m = measure(row, p)
        size = size_of(i["kind"], p, len(place["counties"]) if place else 0)
        runs.append({"size": size, "m": m})
        if i["kind"] == "lender":
            lender = p.get("lender") or {}
            name = lender.get("name") or lender.get("lei") or "Unknown lender"
            subject, sub = name, f"LEI {lender.get('lei')}" if lender.get("lei") else ""
            entry = lenders.setdefault(lender.get("lei") or name, {
                "name": name, "lei": lender.get("lei") or "—", "orgs": {}, "people": set(), "pulls": 0, "last": ts})
        else:
            subject = place["label"]
            n = len(place["counties"])
            sub = f"{n} count{'y' if n == 1 else 'ies'}" + (f": {', '.join(place['counties'][:4])}" if p.get("metro") else "")
            entry = places.setdefault(place["key"], {
                "name": place["label"], "lei": "", "orgs": {}, "people": set(), "pulls": 0, "last": ts})
        entry["pulls"] += 1
        entry["people"].add(i["email"])
        entry["orgs"][i["org_key"]] = i["org"] if i["org"] != NO_ORG else i["email"]
        if ts and (entry["last"] is None or ts > entry["last"]):
            entry["last"] = ts

        o = orgs.setdefault(i["org_key"], {"org": i["org"], "people": set(), "reports": 0,
                                           "lenders": [], "places": [], "last": ts,
                                           "cost": 0.0, "measured": 0})
        o["reports"] += 1
        if m:
            o["cost"] += m["cost"]
            o["measured"] += 1
        o["people"].add(i["email"])
        target = o["lenders"] if i["kind"] == "lender" else o["places"]
        if subject not in target:
            target.append(subject)
        if ts and (o["last"] is None or ts > o["last"]):
            o["last"] = ts

        feed.append({
            "when": _when(ts), "email": i["email"], "org": i["org"],
            "role": GROUP_LABELS.get(group_of(row.get("user_type") or ""), row.get("user_type") or ""),
            "type": "Lender" if i["kind"] == "lender" else "Area",
            "subject": subject, "sub": sub, "tags": filter_tags(p) or ["Default filters"],
            "result": result, "result_class": result_class,
            "_ts": ts,
            "size": size, "cost": money(m["cost"]) if m else "Not measured",
            "run_time": run_time(m["seconds"]) if m else "—",
            "scanned": scanned(m["bytes"]) if m else "—",
            "queries": m["queries"] if m else None,
        })

    def ranked(table: Dict[str, dict]) -> List[dict]:
        out = []
        for e in table.values():
            out.append({"name": e["name"], "lei": e["lei"], "orgs": len(e["orgs"]), "people": len(e["people"]),
                        "pulls": e["pulls"], "who": ", ".join(sorted(e["orgs"].values())), "last": _when(e["last"])})
        out.sort(key=lambda e: (-e["orgs"], -e["pulls"], e["name"]))
        return out

    def newest(table: Dict[str, dict]) -> List[dict]:
        """The few most recently pulled, with the basics only: name, reports, last pulled."""
        top = sorted(table.values(), key=lambda e: e["last"] or _EPOCH, reverse=True)[:RECENT_LIMIT]
        return [{"name": e["name"], "pulls": e["pulls"], "last": _when(e["last"])} for e in top]

    lender_rows, place_rows = ranked(lenders), ranked(places)
    org_rows = sorted(({"org": o["org"], "people": len(o["people"]), "reports": o["reports"],
                        "lenders": ", ".join(o["lenders"]) or "—", "places": ", ".join(o["places"]) or "—",
                        "last": _when(o["last"]), "linkable": o["org"] != NO_ORG,
                        "cost": money(o["cost"]) if o["measured"] else "—",
                        "cost_reports": o["measured"],
                        "_last": o["last"] or datetime.min.replace(tzinfo=timezone.utc)}
                       for o in orgs.values()), key=lambda o: o["_last"], reverse=True)
    summary = [
        {"label": "Reports", "value": len(feed),
         "detail": f"{sum(f['type'] == 'Lender' for f in feed)} lender, {sum(f['type'] == 'Area' for f in feed)} area"},
        {"label": "People", "value": len({i['email'] for i in items}), "detail": "Distinct accounts"},
        {"label": "Organizations", "value": len({i['org_key'] for i in items}),
         "detail": "People with no organization on file count on their own"},
        {"label": "Lenders", "value": len(lender_rows), "detail": "Pulled at least once"},
        {"label": "Places", "value": len(place_rows), "detail": "Metros or county sets in Area Reports"},
    ]
    return {"summary": summary, "costs": cost_summary(runs, len(feed)),
            "feed": feed, "lenders": lender_rows, "places": place_rows,
            "recent": sorted(feed, key=lambda f: f["_ts"] or _EPOCH, reverse=True)[:RECENT_LIMIT],
            "recent_lenders": newest(lenders), "recent_places": newest(places),
            "shared_lenders": [r for r in lender_rows if r["orgs"] >= 2],
            "shared_places": [r for r in place_rows if r["orgs"] >= 2],
            "orgs": org_rows, "org_names": [n for n in org_names if n != NO_ORG], "org": org}


def load(since: date, groups: Iterable[str], org: str = "") -> dict:
    """Query this deploy's usage log and summarize. Every value is a query parameter."""
    from .bq.client import get_bigquery_client, run_query
    sql = f"""
        SELECT timestamp, user_email, user_type, TO_JSON_STRING(parameters_json) AS parameters, error_message,
               response_time_ms, total_cost_usd, job_id
        FROM `justdata-ncrc.{dataset()}.usage_log`
        WHERE timestamp >= TIMESTAMP(@since, 'America/New_York')
          AND app_name = 'dataexplorer' AND user_type IN UNNEST(@types)
        ORDER BY timestamp DESC
        LIMIT 5000
    """
    rows = [dict(r.items()) for r in run_query(get_bigquery_client(), sql,
                                                {"since": since.isoformat(), "types": user_types_for(groups)}).result()]
    return summarize(rows, org)
