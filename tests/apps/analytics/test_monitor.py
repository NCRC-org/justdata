"""Tester Monitor (analytics/monitor.py and the /analytics/ page).

The page reads the deploy's own logs; these tests feed plain rows, so no
BigQuery is needed. Rows below use the parameter shapes each Sight app logs on
the testing site (checked against cache_testing.usage_log, 2026-12-01).
"""
from datetime import date, datetime, timezone

import pytest

from justdata.apps.analytics import monitor
from justdata.apps.analytics.monitor import counties_of, summarize, user_types_for, years_of

T = datetime(2026, 12, 1, 20, 12, tzinfo=timezone.utc)   # 3:12 pm ET

LS = {"counties": "Richmond city, Virginia", "loan_purpose": ["purchase"], "selection_type": "county",
      "state_code": "51", "years": "2021,2022,2023,2024,2025"}
BZ = {"county_data": {"geoid5": "17031", "name": "Cook County, Illinois", "state_fips": "17"},
      "startYear": 2020, "endYear": 2024, "years": "2020,2021,2022,2023,2024"}
BR = {"counties": ["Richmond city, Virginia"], "metro_code": "", "selection_type": "county",
      "state_code": "Virginia", "years": [2022, 2023, 2024, 2025, 2026]}


def test_counties_from_each_apps_parameters():
    assert counties_of("lendsight", LS) == [("Richmond city, VA", "51760")]
    assert counties_of("bizsight", BZ) == [("Cook County, IL", "17031")]
    assert counties_of("branchsight", BR) == [("Richmond city, VA", "51760")]
    # Cache keys hold LendSight's county lowercased with no state FIPS.
    assert counties_of("lendsight", {"counties": "alameda county, california"}) == [("Alameda County, CA", "06001")]
    assert counties_of("lendsight", '{"counties": "Cook County, Illinois"}') == [("Cook County, IL", "17031")]
    assert counties_of("lendsight", {}) == []


def test_years_are_a_range():
    assert years_of(LS) == "2021–2025"
    assert years_of(BR) == "2022–2026"
    assert years_of({"years": "2024"}) == "2024"
    assert years_of({}) == ""


def test_who_groups():
    assert "tester" in user_types_for(["testers"]) and "member" in user_types_for(["testers"])
    assert user_types_for(["staff"]) == ["staff", "senior_executive"]
    assert user_types_for(["admins"]) == ["admin"]
    assert user_types_for(["testers", "admins"])[-1] == "admin"


def _row(app, params, email="a@example.org", user_type="tester", hit=False, err=None, ms=20000, bq=0.1, ai=0.2,
         ts=T, key="k1"):
    return {"timestamp": ts, "user_email": email, "user_type": user_type, "app_name": app, "parameters": params,
            "cache_hit": hit, "response_time_ms": ms, "bigquery_cost_usd": bq, "ai_cost_usd": ai,
            "error_message": err, "cache_key": key}


def test_summary_counts_people_counties_cache_and_costs():
    usage = [
        _row("lendsight", LS, hit=True, ms=1200, bq=0, ai=0),
        _row("bizsight", BZ, email="b@example.org"),
        _row("branchsight", BR, email="s@ncrc.org", user_type="staff", bq=0, ai=0),
        _row("bizsight", BZ, err="Reference a3f9c2e1", ms=None),
        _row("mergermeter", {}, user_type="admin"),   # not a Sight app: ignored
    ]
    cache = [
        {"cache_key": "k1", "app_name": "lendsight", "parameters": {"counties": "richmond city, virginia",
         "years": "2021,2022,2023,2024,2025", "revision": 1}, "created_at": T, "created_by_user_type": "admin",
         "last_accessed": T, "access_count": 3},
        {"cache_key": "k2", "app_name": "bizsight", "parameters": {"geoid5": "17031", "years": "2020,2024",
         "revision": monitor.REPORT_REVISIONS["bizsight"]}, "created_at": T, "created_by_user_type": "tester",
         "last_accessed": None, "access_count": 0},
    ]
    s = summarize(usage, cache, refusals=2, built_by={"k2": "b@example.org"})

    assert [r["result"] for r in s["feed"]] == ["From cache", "Built new", "Built new", "Failed"]
    assert s["feed"][0]["when"] == "Dec. 1, 3:12 pm"
    assert s["feed"][3]["note"] == "Reference a3f9c2e1" and s["feed"][3]["load"] == "—"

    people = {p["email"]: p for p in s["people"]}
    assert people["a@example.org"]["n"] == 2 and people["a@example.org"]["role"] == "Tester"
    assert people["a@example.org"]["lendsight"] == "Richmond city, VA"
    assert people["s@ncrc.org"]["role"] == "Staff"

    counties = {c["fips"]: c for c in s["counties"]}
    assert counties["51760"]["lendsight"] == 1 and counties["51760"]["branchsight"] == 1
    assert counties["51760"]["total"] == 2 and counties["51760"]["people"] == 2
    assert counties["17031"]["bizsight"] == 2

    cache_rows = {r["app"]: r for r in s["cache"]}
    assert cache_rows["LendSight"]["state_class"] == "is-stale"
    assert cache_rows["BizSight"]["state_class"] == "is-current" and cache_rows["BizSight"]["by"] == "b@example.org"
    assert cache_rows["LendSight"]["by"] == "Admin"
    assert s["cache_stale"] == 1

    costs = {c["app"]: c for c in s["costs"]}
    assert costs["BizSight"]["built"] == 1 and costs["BizSight"]["total"] == "$0.60"
    assert costs["LendSight"]["cached"] == 1
    assert costs["BranchSight"]["bq"] == "not recorded"

    health = {h["label"]: h for h in s["health"]}
    assert health["Refused sign-ins"]["value"] == "2" and health["Refused sign-ins"]["alert"]
    assert health["Failed reports"]["value"] == "1"
    assert health["Testers with a report"]["value"] == "2"


@pytest.fixture
def platform_app(monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    seen = {}

    def fake_load(since, groups, apps):
        seen.update(since=since, groups=list(groups), apps=list(apps))
        return summarize([_row("lendsight", LS)], [], 0, {})
    monkeypatch.setattr(monitor, "load_monitor", fake_load)
    app.seen = seen
    return app


def _client(app, role):
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_type"] = role
        s["firebase_user"] = {"uid": f"t-{role}", "email": "t@example.org", "email_verified": True}
    return c


def test_admin_gets_the_monitor_with_default_filters(platform_app):
    resp = _client(platform_app, "admin").get("/analytics/")
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Who is pulling what" in body and "Richmond city, VA" in body
    assert platform_app.seen == {"since": date(2026, 12, 1), "groups": ["testers", "staff"],
                                 "apps": ["lendsight", "bizsight", "branchsight"]}
    assert 'name="who" value="admins"' in body


def test_filters_come_from_the_query_string(platform_app):
    _client(platform_app, "admin").get("/analytics/?app=bizsight&who=admins&who=testers&since=2026-11-20")
    assert platform_app.seen == {"since": date(2026, 11, 20), "groups": ["admins", "testers"], "apps": ["bizsight"]}
    _client(platform_app, "admin").get("/analytics/?app=mergermeter&who=everyone&since=nope")
    assert platform_app.seen["apps"] == ["lendsight", "bizsight", "branchsight"]
    assert platform_app.seen["groups"] == ["testers", "staff"]


def test_csv_download(platform_app):
    resp = _client(platform_app, "admin").get("/analytics/monitor.csv")
    assert resp.status_code == 200 and resp.mimetype == "text/csv"
    assert "Richmond city, VA" in resp.get_data(as_text=True)


@pytest.mark.parametrize("role", ["staff", "tester"])
def test_only_admins(platform_app, role):
    for path in ("/analytics/", "/analytics/monitor.csv", "/analytics/legacy"):
        assert _client(platform_app, role).get(path).status_code in (302, 403), (role, path)


def test_load_failure_shows_a_message_not_an_error(platform_app, monkeypatch):
    def boom(*a):
        raise RuntimeError("bq down")
    monkeypatch.setattr(monitor, "load_monitor", boom)
    resp = _client(platform_app, "admin").get("/analytics/")
    assert resp.status_code == 200 and "could not be loaded" in resp.get_data(as_text=True)
    assert "bq down" not in resp.get_data(as_text=True)
