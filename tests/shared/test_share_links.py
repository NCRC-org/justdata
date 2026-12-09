"""Admin share links (shared/sharing): admin-only create and revoke, token reuse, the public
/s/<token> view without sign-in, the unavailable page, no BigQuery or AI from a visitor,
UTM links, social meta tags, usage events, and no owner identity on the public page."""
import json
import re
from datetime import timedelta
from unittest.mock import MagicMock
from urllib.parse import parse_qs, unquote, urlparse

import pytest

OWNER_UID, OWNER_EMAIL = "owner-uid-123", "owner.person@example.org"
ADMIN_UID, ADMIN_EMAIL = "admin-uid-1", "jay.admin@example.org"


def _race_rows():
    """Section 2 rows as lender_report_builder.py sends them: display strings, a "(%)" measure
    name on share rows, differences in percentage points with * when significant."""
    def row(metric, cells):
        out = {"Metric": metric}
        for year, (s, p, d) in zip(("2022", "2023", "2024"), cells):
            out.update({f"{year}_Subject": s, f"{year}_Peer": p, f"{year}_Diff": d,
                        f"{year}_Diff_Significant": d.endswith("*"), f"{year}_Diff_IsNegative": d.startswith("-"),
                        f"{year}_Diff_Tested": True})
        return out
    return [
        row("Total Loans", [("1,410", "52,300", "—"), ("1,122", "44,870", "—"), ("1,205", "47,915", "—")]),
        row("Hispanic (%)", [("2.1%", "3.4%", "-1.3pp*"), ("2.3%", "3.6%", "-1.3pp*"), ("2.6%", "3.9%", "-1.3pp*")]),
        row("Black (%)", [("31.5%", "38.2%", "-6.7pp*"), ("30.9%", "39.0%", "-8.1pp*"), ("32.4%", "39.6%", "-7.2pp*")]),
        row("White (%)", [("61.0%", "52.7%", "+8.3pp"), ("61.5%", "51.6%", "+9.9pp"), ("59.8%", "50.8%", "+9.0pp")]),
        row("Asian (%)", [("1.9%", "2.6%", "-0.7pp"), ("2.0%", "2.7%", "-0.7pp"), ("2.1%", "2.8%", "-0.7pp")]),
        row("Native American (%)", [("0.3%", "0.4%", "-0.1pp"), ("0.2%", "0.4%", "-0.2pp"), ("0.3%", "0.4%", "-0.1pp")]),
        row("Hawaiian/Pacific Islander (%)", [("0.1%", "0.1%", "0.0pp"), ("0.1%", "0.1%", "0.0pp"), ("0.1%", "0.2%", "-0.1pp")]),
        row("Multi-Racial (two or more races) (%)", [("0.9%", "1.1%", "-0.2pp"), ("1.0%", "1.2%", "-0.2pp"),
                                                     ("1.1%", "1.3%", "-0.2pp")]),
    ]


def _lender_result():
    report_data = {
        "years": [2022, 2023, 2024],
        "loan_purpose_over_time": [{"year": 2024, "Home Purchase": 10, "Refinance": 5, "Home Equity": 2}],
        "loan_amount_purpose_over_time": [{"year": 2024, "Home Purchase": 1e6, "Refinance": 5e5, "Home Equity": 2e5}],
        "top_metros": [{"cbsa_name": "Jackson, MS", "share_pct": 41.25, "all_loans": 1200, "home_purchase": 800,
                        "refinance": 300, "home_equity": 100, "row_type": "metro"},
                       {"cbsa_name": "Memphis, TN-MS-AR", "share_pct": 12.0, "all_loans": 350, "home_purchase": 200,
                        "refinance": 100, "home_equity": 50, "row_type": "metro"}],
        "section2": {"years": [2022, 2023, 2024], "by_purpose": {"all": {"loans_by_race_ethnicity": _race_rows()}}},
        "lender_background": None,
    }
    metadata = {"lender": {"name": "RENASANT BANK", "lei": "LEI123", "rssd": "1"},
                "years": [2022, 2023, 2024], "peer_count": 12, "markets_analyzed": []}
    return {"success": True, "report_data": report_data, "metadata": metadata}


def _lendsight_result():
    return {
        "report_data": {"demographic_overview": [{"Metric": "Total loans", "2024": 120}]},
        "ai_insights": {"key_findings": "Lending rose."},
        "metadata": {"counties": ["Montgomery County, Maryland"], "years": [2020, 2021, 2022, 2023, 2024],
                     "app_name": "lendsight", "loan_purpose": ["purchase"]},
    }


@pytest.fixture
def env(monkeypatch):
    """App with in-memory share and job stores, synchronous usage logging (captured),
    and BigQuery and AI wired to fail the test if a public route reaches them."""
    from justdata.apps.dataexplorer import job_store as js
    from justdata.main.app import create_app
    from justdata.shared.sharing import service, store

    store.set_share_store(store.InMemoryShareStore())
    js.set_job_store(js.InMemoryJobStore())
    service.clear_cache()
    service._visit_times.clear()

    logged = []

    def fake_log_usage(**kwargs):
        logged.append(kwargs)

    monkeypatch.setattr("justdata.shared.utils.analysis_cache.log_usage", fake_log_usage)
    monkeypatch.setattr(service, "_log_async", lambda *a: service._write_event(*a))

    app = create_app()
    app.config["TESTING"] = True
    yield {"app": app, "logged": logged}
    store.set_share_store(None)
    js.set_job_store(None)
    service.clear_cache()


def _client(app, user_type=None, uid=ADMIN_UID, email=ADMIN_EMAIL):
    client = app.test_client()
    if user_type:
        with client.session_transaction() as sess:
            sess["firebase_user"] = {"uid": uid, "email": email, "email_verified": True}
            sess["user_type"] = user_type
    return client


def _store_de_report(result=None, report_type="lender", days_left=90):
    from justdata.apps.dataexplorer.job_service import get_job_service, pack_result
    from justdata.apps.dataexplorer.job_store import DONE
    svc = get_job_service()
    rec = svc.new_record(OWNER_UID, "staff", report_type, {"lender": {"name": "x"}}, owner_email=OWNER_EMAIL)
    svc.store.create(rec)
    chunks, meta = pack_result(result or _lender_result())
    expires = svc.now() + timedelta(days=days_left)
    svc.store.put_result(rec["job_id"], rec["run_token"], chunks, expires)
    meta.update({"stored_at": svc.now(), "expires_at": expires, "token": rec["run_token"]})
    svc.store.update(rec["job_id"], {"status": DONE, "result": meta, "percent": 100})
    return rec["job_id"], expires


def _create(client, app_key, job_id):
    return client.post("/api/share/create", json={"app": app_key, "job_id": job_id})


@pytest.fixture
def no_bq_or_ai(monkeypatch):
    """Mocks that record any BigQuery or AI use; the test asserts they stayed unused."""
    mocks = {name: MagicMock(side_effect=AssertionError(f"{name} called")) for name in
             ("bq_client", "cache_bq_client", "ask_ai", "result_by_job", "ls_result", "bs_result", "br_result",
              "cached_result", "tract_context")}
    monkeypatch.setattr("justdata.shared.utils.bigquery_client.get_bigquery_client", mocks["bq_client"])
    monkeypatch.setattr("justdata.shared.utils.analysis_cache.get_bigquery_client", mocks["cache_bq_client"])
    monkeypatch.setattr("justdata.shared.utils.analysis_cache.get_analysis_result_by_job_id", mocks["result_by_job"])
    monkeypatch.setattr("justdata.shared.utils.analysis_cache.get_cached_result", mocks["cached_result"])
    monkeypatch.setattr("justdata.shared.analysis.ai_provider.ask_ai", mocks["ask_ai"])
    monkeypatch.setattr("justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id", mocks["ls_result"])
    monkeypatch.setattr("justdata.apps.bizsight.blueprint.get_analysis_result_by_job_id", mocks["bs_result"])
    monkeypatch.setattr("justdata.apps.branchsight.blueprint.get_analysis_result_by_job_id", mocks["br_result"])
    monkeypatch.setattr("justdata.apps.branchsight.data_utils.tract_context", mocks["tract_context"])
    return mocks


def _assert_unused(mocks):
    used = [name for name, m in mocks.items() if m.called]
    assert not used, f"public route reached: {used}"


# ---- admin only, on the server --------------------------------------------------

@pytest.mark.parametrize("user_type", [None, "staff", "senior_executive", "member"])
def test_non_admin_cannot_create_revoke_or_log(env, user_type):
    job_id, _ = _store_de_report()
    client = _client(env["app"], user_type, uid="someone", email="someone@example.org")
    for path, body in (("/api/share/create", {"app": "dataexplorer", "job_id": job_id}),
                       ("/api/share/revoke", {"app": "dataexplorer", "job_id": job_id}),
                       ("/api/share/event", {"token": "a" * 32, "channel": "copy"})):
        resp = client.post(path, json=body)
        assert resp.status_code in (401, 403), (user_type, path, resp.status_code)
    from justdata.shared.sharing.store import get_share_store
    assert get_share_store().find(f"dataexplorer:{job_id}") == []


def test_admin_revoke_after_staff_attempt_still_works(env):
    job_id, _ = _store_de_report()
    admin = _client(env["app"], "admin")
    token = _create(admin, "dataexplorer", job_id).get_json()["token"]
    staff = _client(env["app"], "staff", uid="s", email="s@example.org")
    assert staff.post("/api/share/revoke", json={"app": "dataexplorer", "job_id": job_id}).status_code == 403
    assert _client(env["app"]).get(f"/s/{token}").status_code == 200
    assert admin.post("/api/share/revoke", json={"app": "dataexplorer", "job_id": job_id}).get_json()["revoked"] == 1
    assert _client(env["app"]).get(f"/s/{token}").status_code == 410


# ---- tokens ----------------------------------------------------------------------

def test_token_created_then_reused(env):
    job_id, expires = _store_de_report()
    admin = _client(env["app"], "admin")
    first = _create(admin, "dataexplorer", job_id).get_json()
    assert first["success"] and not first["reused"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{22,}", first["token"])
    again = _create(admin, "dataexplorer", job_id).get_json()
    assert again["reused"] and again["token"] == first["token"]
    other = _create(_client(env["app"], "admin", uid="admin-2", email="a2@example.org"), "dataexplorer", job_id)
    assert other.get_json()["token"] != first["token"]
    from justdata.shared.sharing.store import get_share_store
    rec = get_share_store().get(first["token"])
    assert rec["title"] == "Lender Report: Renasant Bank"
    assert rec["created_by"] == ADMIN_UID and rec["revoked"] is False
    assert rec["expires_at"] == expires                       # lives as long as the stored report


def test_create_refuses_unknown_or_unfinished_report(env):
    admin = _client(env["app"], "admin")
    assert _create(admin, "dataexplorer", "nope").status_code == 404
    assert _create(admin, "mergermeter", "abc").status_code == 400


# ---- URLs --------------------------------------------------------------------------

def _query(url):
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def test_links_carry_utm_tags(env):
    job_id, _ = _store_de_report()
    body = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()
    token, links = body["token"], body["links"]
    assert set(links) == {"copy", "linkedin", "bluesky", "facebook", "x"}
    assert _query(links["copy"]) == {"utm_source": "copy", "utm_medium": "link",
                                     "utm_campaign": "justdata_share", "sid": token}
    assert links["copy"].startswith("http") and f"/s/{token}?" in links["copy"]

    li = _query(links["linkedin"])["url"]
    assert links["linkedin"].startswith("https://www.linkedin.com/sharing/share-offsite/?url=")
    assert _query(li) == {"utm_source": "linkedin", "utm_medium": "social", "utm_campaign": "justdata_share", "sid": token}
    fb = _query(links["facebook"])["u"]
    assert links["facebook"].startswith("https://www.facebook.com/sharer/sharer.php?u=")
    assert _query(fb)["utm_source"] == "facebook" and _query(fb)["utm_medium"] == "social"
    x = _query(links["x"])
    assert links["x"].startswith("https://x.com/intent/post?url=")
    blurb = "See how Renasant Bank's mortgage lending compares with its peers"
    assert _query(x["url"])["utm_source"] == "x" and x["text"] == blurb
    assert links["bluesky"].startswith("https://bsky.app/intent/compose?text=")
    text = unquote(links["bluesky"].split("text=", 1)[1])
    # The sentence, then the link (the tracked URL ends the post)
    assert text.startswith(blurb + " http") and "utm_source=bluesky" in text
    assert text.split(" ")[-1].startswith("http") and text.split(" ")[-1].endswith(f"sid={token}")
    # Copy is only the URL
    assert links["copy"] == text.split(" ")[-1].replace("utm_source=bluesky", "utm_source=copy").replace(
        "utm_medium=social", "utm_medium=link")


# ---- public view: DataExplorer ------------------------------------------------------

def test_public_dataexplorer_view_without_sign_in(env, no_bq_or_ai):
    job_id, _ = _store_de_report()
    token = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()["token"]
    env["logged"].clear()

    resp = _client(env["app"]).get(f"/s/{token}?utm_source=linkedin&utm_medium=social"
                                   f"&utm_campaign=justdata_share&sid={token}",
                                   headers={"Referer": "https://www.linkedin.com/feed/some/post?x=1"})
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    _assert_unused(no_bq_or_ai)

    # The report itself, read-only
    assert "de_lender_report.js" in html and 'id="deSection2"' in html
    assert "New analysis" not in html
    assert re.search(r'id="deExportXlsx" hidden', html)
    # Meta tags for social previews, and noindex
    head = html.split("</head>", 1)[0]
    for tag in ('property="og:title" content="Lender Report: Renasant Bank"', 'property="og:type" content="article"',
                'property="og:site_name" content="JustData by NCRC"', 'name="twitter:card" content="summary_large_image"',
                'property="og:image:width" content="1200"', 'property="og:image:height" content="630"',
                '<meta name="robots" content="noindex">'):
        assert tag in head, tag
    assert re.search(r'property="og:url" content="http[^"]*/s/' + re.escape(token) + '"', head)
    assert re.search(r'property="og:image" content="http[^"]*/s/' + re.escape(token) + r'/preview.png"', head)
    assert re.search(r'name="twitter:image" content="http[^"]*/s/' + re.escape(token) + r'/preview.png"', head)
    desc = re.search(r'property="og:description" content="([^"]+)"', head).group(1)
    assert desc == "See how Renasant Bank&#39;s mortgage lending compares with its peers"
    tw = re.search(r'name="twitter:description" content="([^"]+)"', head).group(1)
    assert tw == desc
    assert ("Shared JustData report. The data is from public HMDA, FDIC and CRA small business sources. "
            "Read the Methods section for definitions.") in html
    assert "1071" not in html.split("<main", 1)[0]
    assert resp.headers["X-Robots-Tag"] == "noindex"
    # No identity, account UI, setup or stored job id
    for absent in (OWNER_EMAIL, OWNER_UID, ADMIN_EMAIL, ADMIN_UID, job_id, "userMenuContainer", "Your reports",
                   "Your account", "Sign out", "js/auth.js", "loginModal", "share-menu", "Stop sharing"):
        assert absent not in html, absent

    # One visit row: event details in parameters_json, no IP, browser, user or full referrer
    assert len(env["logged"]) == 1
    row = env["logged"][0]
    assert row["app_name"] == "share" and row["job_id"] == job_id
    assert row["ip_address"] is None and row["user_agent"] is None
    assert row["user_id"] is None and row["user_email"] is None
    assert row["params"] == {"event": "share_visit", "utm_source": "linkedin", "utm_medium": "social",
                             "utm_campaign": "justdata_share", "token": token, "app": "dataexplorer",
                             "report_kind": "lender", "referrer_host": "www.linkedin.com", "preview_bot": False}
    assert "feed" not in json.dumps(row["params"])


def test_signed_in_visitor_sees_no_account_ui(env):
    job_id, _ = _store_de_report()
    token = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()["token"]
    html = _client(env["app"], "staff", uid="v", email="visitor@example.org").get(f"/s/{token}").get_data(as_text=True)
    assert "visitor@example.org" not in html and "userMenuContainer" not in html and "share-menu" not in html


# ---- public view: Sight apps --------------------------------------------------------

def test_public_lendsight_view_reads_snapshot_only(env, monkeypatch):
    stored = _lendsight_result()
    monkeypatch.setattr("justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id", lambda job_id: stored)
    admin = _client(env["app"], "admin")
    body = _create(admin, "lendsight", "ls-job-1").get_json()
    assert body["success"] and body["title"] == "LendSight Report: Montgomery County, Maryland"
    token = body["token"]
    # The admin's own report-data answer, for comparison
    expected = admin.get("/lendsight/report-data?job_id=ls-job-1").get_json()

    guards = {}
    for name, target in (("bq", "justdata.shared.utils.bigquery_client.get_bigquery_client"),
                         ("cache_bq", "justdata.shared.utils.analysis_cache.get_bigquery_client"),
                         ("ls_result", "justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id"),
                         ("ask_ai", "justdata.shared.analysis.ai_provider.ask_ai")):
        guards[name] = MagicMock(side_effect=AssertionError(name))
        monkeypatch.setattr(target, guards[name])

    visitor = _client(env["app"])
    page = visitor.get(f"/s/{token}")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert f'"baseUrl": "/s/{token}"' in html or f'baseUrl: "/s/{token}"' in html
    assert 'class="app-controls" aria-label="Analysis controls" hidden inert' in html
    assert 'data-export="xlsx"' not in html and 'data-export="pdf"' not in html
    assert "ls-job-1" not in html
    assert '<meta property="og:description" content="See mortgage lending in Montgomery County, MD">' in html
    assert '<meta name="twitter:description" content="See mortgage lending in Montgomery County, MD">' in html

    data = visitor.get(f"/s/{token}/report-data?job_id={token}")
    assert data.status_code == 200
    assert data.get_json() == {**expected, "narratives_pending": False, "narratives_orphaned": False}
    assert visitor.get(f"/s/{token}/report?job_id={token}").status_code == 302
    _assert_unused(guards)


def test_branchsight_geography_context_from_snapshot(env, monkeypatch):
    stored = {"report_data": {"raw_data": [{"geoid5": "24031"}], "summary": []}, "ai_insights": {},
              "metadata": {"counties": ["Montgomery County, Maryland"], "years": [2023, 2024], "app_name": "branchsight"}}
    monkeypatch.setattr("justdata.apps.branchsight.blueprint.get_analysis_result_by_job_id", lambda job_id: stored)
    monkeypatch.setattr("justdata.apps.branchsight.data_utils.tract_context", lambda g: {"groups": {"all": {"population": 5}}})
    token = _create(_client(env["app"], "admin"), "branchsight", "br-1").get_json()["token"]
    monkeypatch.setattr("justdata.apps.branchsight.data_utils.tract_context", MagicMock(side_effect=AssertionError))
    visitor = _client(env["app"])
    assert visitor.get(f"/s/{token}/geography-context/24031").get_json() == {"groups": {"all": {"population": 5}}}
    assert visitor.get(f"/s/{token}/geography-context/99999").status_code == 404


# ---- unavailable links --------------------------------------------------------------

def test_unknown_malformed_revoked_expired_and_purged(env, no_bq_or_ai):
    from justdata.apps.dataexplorer.job_service import get_job_service
    from justdata.shared.sharing import service
    from justdata.shared.sharing.store import get_share_store, utcnow
    visitor = _client(env["app"])

    for bad in ("x" * 32, "short", "bad%20token%3Cscript%3E"):
        resp = visitor.get(f"/s/{bad}")
        assert resp.status_code == 404
        assert "no longer available" in resp.get_data(as_text=True)

    # Revoked
    job_id, _ = _store_de_report()
    admin = _client(env["app"], "admin")
    no_bq_or_ai["bq_client"].side_effect = None     # creating may read; only the visits are checked
    token = _create(admin, "dataexplorer", job_id).get_json()["token"]
    admin.post("/api/share/revoke", json={"app": "dataexplorer", "job_id": job_id})
    resp = visitor.get(f"/s/{token}")
    assert resp.status_code == 410 and "no longer available" in resp.get_data(as_text=True)
    assert "userMenuContainer" not in resp.get_data(as_text=True)

    # Expired share record
    job2, _ = _store_de_report()
    token2 = _create(admin, "dataexplorer", job2).get_json()["token"]
    get_share_store().update(token2, {"expires_at": utcnow() - timedelta(seconds=1)})
    service.clear_cache()
    assert visitor.get(f"/s/{token2}").status_code == 410

    # Stored report purged (90-day retention): the job's result chunks are gone
    job3, _ = _store_de_report()
    token3 = _create(admin, "dataexplorer", job3).get_json()["token"]
    get_job_service().store.delete_result(job3)
    get_job_service()._forget(job3)
    service.clear_cache()
    assert visitor.get(f"/s/{token3}").status_code == 410
    # ... and nothing was queued or rebuilt
    assert get_job_service().store.get(job3)["status"] == "done"

    # Report past its own expiry
    job4, _ = _store_de_report(days_left=-1)
    assert _create(admin, "dataexplorer", job4).status_code == 404

    no_bq_or_ai["bq_client"].side_effect = AssertionError("bq_client called")
    no_bq_or_ai["bq_client"].reset_mock()
    _assert_unused(no_bq_or_ai)


def test_outdated_report_version_is_not_served_or_rerun(env, monkeypatch):
    from justdata.apps.dataexplorer.job_service import get_job_service
    from justdata.shared.sharing import service
    job_id, _ = _store_de_report()
    token = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()["token"]
    get_job_service().store.update(job_id, {"report_version": 0})
    service.clear_cache()
    assert _client(env["app"]).get(f"/s/{token}").status_code == 410
    assert get_job_service().store.get(job_id)["status"] == "done"


# ---- usage events --------------------------------------------------------------------

def test_share_click_logged(env):
    job_id, _ = _store_de_report()
    admin = _client(env["app"], "admin")
    token = _create(admin, "dataexplorer", job_id).get_json()["token"]
    env["logged"].clear()
    assert admin.post("/api/share/event", json={"token": token, "channel": "bluesky"}).status_code == 200
    assert admin.post("/api/share/event", json={"token": token, "channel": "myspace"}).status_code == 400
    assert len(env["logged"]) == 1
    row = env["logged"][0]
    assert row["app_name"] == "share" and row["user_type"] == "admin" and row["user_id"] == ADMIN_UID
    assert row["params"] == {"event": "share_click", "channel": "bluesky", "token": token,
                             "app": "dataexplorer", "report_kind": "lender"}


def test_visit_log_marks_preview_fetchers_and_unknown_sources(env):
    job_id, _ = _store_de_report()
    token = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()["token"]
    env["logged"].clear()
    _client(env["app"]).get(f"/s/{token}?utm_source=evil<script>", headers={"User-Agent": "LinkedInBot/1.0"})
    params = env["logged"][0]["params"]
    assert params["utm_source"] == "other" and params["preview_bot"] is True and params["referrer_host"] is None
    assert env["logged"][0]["user_agent"] is None


# ---- admin menu ----------------------------------------------------------------------

def test_share_menu_only_for_admins(env):
    job_id, _ = _store_de_report()
    admin_html = _client(env["app"], "admin").get(f"/dataexplorer/report/{job_id}").get_data(as_text=True)
    assert 'class="share-menu"' in admin_html and "Stop sharing" in admin_html and "js/share.js" in admin_html
    for label in ("Copy link", "LinkedIn", "Bluesky", "Facebook", "X (Twitter)"):
        assert label in admin_html
    assert 'rel="noopener noreferrer"' in admin_html
    staff_html = _client(env["app"], "staff", uid=OWNER_UID, email=OWNER_EMAIL).get(
        f"/dataexplorer/report/{job_id}").get_data(as_text=True)
    assert 'class="share-menu"' not in staff_html and "js/share.js" not in staff_html


def test_sight_toolbar_menu_for_admin_only(env):
    admin_html = _client(env["app"], "admin").get("/lendsight/").get_data(as_text=True)
    assert 'data-share-app="lendsight"' in admin_html
    staff_html = _client(env["app"], "staff", uid="s", email="s@example.org").get("/lendsight/").get_data(as_text=True)
    assert "share-menu" not in staff_html
    mm_html = _client(env["app"], "admin").get("/mergermeter/").get_data(as_text=True)
    assert 'data-share-app="mergermeter"' not in mm_html
