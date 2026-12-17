""""Forgot password?" in the sign-in modal (forgot-password.js).

The reply never says whether an account exists for the address: success and
"no such user" give the same sentence. The script stays out of auth.js.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[2] / "justdata"
JS = PKG / "shared/web/static/js/forgot-password.js"
NEUTRAL = "If an account exists for that address, we sent a reset link."


def _reply_for(codes):
    script = (
        f"const m = require({json.dumps(str(JS))});"
        f"console.log(JSON.stringify({json.dumps(codes)}.map(c => m.replyFor(c))));"
    )
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_no_reply_tells_whether_the_account_exists():
    # Every outcome that depends on the account gets the same sentence as success.
    account_dependent = [None, "auth/user-not-found", "auth/user-disabled", "auth/unknown-anything"]
    replies = _reply_for(account_dependent)
    assert all(r == {"text": NEUTRAL, "ok": True} for r in replies), replies


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_only_format_and_delivery_errors_differ():
    replies = _reply_for(["auth/invalid-email", "auth/missing-email",
                          "auth/network-request-failed", "auth/too-many-requests"])
    assert all(not r["ok"] and r["text"] != NEUTRAL for r in replies)
    assert replies[0]["text"] == replies[1]["text"] != replies[2]["text"] == replies[3]["text"]


def test_same_firebase_reset_as_the_account_page():
    src = JS.read_text()
    assert "firebase.auth().sendPasswordResetEmail(email)" in src
    assert "sendPasswordResetEmail(email)" in (PKG / "shared/web/static/js/account.js").read_text()


def test_new_code_stays_out_of_auth_js():
    for name in ("auth.js", "shell-auth.js"):
        text = (PKG / "shared/web/static/js" / name).read_text()
        assert "forgotPassword" not in text and "sendPasswordResetEmail" not in text, name


def test_sign_in_modal_has_the_link_and_loads_the_script(unified_client):
    page = unified_client.get("/").get_data(as_text=True)
    assert 'id="loginModal"' in page
    for marker in ('id="forgotPasswordLink"', ">Forgot password?<", 'id="forgotPasswordForm"',
                   'id="forgotPasswordEmail"', 'id="forgotPasswordStatus"', "js/forgot-password.js"):
        assert marker in page, marker
    # Loaded after the shell, so the modal's ids already exist.
    assert page.index("js/shell-auth.js") < page.index("js/forgot-password.js")
