"""Analytics > DataExplorer: page logic from plain rows, routes and access."""
import time
import json
from datetime import date, datetime, timezone

import pytest

from justdata.apps.analytics import dataexplorer_usage as deu
from justdata.apps.dataexplorer.usage import report_params

DEFAULTS = dict(deu.DEFAULT_FILTERS)


def _lender(name, lei, org, email, ts, filters=None, scope="loan_cbsas", metro=None, error=None, role="staff"):
    payload = {"lender": {"name": name, "lei": lei}, "geography_scope": scope, "custom_cbsa_name": metro,
               "comparison_group": "peers", "filters": filters or DEFAULTS}
    return {"timestamp": ts, "user_email": email, "user_type": role, "error_message": error,
            "parameters": json.dumps(report_params("lender", payload, org))}


def _area(cbsa, metro, counties, org, email, ts, filters=None, role="staff"):
    payload = {"geography": {"cbsa": cbsa, "cbsa_name": metro, "counties": counties}, "filters": filters or DEFAULTS}
    return {"timestamp": ts, "user_email": email, "user_type": role, "error_message": None,
            "parameters": json.dumps(report_params("area", payload, org))}


T = lambda d, h=12: datetime(2026, 12, d, h, tzinfo=timezone.utc)  # noqa: E731

ROWS = [
    _lender("WELLS FARGO BANK", "KB1H1DSPRFMYMCUFXT09", "Fair Housing Council", "a@fhc.org", T(5)),
    _lender("WELLS FARGO BANK", "KB1H1DSPRFMYMCUFXT09", "Neighborhood Alliance", "b@na.org", T(6),
            filters={**DEFAULTS, "actionTaken": "application", "loanPurpose": ["home-purchase"]},
            scope="custom", metro="Toledo, OH"),
    _lender("WELLS FARGO BANK", "KB1H1DSPRFMYMCUFXT09", "Fair Housing Council", "c@fhc.org", T(7)),
    _lender("NORTH SHORE BANK", "254900PST6LLDPCKSN83", None, "solo@gmail.com", T(7, 13), error="no_data"),
    _area("33340", "Milwaukee-Waukesha, WI", ["55079", "55133"], "Fair Housing Council", "a@fhc.org", T(8)),
    _area("33340", "Milwaukee-Waukesha, WI", ["55079"], "Neighborhood Alliance", "b@na.org", T(8, 14)),
    _area(None, None, ["51760"], None, "solo@gmail.com", T(9)),
]


def test_report_params_keep_who_what_and_filters_only():
    p = report_params("lender", {"lender": {"name": "X", "lei": "L1", "rssd": "1"}, "filters": {"a": 1},
                                 "geography_scope": "custom", "custom_cbsa_name": "Toledo, OH"}, "Org")
    assert p["report"] == "lender" and p["lender"] == {"name": "X", "lei": "L1", "type": None}
    assert p["organization"] == "Org" and p["filters"] == {"a": 1} and p["metro"] == "Toledo, OH"
    a = report_params("area", {"geography": {"cbsa": "1", "cbsa_name": "M", "counties": [55079]}}, None)
    assert a["area_counties"] == ["55079"] and a["metro"] == "M" and "lender" not in a


def test_filter_tags_show_only_changes():
    assert deu.filter_tags({"report": "area", "filters": DEFAULTS}) == []
    tags = deu.filter_tags({"report": "lender", "geography_scope": "custom", "metro": "Toledo, OH",
                            "comparison_group": "banks",
                            "filters": {**DEFAULTS, "actionTaken": "application", "totalUnits": "5+",
                                        "loanPurpose": ["home-purchase"], "reverseMortgage": False}})
    assert tags == ["Applications", "5+ units", "Purpose: home purchase", "No reverse mortgages",
                    "One metro: Toledo, OH", "Compared with banks"]


def test_summary_counts_organizations_not_reruns():
    s = deu.summarize(ROWS)
    cards = {c["label"]: c["value"] for c in s["summary"]}
    assert cards == {"Reports": 7, "People": 4, "Organizations": 3, "Lenders": 2, "Places": 2}
    wells = s["lenders"][0]
    assert (wells["name"], wells["orgs"], wells["people"], wells["pulls"]) == ("WELLS FARGO BANK", 2, 3, 3)
    assert wells["who"] == "Fair Housing Council, Neighborhood Alliance"
    # Shared interest: two organizations or more
    assert [r["name"] for r in s["shared_lenders"]] == ["WELLS FARGO BANK"]
    assert [r["name"] for r in s["shared_places"]] == ["Milwaukee-Waukesha, WI"]
    # A place with no metro is named by its counties
    assert any(p["name"] == "Richmond city, VA" for p in s["places"])


def test_feed_rows_and_results():
    feed = deu.summarize(ROWS)["feed"]
    no_data = next(f for f in feed if f["subject"] == "NORTH SHORE BANK")
    assert no_data["result"] == "No lending found" and no_data["org"] == deu.NO_ORG
    toledo = next(f for f in feed if "Applications" in f["tags"])
    assert toledo["type"] == "Lender" and "One metro: Toledo, OH" in toledo["tags"]
    area = next(f for f in feed if f["type"] == "Area" and f["email"] == "a@fhc.org")
    assert area["sub"].startswith("2 counties") and area["tags"] == ["Default filters"]


def test_one_organization_view():
    s = deu.summarize(ROWS, org="fair housing council")
    assert {f["org"] for f in s["feed"]} == {"Fair Housing Council"} and len(s["feed"]) == 3
    assert s["org_names"] == ["Fair Housing Council", "Neighborhood Alliance"]
    org = s["orgs"][0]
    assert org["lenders"] == "WELLS FARGO BANK" and org["places"] == "Milwaukee-Waukesha, WI" and org["people"] == 2


def test_people_without_an_organization_count_on_their_own():
    rows = [_lender("A", "L1", None, "x@gmail.com", T(5)), _lender("A", "L1", None, "y@gmail.com", T(6))]
    s = deu.summarize(rows)
    assert s["lenders"][0]["orgs"] == 2 and s["shared_lenders"][0]["who"] == "x@gmail.com, y@gmail.com"


# ---- routes ----

@pytest.fixture
def platform_app(monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    seen = {}

    def fake_load(since, groups, org=""):
        seen.update(since=since, groups=list(groups), org=org)
        return deu.summarize(ROWS, org)
    monkeypatch.setattr(deu, "load", fake_load)
    app.seen = seen
    return app


def _client(app, role):
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_type"] = role
        s["firebase_user"] = {"tester_checked_at": int(time.time()), "uid": f"t-{role}", "email": "t@example.org", "email_verified": True}
    return c


@pytest.mark.parametrize("role", ["admin", "senior_executive"])
def test_page_for_admins_and_senior_executives(platform_app, role):
    resp = _client(platform_app, role).get("/analytics/dataexplorer")
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Shared interest" in body and "WELLS FARGO BANK" in body and "Milwaukee-Waukesha, WI" in body
    assert platform_app.seen == {"since": date(2026, 12, 4), "groups": ["testers", "staff", "admins"], "org": ""}


def test_org_view_and_filters_from_the_query_string(platform_app):
    body = _client(platform_app, "admin").get(
        "/analytics/dataexplorer?org=Neighborhood+Alliance&who=staff&since=2026-12-05").get_data(as_text=True)
    assert platform_app.seen == {"since": date(2026, 12, 5), "groups": ["staff"], "org": "Neighborhood Alliance"}
    assert "Showing one organization" in body and "Shared interest" not in body


def test_csv(platform_app):
    resp = _client(platform_app, "admin").get("/analytics/dataexplorer.csv")
    text = resp.get_data(as_text=True)
    assert resp.status_code == 200 and resp.mimetype == "text/csv"
    assert "Organization" in text.splitlines()[0] and "Neighborhood Alliance" in text


@pytest.mark.parametrize("role", ["staff", "tester"])
def test_not_for_staff_or_testers(platform_app, role):
    for path in ("/analytics/dataexplorer", "/analytics/dataexplorer.csv"):
        assert _client(platform_app, role).get(path).status_code in (302, 403), (role, path)


def test_load_failure_shows_a_message(platform_app, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bq down")
    monkeypatch.setattr(deu, "load", boom)
    body = _client(platform_app, "admin").get("/analytics/dataexplorer").get_data(as_text=True)
    assert "could not be loaded" in body and "bq down" not in body


# --- Cost is not shown here: the Pricing tab is the only page that shows it (Jay, 2026-12-18) ---

def _timed(row, seconds):
    return {**row, "response_time_ms": int(seconds * 1000)}


def test_summary_has_no_cost_and_the_feed_shows_size_and_run_time():
    rows = [_timed(ROWS[0], 45), ROWS[2]]
    s = deu.summarize(rows)
    assert "costs" not in s
    first = next(f for f in s["feed"] if f["email"] == "a@fhc.org")
    assert first["run_time"] == "45 s" and first["size"] == "Lender, metros with 1% of loans"
    assert not ({"cost", "scanned", "queries"} & set(first))
    assert "cost" not in s["orgs"][0] and "cost_reports" not in s["orgs"][0]
    assert [c["label"] for c in s["summary"]] == ["Reports", "People", "Organizations", "Lenders", "Places"]


def test_sizes_and_run_time_formats():
    assert deu.size_of("area", {}, 1) == "Area, 1 county" and deu.size_of("area", {}, 11) == "Area, 11 or more counties"
    assert deu.size_of("lender", {"geography_scope": "all_cbsas"}) == "Lender, nationwide"
    assert deu.size_of("area", {}, 0) == "Area, counties not recorded"     # unknown is not one county
    assert deu.run_time(125) == "2 min 05 s" and deu.run_time(None) == "—"
    assert not hasattr(deu, "money") and not hasattr(deu, "cost_summary")


def test_page_shows_no_cost(platform_app, monkeypatch):
    rows = [_timed(ROWS[0], 45), _timed(ROWS[4], 200), ROWS[3]]
    monkeypatch.setattr(deu, "load", lambda since, groups, org="": deu.summarize(rows, org))
    body = _client(platform_app, "admin").get("/analytics/dataexplorer").get_data(as_text=True)
    for word in ("What reports cost", "Average per report", "Measured cost", "Not measured", 'id="h-cost"', "$0."):
        assert word not in body, word
    assert "Lender, metros with 1% of loans" in body and "45 s" in body
    assert "former dashboard" not in body


def _many_rows():
    rows = []
    for i in range(13):
        rows.append(_lender(f"EXAMPLE BANK {i:02d}", f"LEI{i:017d}", "Example Org", f"u{i}@example.org", T(1 + i % 28, 9 + i % 10)))
        rows.append(_area(f"{30000 + i}", f"Example Metro {i:02d}, XX", ["00001"], "Example Org", f"u{i}@example.org",
                          T(1 + i % 28, 8 + i % 10)))
    return rows


def test_recent_lists_are_capped_at_10_and_newest_first():
    s = deu.summarize(_many_rows())
    assert len(s["recent"]) == 10 and len(s["feed"]) == 26
    assert len(s["recent_lenders"]) == 10 and len(s["recent_places"]) == 10
    assert set(s["recent_lenders"][0]) == {"name", "pulls", "last"}      # basic information only
    stamps = [f["_ts"] for f in s["recent"]]
    assert stamps == sorted(stamps, reverse=True)
    assert len(s["lenders"]) == 13                                       # full ranking is untouched


def test_page_collapsible_tables(platform_app, monkeypatch):
    monkeypatch.setattr(deu, "load", lambda since, groups, org="": deu.summarize(_many_rows(), org))
    body = _client(platform_app, "admin").get("/analytics/dataexplorer").get_data(as_text=True)
    feed = body[body.index('id="h-feed"'):body.index('id="h-lenders"')]
    assert feed.count("@example.org") == 10 and "10 of 26 reports" in feed
    assert "<details" in feed and "<summary>" in feed
    lenders = body[body.index('id="h-lenders"'):body.index('id="h-places"')]
    places = body[body.index('id="h-places"'):body.index('id="h-orgs"')]
    assert lenders.count("EXAMPLE BANK") == 10 and "<details" in lenders and "<summary>" in lenders
    assert places.count("Example Metro") == 10 and "<details" in places and "<summary>" in places
    assert body.index('id="h-summary"') < body.index('id="h-feed"')
