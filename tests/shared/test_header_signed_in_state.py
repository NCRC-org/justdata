"""Header account state is drawn on the server (2026-12-08).

The header used to render "Sign in" and hide the account menu in the HTML, then
auth.js swapped them once /api/auth/status answered. Under load that took many
seconds and signed-in users looked signed out. The server now draws the right
side from the session, and auth.js keeps updating it after load.

Covers the three states (signed out, administrator, tester on the testing
deploy) on every page type that includes partials/_header.html, plus the auth.js
rules that stop the header flashing the wrong state.
"""

import time
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

AUTH_JS = Path(__file__).resolve().parents[2] / "justdata/shared/web/static/js/auth.js"

USER_MENU_RE = re.compile(r'<div id="userMenuContainer"[^>]*>')
LOGIN_BTN_RE = re.compile(r'<button[^>]*id="loginBtn"[^>]*>')
EMAIL_RE = re.compile(r'<span id="userEmail"[^>]*>([^<]*)</span>')
ROLE_RE = re.compile(r'<span id="userTypeBadge"[^>]*>([^<]*)</span>')
AVATAR_RE = re.compile(r'<img id="userAvatar"[^>]*>')
NAV_USER_RE = re.compile(r'<div class="nav-sidebar-user"[^>]*>')

# Home, shell pages, app landing pages, account and admin.
PAGES = ["/", "/apps", "/about", "/contact", "/account",
         "/bizsight/", "/lendsight/", "/branchsight/", "/dataexplorer/"]

# name, user_type, email, picture, JUSTDATA_ENV, expected role text
SIGNED_IN = [
    ("admin", "admin", "admin@ncrc.org", "", None, "Administrator"),
    ("tester", "tester", "tester@example.org", "https://example.org/p.png", "testing", "Early access user"),
]


def _app(monkeypatch, env):
    if env:
        monkeypatch.setenv("JUSTDATA_ENV", env)
    else:
        monkeypatch.delenv("JUSTDATA_ENV", raising=False)
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    return app


def _client(app, user_type=None, email=None, picture=""):
    client = app.test_client()
    if user_type:
        with client.session_transaction() as s:
            s["user_type"] = user_type
            s["firebase_user"] = {"uid": "u1", "email": email, "email_verified": True,
                                  "picture": picture, "tester_checked_at": int(time.time())}
    return client


def _page(client, path, ok=(200,)):
    resp = client.get(path)
    assert resp.status_code in ok, (path, resp.status_code)
    return resp.get_data(as_text=True)


def _is_hidden(tag):
    return bool(re.search(r"\shidden(\s|>|=)", tag))


@pytest.mark.parametrize("path", PAGES)
def test_signed_out_header_shows_sign_in_and_hides_account_menu(monkeypatch, path):
    html = _page(_client(_app(monkeypatch, None)), path, ok=(200, 401))  # 401: the signed-out restricted page
    assert _is_hidden(USER_MENU_RE.search(html).group(0))
    assert not _is_hidden(LOGIN_BTN_RE.search(html).group(0))
    assert EMAIL_RE.search(html).group(1) == ""
    assert ROLE_RE.search(html).group(1) == ""
    assert _is_hidden(AVATAR_RE.search(html).group(0))
    assert _is_hidden(NAV_USER_RE.search(html).group(0))


@pytest.mark.parametrize("case", SIGNED_IN, ids=[c[0] for c in SIGNED_IN])
@pytest.mark.parametrize("path", PAGES)
def test_signed_in_header_shows_account_menu_and_hides_sign_in(monkeypatch, case, path):
    _, user_type, email, picture, env, role = case
    html = _page(_client(_app(monkeypatch, env), user_type, email, picture), path)
    assert not _is_hidden(USER_MENU_RE.search(html).group(0))
    assert _is_hidden(LOGIN_BTN_RE.search(html).group(0))
    assert EMAIL_RE.search(html).group(1) == email
    assert ROLE_RE.search(html).group(1) == role
    assert _is_hidden(AVATAR_RE.search(html).group(0)) == (not picture)
    assert not _is_hidden(NAV_USER_RE.search(html).group(0))


def test_admin_page_renders_signed_in_header(monkeypatch):
    html = _page(_client(_app(monkeypatch, None), "admin", "admin@ncrc.org"), "/admin/users")
    assert not _is_hidden(USER_MENU_RE.search(html).group(0))
    assert _is_hidden(LOGIN_BTN_RE.search(html).group(0))
    assert ROLE_RE.search(html).group(1) == "Administrator"


def test_report_page_layout_renders_signed_in_header(monkeypatch):
    """Report templates extend base_app.html, which includes the same partial.
    They need analysis data to render, so a bare child of base_app stands in."""
    from flask import render_template_string, session
    app = _app(monkeypatch, None)
    with app.test_request_context("/lendsight/report"):
        session["user_type"] = "admin"
        session["firebase_user"] = {"uid": "u1", "email": "admin@ncrc.org"}
        html = render_template_string('{% extends "base_app.html" %}')
    assert not _is_hidden(USER_MENU_RE.search(html).group(0))
    assert _is_hidden(LOGIN_BTN_RE.search(html).group(0))
    assert EMAIL_RE.search(html).group(1) == "admin@ncrc.org"


def test_email_is_escaped(monkeypatch):
    html = _page(_client(_app(monkeypatch, None), "admin", 'a"<b>@ncrc.org'), "/")
    assert '<b>' not in EMAIL_RE.search(html).group(0)


def test_header_adds_no_inline_styles():
    text = (AUTH_JS.parents[2] / "templates/partials/_header.html").read_text(encoding="utf-8")
    assert len(re.findall(r'style="', text)) <= 4


# ---------------------------------------------------------------------------
# auth.js: no flash of the wrong state
# ---------------------------------------------------------------------------

HARNESS = r"""
const vm = require('vm');
const src = require('fs').readFileSync(process.argv[1], 'utf8');
const c = JSON.parse(process.argv[2]);
const els = {};
for (const id of ['loginBtn', 'userMenuContainer', 'userEmail', 'userTypeBadge', 'userAvatar', 'logoutBtn']) {
  els[id] = { hidden: false, style: {}, textContent: '' };
}
els.loginBtn.hidden = c.headerSignedIn;
els.userMenuContainer.hidden = !c.headerSignedIn;
const sandbox = {
  console: { log() {}, warn() {}, error() {} },
  document: { addEventListener() {}, getElementById: id => els[id] || null },
  sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  fetch: async () => { if (c.statusFails) throw new Error('down'); return { json: async () => c.status }; },
  firebase: undefined,
  Date, JSON, Number, String, Promise,
};
sandbox.window = sandbox;
sandbox.window.location = { pathname: '/', reload() {} };
vm.createContext(sandbox);
vm.runInContext(src, sandbox);
vm.runInContext(c.step, sandbox);
Promise.resolve(vm.runInContext("globalThis.__p", sandbox)).then(() => process.stdout.write(JSON.stringify({
  loginHidden: els.loginBtn.hidden, menuHidden: els.userMenuContainer.hidden,
  email: els.userEmail.textContent, role: els.userTypeBadge.textContent,
})));
"""

STATUS_IN = {"authenticated": True, "user": {"email": "a@ncrc.org", "uid": "u"}, "user_type": "admin"}
STATUS_OUT = {"authenticated": False, "user": None, "user_type": "public_anonymous"}

pytestmark_node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

# Runs the DOMContentLoaded handler auth.js registers: status check, then Firebase.
RUN_LOAD = """
let __load;
document.addEventListener = (n, f) => { if (n === 'DOMContentLoaded') __load = f; };
"""


def _run_js(**case):
    case.setdefault("headerSignedIn", True)
    case.setdefault("statusFails", False)
    # Re-register the handler on a fresh sandbox: load auth.js, then fire it.
    harness = HARNESS.replace(
        "vm.runInContext(src, sandbox);",
        "let __load; sandbox.document.addEventListener = (n, f) => { if (n === 'DOMContentLoaded') __load = f; };\n"
        "vm.runInContext(src, sandbox);\n"
        "sandbox.__fire = async () => { if (__load) await __load(); };",
    )
    proc = subprocess.run(["node", "-e", harness, str(AUTH_JS), json.dumps(case)],
                          capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


@pytestmark_node
def test_firebase_reporting_no_user_does_not_blank_a_header_the_server_drew_signed_in():
    out = _run_js(status=STATUS_IN, step="""
        globalThis.__p = (async () => { await globalThis.__fire(); await handleAuthStateChange(null); })();
    """)
    assert out["loginHidden"] is True and out["menuHidden"] is False


@pytestmark_node
def test_firebase_no_user_still_signs_the_header_out_when_server_saw_no_session():
    out = _run_js(status=STATUS_OUT, headerSignedIn=False, step="""
        globalThis.__p = (async () => { await globalThis.__fire(); await handleAuthStateChange(null); })();
    """)
    assert out["loginHidden"] is False and out["menuHidden"] is True


@pytestmark_node
def test_expired_session_redraws_header_signed_out_after_status_check():
    out = _run_js(status=STATUS_OUT, headerSignedIn=True, step="globalThis.__p = globalThis.__fire();")
    assert out["loginHidden"] is False and out["menuHidden"] is True


@pytestmark_node
def test_failed_status_check_leaves_the_server_drawn_header_alone():
    out = _run_js(status=None, statusFails=True, headerSignedIn=True, step="""
        globalThis.__p = (async () => { await globalThis.__fire(); await handleAuthStateChange(null); })();
    """)
    assert out["loginHidden"] is True and out["menuHidden"] is False


@pytestmark_node
def test_status_check_fills_role_text_for_signed_in_user():
    out = _run_js(status=STATUS_IN, step="globalThis.__p = globalThis.__fire();")
    assert out["email"] == "a@ncrc.org" and out["role"] == "Administrator"
