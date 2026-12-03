"""Staff tools and Admin tools (Jay, 2026-12-01).

Staff and senior_executive see the three Sight apps plus MergerMeter and
BranchMapper (Staff tools). Analytics, Administration, DotLender and
DataExplorer (Admin tools) and CommentMaker, JustPolicy, Redlining and
MemberView (no nav entry) are admin-only: not in the drawer, on /apps or in the
landing roster for anyone else, and their routes refuse every other role.
Checked on every deploy the matrix serves, with and without the testing overlay.
"""

import pytest

from justdata.main.auth import get_access_row, get_app_access
from justdata.shared.web.registry import resolve_registry

STAFF_TOOLS = ("mergermeter", "branchmapper")
ADMIN_ONLY = ("analytics", "admin", "dotlender", "dataexplorer",
              "commentmaker", "justpolicy", "redlining", "memberview")
PAGES = {"mergermeter": "/mergermeter/", "branchmapper": "/branchmapper/",
         "analytics": "/analytics/", "admin": "/admin/users",
         "dotlender": "/dotlender/", "dataexplorer": "/dataexplorer/",
         "commentmaker": "/commentmaker/", "justpolicy": "/justpolicy/",
         "redlining": "/redlining/", "memberview": "/memberview/"}
NAV_ADMIN_ONLY = ("analytics", "admin", "dotlender", "dataexplorer")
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
        s["firebase_user"] = {"tester_checked_at": 1, "uid": f"t-{user_type}", "email": "t@example.org", "email_verified": True}
    return client


def _keys(user_type):
    groups = resolve_registry(get_access_row, user_type, is_staff=True)
    return {i["key"] for g in groups for i in g["items"]}


@pytest.mark.parametrize("user_type", PLAIN_STAFF)
def test_plain_staff_cannot_see_or_open_admin_tools(platform_app, user_type):
    assert not _keys(user_type) & set(ADMIN_ONLY)
    for app_name in ADMIN_ONLY:
        assert get_app_access(app_name, user_type) == "hidden", app_name
    client = _client(platform_app, user_type)
    for path in ("/apps", "/"):
        html = client.get(path).get_data(as_text=True)
        for app_name in NAV_ADMIN_ONLY:
            assert f'data-card="{app_name}"' not in html, (path, app_name)
            assert f'data-app="{app_name}"' not in html, (path, app_name)
            assert f'href="{PAGES[app_name]}"' not in html, (path, app_name)
    for app_name in ADMIN_ONLY:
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


@pytest.mark.parametrize("method,path", (("get", "/dataexplorer/api/states"),
                                         ("get", "/analytics/api/summary")))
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


NON_ADMIN = ("public_registered", "member", "member_premium", "non_member_org",
             "tester", "staff", "senior_executive")


@pytest.mark.parametrize("user_type", NON_ADMIN)
def test_dataexplorer_refuses_every_non_admin_role(platform_app, user_type):
    """DataExplorer is out of the new JustData (Jay, 2026-11-13) and admin-only.
    Its matrix row once said 'full' for member_premium and non_member_org,
    behind the global staff gate and the testing overlay; pin the matrix and
    the outcome for every role, not just plain staff."""
    # The matrix itself says hidden, not only the gates in front of it.
    assert get_app_access("dataexplorer", user_type) == "hidden"
    client = _client(platform_app, user_type)
    for path in ("/dataexplorer/", "/dataexplorer/api/states"):
        resp = client.get(path)
        body = resp.get_data(as_text=True)
        refused = resp.status_code in (302, 401, 403) or (
            resp.status_code == 200 and 'alt="NCRC - National Community Reinvestment Coalition"' in body)
        assert refused, (user_type, path, resp.status_code)
    assert 'data-card="dataexplorer"' not in client.get("/apps").get_data(as_text=True)
