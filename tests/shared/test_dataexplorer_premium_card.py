"""DataExplorer as the premium card (Jay, 2026-12-08).

Home page: four cards, DataExplorer last and marked premium, and no longer in
the staff tools section. Testing deploy: tester roles open DataExplorer through
the overlay. Other deploys: the ACCESS_MATRIX rows still hide it from every
non-staff role.
"""
import time
import re

import pytest

from justdata.main.auth import ACCESS_MATRIX, get_access_row, get_app_access
from justdata.main.auth.access_overlay import TESTER_ROLES
from justdata.shared.web.registry import NAV_GROUPS, resolve_registry

NON_STAFF = ("public_anonymous", "public_registered", "member", "member_premium",
             "non_member_org", "tester")
PURPOSE = "Create detailed reports of mortgage lending data for specific places or specific lenders."


def _app(env, monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", env)
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    return app


def _get(app, path, user_type):
    client = app.test_client()
    with client.session_transaction() as s:
        s["user_type"] = user_type
        s["firebase_user"] = {"tester_checked_at": int(time.time()), "uid": f"t-{user_type}",
                              "email": "t@example.org", "email_verified": True}
    resp = client.get(path)
    assert resp.status_code == 200, (path, user_type)
    return resp.get_data(as_text=True)


def _section(html, section_id):
    start = html.index(f'id="{section_id}"')
    return html[start:html.index("</section>", start)]


def _items(user_type):
    groups = resolve_registry(get_access_row, user_type,
                              is_staff=user_type in ("staff", "senior_executive", "admin"))
    return [(g["label"], i) for g in groups for i in g["items"] if i["key"] == "dataexplorer"]


def test_registry_has_one_premium_dataexplorer_entry_in_reports():
    found = [(g.label, e) for g in NAV_GROUPS for e in g.items if e.key == "dataexplorer"]
    assert len(found) == 1
    label, entry = found[0]
    assert label == "Reports" and entry.premium
    assert entry.purpose == PURPOSE
    assert entry.question == "How does one lender compare with its peers across every metro it serves?"
    assert [e.key for g in NAV_GROUPS if g.label == "Reports" for e in g.items][-1] == "dataexplorer"
    assert sum(e.premium for g in NAV_GROUPS for e in g.items) == 1


@pytest.mark.parametrize("user_type", TESTER_ROLES)
def test_testing_tester_roles_get_dataexplorer_full(monkeypatch, user_type):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    assert get_app_access("dataexplorer", user_type) == "full"


@pytest.mark.parametrize("env", [None, "staging", "production"])
@pytest.mark.parametrize("user_type", NON_STAFF)
def test_other_deploys_keep_dataexplorer_hidden_for_non_staff(monkeypatch, env, user_type):
    if env is None:
        monkeypatch.delenv("JUSTDATA_ENV", raising=False)
    else:
        monkeypatch.setenv("JUSTDATA_ENV", env)
    assert get_app_access("dataexplorer", user_type) == "hidden"
    assert get_access_row("dataexplorer") == ACCESS_MATRIX["dataexplorer"]
    assert _items(user_type) == []


@pytest.mark.parametrize("user_type", ("staff", "senior_executive", "admin"))
@pytest.mark.parametrize("env", ["testing", "staging"])
def test_staff_roles_still_open_dataexplorer(monkeypatch, env, user_type):
    monkeypatch.setenv("JUSTDATA_ENV", env)
    assert get_app_access("dataexplorer", user_type) == "full"


@pytest.mark.parametrize("user_type", ("staff", "senior_executive", "admin", "member", "tester"))
def test_dataexplorer_appears_once_in_drawer_data(monkeypatch, user_type):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    found = _items(user_type)
    assert len(found) == 1 and found[0][0] == "Reports"


@pytest.mark.parametrize("user_type", ("tester", "member", "staff", "senior_executive", "admin"))
def test_home_has_four_cards_dataexplorer_last_and_premium(monkeypatch, user_type):
    app = _app("testing", monkeypatch)
    cards = _section(_get(app, "/", user_type), "apps")
    assert re.findall(r'data-card="([a-z]+)"', cards) == ["lendsight", "bizsight", "branchsight", "dataexplorer"]
    assert cards.count("home-app--premium") == 1
    de = cards[cards.index('data-card="dataexplorer"'):]
    assert PURPOSE in de and "Open DataExplorer" in de and 'href="/dataexplorer"' in de
    assert cards.index("Premium</p>") < cards.index('data-card="dataexplorer"')
    assert 'aria-hidden="true"' in cards[cards.index("home-app-tab"):cards.index('data-card="dataexplorer"')]
    assert "County reports" in cards
    assert "DataExplorer covers a metro area or a lender across every market it serves." in cards
    assert "style=" not in cards


@pytest.mark.parametrize("user_type,signed_in", [("public_anonymous", False), ("public_registered", True)])
def test_home_premium_card_for_viewers_who_cannot_open_it(monkeypatch, user_type, signed_in):
    app = _app("testing", monkeypatch)
    client = app.test_client()
    with client.session_transaction() as s:
        s["user_type"] = user_type
        if signed_in:
            s["firebase_user"] = {"tester_checked_at": int(time.time()), "uid": "t", "email": "t@example.org", "email_verified": True}
    cards = _section(client.get("/").get_data(as_text=True), "apps")
    de = cards[cards.index('data-card="dataexplorer"'):]
    assert "home-app--premium" in cards
    assert 'href="/dataexplorer"' not in de
    assert ("openMemberRequestModal()" if signed_in else "openLoginModal()") in de


@pytest.mark.parametrize("user_type", ("staff", "senior_executive", "admin"))
def test_staff_section_no_longer_lists_dataexplorer(monkeypatch, user_type):
    app = _app("testing", monkeypatch)
    html = _get(app, "/", user_type)
    band = _section(html, "roster")
    assert "DataExplorer" not in band and 'data-card="dataexplorer"' not in band
    keys = re.findall(r'data-card="(\w+)"', band)
    assert keys == ["mergermeter", "branchmapper"] + (["analytics"] if user_type != "staff" else []) + \
        (["admin", "dotlender"] if user_type == "admin" else [])
    assert html.count('data-card="dataexplorer"') == 1


@pytest.mark.parametrize("user_type", ("tester", "staff"))
def test_drawer_and_launcher_list_dataexplorer_once_marked_premium(monkeypatch, user_type):
    app = _app("testing", monkeypatch)
    apps_html = _get(app, "/apps", user_type)
    assert apps_html.count('data-card="dataexplorer"') == 1
    assert apps_html.count('data-app="dataexplorer"') == 1
    assert 'home-chip--premium">Premium<' in apps_html
    assert PURPOSE in apps_html
    assert "Query the platform" not in apps_html
