"""The early access note, badge and dialogs (testing deploy only)."""
from pathlib import Path

import pytest

from tests.core.test_support_chat import sign_in
from tests.core.test_support_contact import client, doors  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[2] / "justdata" / "shared" / "web"


def home(client):
    return client.get("/").get_data(as_text=True)


def test_testing_deploy_shows_badge_note_and_hero_slot_signed_out(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    html = home(client)
    assert 'id="eaBadge"' in html and 'aria-controls="eaNote"' in html
    assert 'id="eaNote"' in html and 'id="homeHeroSide"' in html
    assert "css/early-access.css" in html and "js/early-access.js" in html
    assert "JustData is in early access" in html
    assert "Questions about early access" in html and "What is early access?" in html
    # signed out: no feedback form, the Contact page instead
    assert "data-ea-feedback" not in html and 'id="eaFeedback"' not in html
    assert 'href="/contact">Contact us</a>' in html


def test_signed_in_user_gets_the_feedback_form(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    sign_in(client, user_type="tester")
    html = home(client)
    assert "data-ea-feedback" in html and 'id="eaFeedbackForm"' in html
    assert 'name="website"' in html                       # the hidden field bots fill in
    assert 'maxlength="2000"' in html


def test_no_feedback_form_while_the_contact_doors_are_off(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    doors.patch.setenv("SUPPORT_CHANNEL_EMAIL", "unset")
    sign_in(client, user_type="tester")
    html = home(client)
    assert 'id="eaNote"' in html                          # the note itself still shows
    assert "data-ea-feedback" not in html and 'id="eaFeedback"' not in html
    assert 'href="/contact">Contact us</a>' not in html


@pytest.mark.parametrize("env_value", [None, "staging", "production"])
def test_nothing_shows_outside_the_testing_deploy(client, doors, env_value):
    if env_value:
        doors.patch.setenv("JUSTDATA_ENV", env_value)
    sign_in(client, user_type="admin")                     # staff see the home page on every deploy
    html = home(client)
    for marker in ("eaBadge", "eaNote", "early-access.css", "early-access.js"):
        assert marker not in html
    assert "Pick a report, choose a county and years" in html   # the lead line still shows


def test_assets_are_served_and_small(client, doors):
    assert client.get("/static/css/early-access.css").status_code == 200
    assert client.get("/static/js/early-access.js").status_code == 200
    js = (ROOT / "static" / "js" / "early-access.js").read_text(encoding="utf-8")
    assert len(js.splitlines()) < 500                     # CI's JavaScript size limit


def test_faq_text_follows_the_house_style_and_holds_back_undecided_answers():
    faq = (ROOT / "templates" / "partials" / "early_access_faq.html").read_text(encoding="utf-8")
    body = faq.split("#}", 1)[1]
    assert "—" not in body and "–" not in body  # no dashes in the text
    for held_back in ("90 days", "free during", "delete your account", "what you pull"):
        assert held_back not in body.lower()
