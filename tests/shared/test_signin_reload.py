"""Sign-in reload (2026-12-03): page bodies are rendered on the server, so a
page drawn signed out must reload once after the backend session is created,
or the body stays signed out until the user presses F5.

Runs the real auth.js in node with small stubs and calls notifyBackendLogin
with a mocked /api/auth/login answer.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

AUTH_JS = Path(__file__).resolve().parents[2] / "justdata/shared/web/static/js/auth.js"

HARNESS = r"""
const vm = require('vm');
const src = require('fs').readFileSync(process.argv[1], 'utf8');
const c = JSON.parse(process.argv[2]);
const store = {};
if (c.guardAgoMs !== null) store.jdSignInReloadAt = String(Date.now() - c.guardAgoMs);
const out = { reloads: 0, orgPrompt: 0, redirect: null };
const sandbox = {
  console: { log() {}, warn() {}, error() {} },
  document: { addEventListener() {}, getElementById() { return null; } },
  sessionStorage: {
    getItem: k => (k in store ? store[k] : null),
    setItem: (k, v) => { store[k] = String(v); },
    removeItem: k => { delete store[k]; },
  },
  alert() {},
  fetch: async () => ({ json: async () => c.loginResponse }),
  Date, JSON, Number, String, Promise,
};
sandbox.window = sandbox;
let href = null;
sandbox.window.location = {
  pathname: c.path,
  reload() { out.reloads += 1; },
  get href() { return href; },
  set href(v) { out.redirect = v; },
};
vm.createContext(sandbox);
vm.runInContext(src + `
  serverRenderedSignedIn = ${JSON.stringify(c.serverSignedIn)};
  signUpInProgress = ${JSON.stringify(c.signUp)};
  firebaseAuth = { signOut: async () => {} };
  showOrganizationPrompt = () => { __out.orgPrompt += 1; };
`, sandbox);
sandbox.__out = out;
vm.runInContext(`notifyBackendLogin('tok', { uid: 'u', email: 'u@example.org' })`, sandbox)
  .then(() => process.stdout.write(JSON.stringify(out)));
"""

OK = {"success": True, "user_type": "tester", "permissions": {}, "needs_organization": False}


def _run(**overrides):
    case = {
        "path": "/", "serverSignedIn": False, "signUp": False,
        "guardAgoMs": None, "loginResponse": OK,
    }
    case.update(overrides)
    proc = subprocess.run(
        ["node", "-e", HARNESS, str(AUTH_JS), json.dumps(case)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(proc.stdout)


pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")


def test_page_drawn_signed_out_reloads_once_after_sign_in():
    assert _run()["reloads"] == 1


def test_page_drawn_signed_in_does_not_reload():
    assert _run(serverSignedIn=True)["reloads"] == 0


def test_unknown_server_state_does_not_reload():
    assert _run(serverSignedIn=None)["reloads"] == 0


def test_recent_reload_does_not_reload_again():
    # A cookie the browser refuses would otherwise reload forever.
    assert _run(guardAgoMs=2000)["reloads"] == 0
    assert _run(guardAgoMs=60000)["reloads"] == 1


@pytest.mark.parametrize("path", ["/verify-email", "/email-verified", "/access-refused"])
def test_pages_that_handle_sign_in_themselves_do_not_reload(path):
    assert _run(path=path)["reloads"] == 0


def test_sign_up_still_sending_its_email_does_not_reload():
    assert _run(signUp=True)["reloads"] == 0


def test_refused_or_unverified_sign_in_does_not_reload():
    refused = _run(loginResponse={"success": False, "code": "tester_not_authorized",
                                  "redirect": "/access-refused?reason=not_listed"})
    assert refused["reloads"] == 0 and refused["redirect"].startswith("/access-refused")
    unverified = _run(loginResponse={"success": False, "code": "email_not_verified"})
    assert unverified["reloads"] == 0 and unverified["redirect"] == "/verify-email"


def test_organization_prompt_waits_for_the_reloaded_page():
    first = _run(loginResponse={**OK, "needs_organization": True})
    assert first == {"reloads": 1, "orgPrompt": 0, "redirect": None}
    after = _run(serverSignedIn=True, loginResponse={**OK, "needs_organization": True})
    assert after["reloads"] == 0 and after["orgPrompt"] == 1
