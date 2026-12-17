"""Staff tools and Admin tools (Jay, 2026-12-01).

Staff and senior_executive see the three Sight apps plus MergerMeter,
BranchMapper and DataExplorer (Staff tools; DataExplorer since 2026-12-03).
Analytics, Administration and DotLender (Admin tools) and CommentMaker, JustPolicy, Redlining and
MemberView (no nav entry) are admin-only: not in the drawer, on /apps or in the
landing roster for anyone else, and their routes refuse every other role.
Checked on every deploy the matrix serves, with and without the testing overlay.
"""

import time
import os

import pytest

from justdata.main.auth import ACCESS_MATRIX, get_access_row, get_app_access
from justdata.main.auth.access_overlay import TESTER_ROLES
from justdata.shared.web.registry import resolve_registry

STAFF_TOOLS = ("mergermeter", "branchmapper", "dataexplorer")
ADMIN_ONLY = ("analytics", "admin", "dotlender",
              "commentmaker", "justpolicy", "redlining", "memberview")
PAGES = {"mergermeter": "/mergermeter/", "branchmapper": "/branchmapper/",
         "analytics": "/analytics/", "admin": "/admin/users",
         "dotlender": "/dotlender/", "dataexplorer": "/dataexplorer/",
         "commentmaker": "/commentmaker/", "justpolicy": "/justpolicy/",
         "redlining": "/redlining/", "memberview": "/memberview/"}
NAV_ADMIN_ONLY = ("analytics", "admin", "dotlender")
PLAIN_STAFF = ("staff", "senior_executive")


@pytest.fixture(params=("testing", "staging"))
def platform_app(request, monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", request.param)
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    return app


def _client(app, user_type):
    client = app.test_client()
    with client.session_transaction() as s:
        s["user_type"] = user_type
        s["firebase_user"] = {"tester_checked_at": int(time.time()), "uid": f"t-{user_type}", "email": "t@example.org", "email_verified": True}
    return client


def _keys(user_type):
    groups = resolve_registry(get_access_row, user_type, is_staff=True)
    return {i["key"] for g in groups for i in g["items"]}


def _admin_only_for(user_type):
    """Senior executives also open Analytics (Jay, 2026-12-03)."""
    drop = {"analytics"} if user_type == "senior_executive" else set()
    return [a for a in ADMIN_ONLY if a not in drop], [a for a in NAV_ADMIN_ONLY if a not in drop]


@pytest.mark.parametrize("user_type", PLAIN_STAFF)
def test_plain_staff_cannot_see_or_open_admin_tools(platform_app, user_type):
    admin_only, nav_admin_only = _admin_only_for(user_type)
    assert not _keys(user_type) & set(admin_only)
    for app_name in admin_only:
        assert get_app_access(app_name, user_type) == "hidden", app_name
    client = _client(platform_app, user_type)
    for path in ("/apps", "/"):
        html = client.get(path).get_data(as_text=True)
        for app_name in nav_admin_only:
            assert f'data-card="{app_name}"' not in html, (path, app_name)
            assert f'data-app="{app_name}"' not in html, (path, app_name)
            assert f'href="{PAGES[app_name]}"' not in html, (path, app_name)
    for app_name in admin_only:
        resp = client.get(PAGES[app_name])
        # 404: the app is not registered on this deploy, so there is nothing to open.
        assert resp.status_code in (302, 404), (app_name, resp.status_code)


@pytest.mark.parametrize("user_type", PLAIN_STAFF)
def test_plain_staff_get_the_staff_tools(platform_app, user_type):
    assert {"lendsight", "bizsight", "branchsight", *STAFF_TOOLS} <= _keys(user_type)
    for app_name in STAFF_TOOLS:
        assert get_app_access(app_name, user_type) == "full", app_name
    assert _client(platform_app, user_type).get("/mergermeter/").status_code == 200


def test_admin_keeps_everything(platform_app):
    assert set(STAFF_TOOLS) | set(NAV_ADMIN_ONLY) <= _keys("admin")
    for app_name in (*STAFF_TOOLS, *ADMIN_ONLY):
        assert get_app_access(app_name, "admin") == "full", app_name
    client = _client(platform_app, "admin")
    html = client.get("/apps").get_data(as_text=True)
    for app_name in (*STAFF_TOOLS, *NAV_ADMIN_ONLY):
        assert f'data-card="{app_name}"' in html, app_name
    for app_name in ("mergermeter", "dotlender", "admin"):
        assert client.get(PAGES[app_name]).status_code == 200, app_name


@pytest.mark.parametrize("method,path", (("get", "/analytics/api/summary"),))
def test_plain_staff_api_calls_are_refused(platform_app, method, path):
    resp = getattr(_client(platform_app, "staff"), method)(path, json={} if method == "post" else None)
    assert resp.status_code in (302, 403), resp.status_code


def test_tool_headings_by_role(platform_app):
    admin = _client(platform_app, "admin")
    staff = _client(platform_app, "staff")
    for path in ("/apps", "/"):
        html = admin.get(path).get_data(as_text=True)
        assert "Admin tools" in html and "Staff tools" in html, path
        html = staff.get(path).get_data(as_text=True)
        assert "Staff tools" in html and "Admin tools" not in html, path


NON_STAFF = ("public_registered", "member", "member_premium", "non_member_org", "tester")


@pytest.mark.parametrize("user_type", PLAIN_STAFF)
def test_dataexplorer_opens_for_staff(user_type):
    """DataExplorer joined Staff tools on 2026-12-03 (Jay)."""
    assert get_app_access("dataexplorer", user_type) == "full"


@pytest.mark.parametrize("user_type", NON_STAFF)
def test_dataexplorer_refuses_every_non_staff_role(platform_app, user_type):
    """Staff, senior executives and admins only. Its matrix row once said 'full'
    for member_premium and non_member_org, behind the global staff gate and the
    testing overlay; pin the matrix and the outcome for every other role."""
    # The matrix itself says hidden, not only the gates in front of it.
    assert ACCESS_MATRIX["dataexplorer"].get(user_type, "hidden") == "hidden"
    if os.getenv("JUSTDATA_ENV") == "testing":
        # Testing deploy only (Jay, 2026-12-08): tester roles open DataExplorer through
        # the overlay, and the public roles see it locked. See test_dataexplorer_premium_card.py.
        assert get_app_access("dataexplorer", user_type) == (
            "full" if user_type in TESTER_ROLES else "locked")
        return
    assert get_app_access("dataexplorer", user_type) == "hidden"
    client = _client(platform_app, user_type)
    for path in ("/dataexplorer/", "/dataexplorer/api/states"):
        resp = client.get(path)
        body = resp.get_data(as_text=True)
        refused = resp.status_code in (302, 401, 403) or (
            resp.status_code == 200 and 'alt="NCRC - National Community Reinvestment Coalition"' in body)
        assert refused, (user_type, path, resp.status_code)
    assert 'data-card="dataexplorer"' not in client.get("/apps").get_data(as_text=True)


def test_analytics_opens_for_senior_executives_not_staff():
    assert get_app_access("analytics", "senior_executive") == "full"
    assert get_app_access("analytics", "staff") == "hidden"
    assert "analytics" in _keys("senior_executive") and "analytics" not in _keys("staff")


def test_admin_set_senior_executive_survives_sign_in():
    """Admins mark senior leadership in Administration (Jay, 2026-12-03); a
    trusted @ncrc.org sign-in used to reset them to staff."""
    from justdata.main.auth import determine_user_type
    email = "leader@ncrc.org"  # not on any hard-coded list
    assert determine_user_type(email, True, current_type="senior_executive", auth_provider="google.com") == "senior_executive"
    assert determine_user_type(email, True, current_type="senior_executive", auth_provider="password") == "senior_executive"
    # An unverified password sign-in does not keep it.
    assert determine_user_type(email, False, current_type="senior_executive", auth_provider="password") == "public_registered"
    # Staff stays staff, and admin is never kept this way (ADMIN_EMAILS only).
    assert determine_user_type(email, True, current_type="staff", auth_provider="google.com") == "staff"
    assert determine_user_type(email, True, current_type="admin", auth_provider="google.com") == "staff"
