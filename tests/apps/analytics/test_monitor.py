"""Tester Monitor (analytics/monitor.py and the /analytics/ page).

The page reads the deploy's own logs; these tests feed plain rows, so no
BigQuery is needed. Rows below use the parameter shapes each Sight app logs on
the testing site (checked against cache_testing.usage_log, 2026-12-01).
"""
import time
from datetime import date, datetime, timezone

import pytest

from justdata.apps.analytics import monitor
from justdata.apps.analytics.monitor import counties_of, summarize, user_types_for, years_of

T = datetime(2026, 12, 1, 20, 12, tzinfo=timezone.utc)   # 3:12 pm ET
T_MEASURED = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc)   # after costs were measured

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
    assert counties_of("bizsight", {"geoid5": "17031", "revision": 2}) == [("Cook County, IL", "17031")]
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


def test_summary_counts_people_counties_and_cache():
    usage = [
        _row("lendsight", LS, hit=True, ms=1200, bq=0, ai=0),
        _row("bizsight", BZ, email="b@example.org", ts=T_MEASURED),
        _row("branchsight", BR, email="s@ncrc.org", user_type="staff", bq=0.04, ai=0.09, ts=T_MEASURED),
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
    assert people["a@example.org"]["n"] == 2 and people["a@example.org"]["role"] == "Early access user"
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

    assert "costs" not in s        # cost lives on the Pricing tab only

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
        s["firebase_user"] = {"tester_checked_at": int(time.time()), "uid": f"t-{role}", "email": "t@example.org", "email_verified": True}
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
    for path in ("/analytics/", "/analytics/monitor.csv", "/analytics/legacy",
                 "/analytics/stored-reports", "/analytics/stored-reports.csv"):
        assert _client(platform_app, role).get(path).status_code in (302, 403), (role, path)


def test_load_failure_shows_a_message_not_an_error(platform_app, monkeypatch):
    def boom(*a):
        raise RuntimeError("bq down")
    monkeypatch.setattr(monitor, "load_monitor", boom)
    resp = _client(platform_app, "admin").get("/analytics/")
    assert resp.status_code == 200 and "could not be loaded" in resp.get_data(as_text=True)
    assert "bq down" not in resp.get_data(as_text=True)


# ---- Stored reports: summary, search, paging, export ----

from justdata.apps.analytics import stored_reports as sr   # noqa: E402


def test_stored_summary_counts_the_whole_cache():
    cur = monitor.REPORT_REVISIONS["bizsight"]
    old = T.replace(day=1, hour=12)
    s = sr.summarize_stored([
        {"app_name": "bizsight", "revision": cur, "n": 40, "oldest": old, "newest": T},
        {"app_name": "bizsight", "revision": cur - 1, "n": 5, "oldest": old, "newest": old},
        {"app_name": "bizsight", "revision": None, "n": 2, "oldest": old, "newest": old},   # unversioned: current
        {"app_name": "mergermeter", "revision": 1, "n": 99, "oldest": old, "newest": T},    # not a Sight app
    ])
    assert s["total"] == 47 and s["stale"] == 5
    assert s["apps"] == [{"app": "BizSight", "n": 47, "stale": 5}]
    assert s["newest"] == "Dec. 1, 3:12 pm" and s["oldest"].startswith("Dec. 1")
    assert sr.summarize_stored([]) == {"total": 0, "stale": 0, "apps": [], "oldest": "", "newest": ""}


def test_search_matches_names_and_fips():
    import re
    pattern, capped = sr.search_pattern("Cook")
    assert not capped and pattern
    # LendSight/BranchSight store the name, BizSight only the FIPS code.
    assert re.search(pattern, '{"counties":"cook county, illinois"}')
    assert re.search(pattern, '{"geoid5":"17031","years":"2020"}')
    assert not re.search(pattern, '{"geoid5":"117031"}')          # not inside a longer number
    code, _ = sr.search_pattern("17031")
    assert re.search(code, '{"county_data":{"geoid5":"17031"}}') and not re.search(code, '{"geoid5":"17032"}')
    assert sr.search_pattern("   ") == (None, False)
    # Regex characters typed in the box are text, not syntax.
    pattern, _ = sr.search_pattern("a.b(")
    assert re.search(pattern, "xa.b(y") and not re.search(pattern, "xaxb(y")
    _, capped = sr.search_pattern("county")
    assert capped


def test_where_clause_binds_every_value():
    where, values, _ = sr._where(["bizsight"], "x'; DROP TABLE t; --", "old")
    assert "DROP" not in where and "bizsight" not in where
    assert "@pattern" in where and "@apps" in where and "@sr0" in where
    assert values["apps"] == ["bizsight"] and "drop table" in values["pattern"]
    where_all, values_all, _ = sr._where(list(monitor.SIGHT_APPS), "", "all")
    assert where_all == "app_name IN UNNEST(@apps)" and set(values_all) == {"apps"}
    assert sr._where(["lendsight"], "", "current")[0].count("NOT COALESCE") == 1


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def result(self):
        return [type("R", (), {"items": lambda self, r=r: r.items(), "__getitem__": lambda self, k, r=r: r[k]})()
                for r in self.rows]


def test_load_page_pages_in_the_query(monkeypatch):
    from justdata.apps.analytics.bq import client as bqc
    calls = []

    def fake_run(client, sql, values=None):
        calls.append((sql, values))
        if "analysis_cache" in sql:
            return _Rows([{"cache_key": "k1", "app_name": "bizsight", "parameters": '{"geoid5":"17031"}',
                           "created_at": T, "created_by_user_type": "tester", "last_accessed": None,
                           "access_count": 0, "expires_at": None, "total": 61}])
        return _Rows([{"cache_key": "k1", "email": "b@example.org"}])
    monkeypatch.setattr(bqc, "run_query", fake_run)

    page = sr.load_page(None, "justdata-ncrc.cache_testing", ["bizsight"], q="cook", version="current", page=3)
    sql, values = calls[0]
    assert "LIMIT @limit OFFSET @offset" in sql and values["limit"] == 25 and values["offset"] == 50
    assert page["total"] == 61 and page["pages"] == 3 and page["page"] == 3
    assert calls[1][1] == {"keys": ["k1"]}
    row = sr.rows_of(page)[0]
    assert row["county"] == "Cook County, IL" and row["by"] == "b@example.org"


def test_stored_pages_and_export(platform_app, monkeypatch):
    from justdata.apps.analytics.bq import client as bqc
    seen = {}

    def fake_page(client, ds, apps, q="", version="all", page=1, size=sr.PAGE_SIZE):
        seen.update(ds=ds, apps=apps, q=q, version=version, page=page, size=size)
        return {"raw": [{"cache_key": "k1", "app_name": "lendsight", "parameters": LS, "created_at": T,
                         "created_by_user_type": "tester", "access_count": 2}],
                "built_by": {}, "total": 61, "page": page, "size": size, "pages": 3, "capped": False}
    monkeypatch.setattr(sr, "load_page", fake_page)
    monkeypatch.setattr(bqc, "get_bigquery_client", lambda: None)

    body = _client(platform_app, "admin").get("/analytics/stored-reports?app=lendsight&q=Richmond&page=2&version=old"
                                              ).get_data(as_text=True)
    assert seen == {"ds": "justdata-ncrc.cache_testing", "apps": ["lendsight"], "q": "Richmond",
                    "version": "old", "page": 2, "size": 25}
    assert "61 matches, page 2 of 3" in body and "Richmond city, VA" in body and "page=3" in body

    _client(platform_app, "admin").get("/analytics/stored-reports?app=nope&version=bogus&page=-4")
    assert seen["apps"] == ["lendsight", "bizsight", "branchsight"] and seen["version"] == "all" and seen["page"] == 1

    resp = _client(platform_app, "admin").get("/analytics/stored-reports.csv?q=Richmond")
    assert resp.mimetype == "text/csv" and seen["size"] == sr.CSV_MAX and seen["page"] == 1
    text = resp.get_data(as_text=True)
    assert text.splitlines()[0].startswith("App,County") and "Richmond city, VA" in text


def test_monitor_shows_the_stored_summary_collapsed_at_the_bottom(platform_app):
    body = _client(platform_app, "admin").get("/analytics/").get_data(as_text=True)
    cache = body[body.index('id="h-cache"'):]
    assert '<details class="tm-details">' in cache and 'tm-details" open' not in cache
    assert "What it costs" not in body
    assert "search all" in body


def test_is_estimate():
    assert monitor.is_estimate(_row("lendsight", LS, bq=0.5, ai=0.1, ts=T))
    assert monitor.is_estimate(_row("mergermeter", {}, bq=3.0, ai=0.5, ts=T_MEASURED))
    assert not monitor.is_estimate(_row("lendsight", LS, bq=0.0, ai=0.0, ts=T_MEASURED))


def test_build_just_after_the_cost_deploy_counts_as_measured():
    just_after = datetime(2026, 12, 2, 1, 31, tzinfo=timezone.utc)   # 8:31 pm ET on Dec 1
    assert not monitor.is_estimate(_row("lendsight", LS, bq=0.011, ai=0.054, ts=just_after))
    # The same moment with the old flat guess is still an estimate.
    assert monitor.is_estimate(_row("lendsight", LS, bq=2.0, ai=0.3, ts=just_after))


# ---- Simple view: 10 newest reports, collapsible, no cost ----

def test_page_shows_only_the_10_newest_reports_in_a_collapsible(platform_app, monkeypatch):
    from datetime import timedelta
    rows = [_row("lendsight", LS, email=f"user{i:02d}@example.org", ts=T_MEASURED + timedelta(minutes=i))
            for i in range(14)]
    rows.reverse()   # order in the input must not matter
    monkeypatch.setattr(monitor, "load_monitor", lambda since, groups, apps: summarize(rows, [], 0, {}))
    body = _client(platform_app, "admin").get("/analytics/").get_data(as_text=True)
    feed = body[body.index('id="h-feed"'):body.index('id="h-people"')]
    assert feed.count("@example.org") == 10
    assert "user13@example.org" in feed and "user04@example.org" in feed and "user03@example.org" not in feed
    assert "<details" in feed and "<summary>" in feed and "10 of 14 reports" in feed
    assert 'id="h-cost"' not in body
    assert body.index('id="h-health"') < body.index('id="h-feed"')
    # The CSV and the counts still cover every report.
    assert len(summarize(rows, [], 0, {})["feed"]) == 14


# ---- Cost is on the Pricing tab only; tables stay short as volume grows (Jay, 2026-12-18) ----

def _many_people_rows(n_people=14, n_counties=14):
    from datetime import timedelta
    rows = []
    for i in range(n_people):
        for k in range(i + 1):                       # person i has i + 1 reports, so most active is the last one
            rows.append(_row("lendsight", LS, email=f"user{i:02d}@example.org", ts=T_MEASURED + timedelta(minutes=i * 20 + k)))
    return rows


def test_people_table_is_the_top_10_most_active_and_the_full_list_is_kept():
    s = summarize(_many_people_rows(), [], 0, {})
    assert len(s["people"]) == 14 and len(s["people_top"]) == monitor.TOP_LIMIT == 10
    assert s["people_top"][0]["email"] == "user13@example.org"
    assert [p["n"] for p in s["people_top"]] == sorted((p["n"] for p in s["people_top"]), reverse=True)
    assert "user03@example.org" not in {p["email"] for p in s["people_top"]}


def test_counties_table_is_the_top_10_most_requested():
    usage = []
    for i in range(13):
        params = {"counties": f"{i:02d} county, virginia", "years": "2021,2025"}
        usage += [_row("lendsight", params) for _ in range(13 - i)]
    s = summarize(usage, [], 0, {})
    assert len(s["counties"]) == 13 and len(s["counties_top"]) == 10
    totals = [c["total"] for c in s["counties_top"]]
    assert totals == sorted(totals, reverse=True)


def test_page_has_no_cost_and_no_former_dashboard_text_and_links_the_full_downloads(platform_app, monkeypatch):
    rows = _many_people_rows()
    monkeypatch.setattr(monitor, "load_monitor", lambda since, groups, apps: summarize(rows, [], 0, {}))
    body = _client(platform_app, "admin").get("/analytics/").get_data(as_text=True)
    assert "former dashboard" not in body and "/analytics/legacy" not in body
    for word in ("What it costs", "BigQuery", "Per new report", "$0."):
        assert word not in body, word
    people = body[body.index('id="h-people"'):body.index('id="h-counties"')]
    assert people.count("@example.org") == 10
    assert "The 10 most active of 14 people" in people and "/analytics/monitor-people.csv" in people
    assert "/analytics/monitor-counties.csv" in body


def test_people_and_counties_csv_have_everyone(platform_app, monkeypatch):
    rows = _many_people_rows()
    monkeypatch.setattr(monitor, "load_monitor", lambda since, groups, apps: summarize(rows, [], 0, {}))
    c = _client(platform_app, "admin")
    people = c.get("/analytics/monitor-people.csv")
    assert people.mimetype == "text/csv"
    text = people.get_data(as_text=True)
    assert text.splitlines()[0].startswith("Email,Role,LendSight counties") and text.count("@example.org") == 14
    counties = c.get("/analytics/monitor-counties.csv").get_data(as_text=True)
    assert counties.splitlines()[0].startswith("County,FIPS,LendSight")
    assert "cost" not in counties.lower() and "cost" not in text.lower()


def test_the_new_downloads_need_the_same_access_as_the_page(platform_app):
    for role in ("staff", "tester"):
        for path in ("/analytics/monitor-people.csv", "/analytics/monitor-counties.csv"):
            assert _client(platform_app, role).get(path).status_code in (302, 403), (role, path)
