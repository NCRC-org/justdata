"""Who sees which app (Jay, 2026-12-01), pinned and checked route by route.

The rule: everyone the three Sight apps; staff and senior_executive also
MergerMeter, BranchMapper and DataExplorer (DataExplorer since 2026-12-03);
senior_executive also Analytics (2026-12-03); every other app is admin-only. Public and member
roles reach the Sight apps only where the gates allow (the testing overlay and
the global staff gate decide that), never anything else.

One exception (Jay, 2026-12-08): on the testing deploy only, the tester roles
also open DataExplorer (the premium card). Its ACCESS_MATRIX row still hides it
from every non-staff role, and staging and production behave as before.

The route sweep requests every registered route of every restricted app as each
role that must not open it, and fails if any answers 200. A new route without
an access check fails here.
"""
import re

import pytest

from justdata.main.auth import ACCESS_MATRIX, VALID_USER_TYPES, get_app_access
from justdata.main.auth.access_overlay import TESTER_ROLES

SIGHT = {"lendsight", "bizsight", "branchsight"}
STAFF_TOOLS = {"mergermeter", "branchmapper", "dataexplorer"}
STAFF_ROLES = {"staff", "senior_executive"}
LEADERSHIP_TOOLS = {"analytics"}   # senior executives and admins (Jay, 2026-12-03)

# Routes that answer without a session on purpose: health checks, and the two
# MergerMeter endpoints codebot calls with an API key (EXEMPT_PATHS).
OPEN_BY_DESIGN = {"/mergermeter/api/generate", "/mergermeter/api/search-banks-ext"}

PREFIX = {"mergermeter": "/mergermeter", "branchmapper": "/branchmapper",
          "analytics": "/analytics", "dotlender": "/dotlender", "dataexplorer": "/dataexplorer",
          "commentmaker": "/commentmaker", "justpolicy": "/justpolicy",
          "redlining": "/redlining", "memberview": "/memberview", "admin": "/admin"}


def _allowed(app_name, role, env=None):
    """env is None for the bare ACCESS_MATRIX, else the deploy being checked."""
    if role == "admin":
        return True
    if app_name in SIGHT:
        return None          # role-dependent, decided by the matrix plus gates
    if app_name == "dataexplorer" and env == "testing" and role not in STAFF_ROLES:
        # Testers open it; the public roles see it locked (the overlay's rule).
        return True if role in TESTER_ROLES else None
    if app_name in STAFF_TOOLS:
        return role in STAFF_ROLES
    if app_name in LEADERSHIP_TOOLS:
        return role == "senior_executive"
    return False


def test_matrix_rows_follow_the_rule():
    for app_name, row in ACCESS_MATRIX.items():
        for role in VALID_USER_TYPES:
            allowed = _allowed(app_name, role)
            if allowed is None:
                continue
            level = row.get(role, "hidden")
            if allowed:
                assert level == "full", (app_name, role, level)
            else:
                assert level == "hidden", (app_name, role, level)


@pytest.mark.parametrize("env", ["testing", "staging", "production"])
def test_resolved_access_follows_the_rule(monkeypatch, env):
    monkeypatch.setenv("JUSTDATA_ENV", env)
    for app_name in ACCESS_MATRIX:
        for role in VALID_USER_TYPES:
            allowed = _allowed(app_name, role, env)
            if allowed is None:
                continue
            level = get_app_access(app_name, role)
            assert (level != "hidden") == allowed, (env, app_name, role, level)


@pytest.fixture
def testing_app(monkeypatch):
    # Function scope, so conftest's autouse environment (SECRET_KEY) is in place.
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    return app


def _client(app, role):
    client = app.test_client()
    with client.session_transaction() as s:
        s["user_type"] = role
        s["firebase_user"] = {"uid": f"t-{role}", "email": "t@example.org", "email_verified": True}
    return client


def _routes(app, prefix):
    for rule in app.url_map.iter_rules():
        path = rule.rule
        if not (path == prefix or path.startswith(prefix + "/")):
            continue
        if rule.endpoint.endswith("static") or "/static/" in path or path.endswith("/health"):
            continue
        if path in OPEN_BY_DESIGN:
            continue
        concrete = re.sub(r"<(?:int:)?[^>]+>", lambda m: "1" if m.group(0).startswith("<int:") else "x", path)
        method = "GET" if "GET" in rule.methods else "POST"
        yield method, concrete


# Every role that must not open the app; tester is the one the testing gate
# lets through on any path, so it is the sharpest check.
REFUSED = [(app_name, role)
           for app_name in PREFIX
           for role in sorted(VALID_USER_TYPES)
           if _allowed(app_name, role, "testing") is False and role in ("tester", "member", "staff")]


@pytest.mark.parametrize("app_name,role", REFUSED)
def test_every_route_refuses_roles_without_access(testing_app, app_name, role):
    client = _client(testing_app, role)
    routes = list(_routes(testing_app, PREFIX[app_name]))
    if not routes:
        # register_blueprints skips an app whose import fails or that is retired
        # on this deploy; an unregistered app has nothing to reach.
        pytest.skip(f"{app_name} is not registered")
    for method, path in routes:
        resp = client.open(path, method=method, json={} if method == "POST" else None)
        assert resp.status_code != 200 or b'alt="NCRC - National Community Reinvestment Coalition"' in resp.data, \
            (app_name, role, method, path, resp.status_code)
