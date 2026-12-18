"""Tabs across the top of every Analytics page (Jay, 2026-12-04): Sight apps,
DataExplorer and Stored reports, the current one marked."""
import time
import pytest

from justdata.apps.analytics import dataexplorer_usage as deu
from justdata.apps.analytics import monitor
from justdata.apps.analytics import stored_reports as sr


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    from justdata.apps.analytics.bq import client as bqc
    from justdata.main.app import create_app
    monkeypatch.setattr(monitor, "load_monitor", lambda *a: monitor.summarize([], [], 0, {}))
    monkeypatch.setattr(deu, "load", lambda *a, **k: deu.summarize([]))
    monkeypatch.setattr(sr, "load_page", lambda *a, **k: {"raw": [], "built_by": {}, "total": 0, "page": 1, "pages": 1})
    monkeypatch.setattr(sr, "rows_of", lambda page: [])
    monkeypatch.setattr(bqc, "get_bigquery_client", lambda: None)
    a = create_app()
    a.config["TESTING"] = True
    return a


def _admin(app):
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_type"] = "admin"
        s["firebase_user"] = {"tester_checked_at": int(time.time()), "uid": "t-admin", "email": "t@example.org", "email_verified": True}
    return c


@pytest.mark.parametrize("path,current", [
    ("/analytics/", "Sight apps"),
    ("/analytics/dataexplorer", "DataExplorer"),
    ("/analytics/stored-reports", "Stored reports"),
])
def test_every_page_has_the_three_tabs_with_the_current_one_marked(app, path, current):
    body = _admin(app).get(path).get_data(as_text=True)
    assert 'aria-label="Analytics pages"' in body
    for href in ('href="/analytics/"', 'href="/analytics/dataexplorer"', 'href="/analytics/stored-reports"'):
        assert href in body, (path, href)
    tabs = body.split('aria-label="Analytics pages"')[1].split("</nav>")[0]
    assert tabs.count('aria-current="page"') == 1     # the site menu marks the page too
    marked = tabs.split('aria-current="page"')[1].split("</a>")[0]
    assert current in marked


def test_tabs_are_in_the_agreed_order(app):
    """Jay, 2026-12-18: Sight apps, DataExplorer, Pricing, Stored reports."""
    import re
    body = _admin(app).get("/analytics/").get_data(as_text=True)
    tabs = body.split('aria-label="Analytics pages"')[1].split("</nav>")[0]
    labels = [re.sub(r"<[^>]+>", "", t).strip() for t in re.findall(r"<a [^>]*class=\"tm-tab[^>]*>.*?</a>", tabs)]
    assert labels == ["Sight apps", "DataExplorer", "Pricing", "Stored reports"]
