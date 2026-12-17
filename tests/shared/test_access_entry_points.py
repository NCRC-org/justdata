"""Where visitors are pointed to ask for access (2026-12-17).

With the request flow on, a signed-out visitor is offered "Request access" first
and account creation only inside the sign-in dialog, for people already approved.
With it off, every page renders as it did before."""

import re

import pytest


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("ACCESS_REQUEST_ENABLED", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("JUSTDATA_ENV", "testing")


@pytest.fixture
def platform_app():
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    return app


def _get(app, path, user_type=None):
    client = app.test_client()
    if user_type:
        with client.session_transaction() as s:
            s["user_type"] = user_type
            s["firebase_user"] = {"tester_checked_at": 1, "uid": "t", "email": "t@example.org", "email_verified": True}
    resp = client.get(path)
    assert resp.status_code == 200, path
    return resp.get_data(as_text=True)


def _hero(html):
    return re.search(r'<section class="[^"]*home-hero.*?</section>', html, re.S).group(0)


def _locked_hrefs(html):
    return re.findall(r'<a href="([^"]*)" class="nav-item is-locked"', html)


# --- off: nothing changes ---------------------------------------------------

def test_off_hero_keeps_create_an_account_and_links_nothing_new(platform_app):
    html = _get(platform_app, "/")
    hero = _hero(html)
    assert "Create an account" in hero and "Request access" not in hero
    assert "/request-access" not in html
    assert "New to JustData?" not in html
    assert set(_locked_hrefs(html)) == {"/apps#request-access"}


def test_off_refusal_page_keeps_the_invitation_wording(platform_app):
    html = _get(platform_app, "/access-refused")
    assert "You're not on the tester list yet" in html.replace("&#39;", "'")
    assert "/request-access" not in html


# --- on ---------------------------------------------------------------------

@pytest.fixture
def on(platform_app, monkeypatch):
    monkeypatch.setenv("ACCESS_REQUEST_ENABLED", "true")
    return platform_app


def test_on_hero_offers_request_access_then_sign_in(on):
    hero = _hero(_get(on, "/"))
    assert 'href="/request-access" class="btn btn-accent btn-lg">Request access</a>' in hero
    assert 'onclick="openLoginModal()">Sign in</button>' in hero
    assert hero.index("Request access") < hero.index("Sign in")
    assert "Create an account" not in hero
    assert "How to cite" in hero


def test_on_signed_in_viewers_see_no_request_buttons_in_the_hero(on):
    assert "Request access" not in _hero(_get(on, "/", "member"))
    assert "Request member access" in _hero(_get(on, "/", "public_registered"))
    assert "Create an account" not in _hero(_get(on, "/", "public_registered"))


def test_on_cards_still_say_sign_in_to_start_a_report(on):
    html = _get(on, "/")
    assert html.count("Sign in to start a report") >= 3


def test_on_locked_menu_links_go_to_request_access_for_signed_out_visitors(on):
    html = _get(on, "/")
    hrefs = _locked_hrefs(html)
    assert hrefs and set(hrefs) == {"/request-access"}
    assert "Locked. Request access to use this tool." in html


def test_on_signed_in_registered_user_keeps_the_apps_panel_link(on):
    hrefs = _locked_hrefs(_get(on, "/apps", "public_registered"))
    assert hrefs and set(hrefs) == {"/apps#request-access"}


def test_on_sign_in_dialog_has_one_short_line_and_still_offers_account_creation(on):
    html = _get(on, "/")
    assert html.count("New to JustData?") == 1
    assert '<a href="/request-access">Request access first.</a>' in html
    assert 'id="registerTab"' in html and "handleEmailRegister" in html


def test_on_refusal_page_has_one_way_to_ask_and_a_line_for_approved_people(on):
    html = _get(on, "/access-refused")
    card = html.split('id="accessRefused"', 1)[1].split("</section>", 1)[0]
    assert "This address does not have access to JustData yet. Request access with your work email address." in card
    assert 'href="/request-access">Request access</a>' in card
    assert "Already approved? Sign in with the address NCRC approved." in card
    assert "/contact" not in card and "mailto:" not in card  # no second way to ask


def test_on_refusal_page_keeps_staff_and_unavailable_messages(on):
    staff = _get(on, "/access-refused?reason=not_listed&who=staff")
    assert "Your NCRC account isn't on the tester list yet" in staff.replace("&#39;", "'")
    assert "/request-access" not in staff.split('id="accessRefused"', 1)[1].split("</section>", 1)[0]
    down = _get(on, "/access-refused?reason=unavailable")
    assert "couldn't check the tester list" in down.replace("&#39;", "'")
    assert "/request-access" not in down.split('id="accessRefused"', 1)[1].split("</section>", 1)[0]
