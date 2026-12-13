"""The Contact page has no message form (Jay, 2026-12-13); an app's error screen reports a problem
through Send feedback, with the error reference at the top of the message.
"""

import pytest


@pytest.fixture
def app():
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    return app


@pytest.fixture
def client(app):
    client = app.test_client()
    # /contact is public only on the testing deploy; locally the gate admits staff.
    with client.session_transaction() as s:
        s["user_type"] = "staff"
        s["firebase_user"] = {"uid": "t", "email": "t@example.org", "email_verified": True}
    return client


@pytest.mark.parametrize("ref", ["", "ab12cd34", "<script>alert(1)</script>", "a b", "x" * 65])
def test_contact_page_does_not_echo_a_reference_or_offer_a_form(client, ref):
    html = client.get("/contact", query_string={"ref": ref} if ref else None).get_data(as_text=True)
    assert 'id="contactRef"' not in html and "data-ref=" not in html
    assert "alert(1)" not in html and "ab12cd34" not in html
    assert 'id="contactForm"' not in html and "Send us a Message" not in html and "data-to=" not in html


def _error_screen(app, **context):
    with app.test_request_context("/"):
        return app.jinja_env.get_template("partials/app_state_error.html").render(**context)


def test_error_screen_reports_a_problem_through_send_feedback_when_it_is_available(app):
    html = _error_screen(app, error_ref="ab12cd34", early_access_enabled=lambda: True,
                         support_contact_enabled=lambda: True, shell_header_user={"uid": "u1"})
    assert "data-ea-feedback" in html and 'data-ea-ref="ab12cd34"' in html
    assert "/contact?ref" not in html


def test_error_screen_links_to_the_contact_page_when_feedback_is_not_available(app):
    html = _error_screen(app, error_ref="ab12cd34")
    assert 'href="/contact"' in html and "data-ea-feedback" not in html and "/contact?ref" not in html
