"""The feedback door: the Send feedback form emails #justdata-support (main/support/contact.py)."""
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from justdata.main.auth import session_revocation
from justdata.main.support import config, contact as contact_mod, notify, slack, store as store_mod
from tests.core.test_support_chat import FakeDb, FakeGraph, FakeResp, _graph_env, sign_in

CHANNEL = "justdata-support-test123@example.slack.com"
FALLBACK = "jay@example.org"


class FlakyGraph(FakeGraph):
    """Graph that refuses sends to chosen addresses."""

    def __init__(self, refuse=()):
        super().__init__()
        self.refuse = set(refuse)

    def __call__(self, url, headers=None, json=None, data=None, timeout=None):
        if url.endswith("/sendMail"):
            to = [r["emailAddress"]["address"] for r in json["message"]["toRecipients"]]
            if self.refuse & set(to):
                self.sends.append(json)
                return FakeResp({}, status=500)
        return super().__call__(url, headers=headers, json=json, data=data, timeout=timeout)


@pytest.fixture
def doors(monkeypatch):
    graph, db = FakeGraph(), FakeDb()
    _graph_env(monkeypatch)
    monkeypatch.setenv("SUPPORT_CHANNEL_EMAIL", CHANNEL)
    monkeypatch.delenv("SUPPORT_FALLBACK_EMAIL", raising=False)
    for k in ("SLACK_BOT_TOKEN", "SLACK_SIGNING_SECRET", "JUSTDATA_ENV"):
        monkeypatch.delenv(k, raising=False)   # the chat stays off: the doors do not need it
    monkeypatch.setattr(notify, "http_post", graph)
    monkeypatch.setattr(session_revocation, "get_firestore_client", lambda: None)
    store_mod.set_store_factory(lambda: store_mod.SupportStore(db))
    notify.clear_token_cache()
    contact_mod.limiter.clear()
    db.collection("users").document("u1").set({"organization": "Example Housing Org"})
    yield SimpleNamespace(graph=graph, db=db, patch=monkeypatch)
    store_mod.set_store_factory(None)
    contact_mod.limiter.clear()


@pytest.fixture
def client(doors):
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def post_feedback(client, **fields):
    """A signed-in feedback post (the Contact page has no message form any more)."""
    sign_in(client)
    body = {"message": "I can't sign in.", "page_url": "", "website": ""}
    body.update(fields)
    return client.post("/support/feedback", json=body)


def sent(doors):
    return [s["message"] for s in doors.graph.sends]


def recipients(message):
    return [r["emailAddress"]["address"] for r in message["toRecipients"]]


# ------------------------------------------------------------------ the message

def test_feedback_posts_a_labeled_email_to_the_channel(client, doors):
    r = post_feedback(client)
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    [msg] = sent(doors)
    assert recipients(msg) == [CHANNEL]
    assert msg["subject"] == "JustData feedback from Pat Doe"
    assert msg["body"]["contentType"] == "HTML"
    body = msg["body"]["content"]
    assert body.startswith("<p><strong>STAFF: This arrived by email. Replying in this Slack thread will NOT reach the user.")
    assert "Reply to: u1@example.org" in body
    assert "I can&#x27;t sign in." in body


def test_reply_link_goes_to_the_user_with_the_channel_in_bcc(client, doors):
    post_feedback(client)
    body = sent(doors)[0]["body"]["content"]
    href = re.search(r'<a href="([^"]+)">Reply to Pat</a>', body).group(1).replace("&amp;", "&")
    url = urlparse(href)
    query = parse_qs(url.query)
    assert url.scheme == "mailto" and url.path == "u1@example.org"
    assert query["bcc"] == [CHANNEL]                      # hidden from the user
    assert query["subject"] == ["Re: JustData feedback from Pat Doe"]
    assert CHANNEL not in unquote(body.split("<a href")[0])  # the address is not shown in the text


def test_user_text_is_escaped(client, doors):
    r = post_feedback(client, message='<script>alert(1)</script>\nline two')
    assert r.status_code == 200
    msg = sent(doors)[0]
    assert "\r" not in msg["subject"] and "\n" not in msg["subject"]
    body = msg["body"]["content"]
    assert "<script>" not in body and "&lt;script&gt;" in body
    assert "line two" in body and "<br>" in body


def test_feedback_needs_sign_in_and_uses_the_account_details(client, doors):
    r = client.post("/support/feedback", json={"message": "Love the tables.", "page_url": "https://x.org/lendsight/"})
    assert r.status_code == 401 and not doors.graph.sends
    sign_in(client)
    r = client.post("/support/feedback", json={"message": "Love the tables.",
                                               "page_url": "https://x.org/lendsight/?county=24031",
                                               "website": ""})
    assert r.status_code == 200
    [msg] = sent(doors)
    assert recipients(msg) == [CHANNEL]
    assert msg["subject"] == "JustData feedback from Pat Doe"
    body = msg["body"]["content"]
    assert "Organization: Example Housing Org" in body
    assert "Reply to: u1@example.org" in body
    assert "Page: https://x.org/lendsight/?county=24031" in body
    assert "Reply to Pat</a>" in body


def test_page_must_be_a_web_address(client, doors):
    sign_in(client)
    client.post("/support/feedback", json={"message": "hi", "page_url": "javascript:alert(1)"})
    assert "Page:" not in sent(doors)[0]["body"]["content"]


def test_sent_time_reads_like_ncrc_style():
    from datetime import datetime, timezone
    assert contact_mod._sent_at(datetime(2026, 12, 11, 14, 30, tzinfo=timezone.utc)) == "2026-12-11, 9:30 am ET"
    assert contact_mod._sent_at(datetime(2026, 12, 11, 21, 5, tzinfo=timezone.utc)) == "2026-12-11, 4:05 pm ET"


def test_chat_header_says_staff_replies_reach_the_user():
    header = slack.thread_header(name="Pat", organization="", email="p@x.org", user_type="tester",
                                 page_url="", env="testing", text="hi")
    assert "*STAFF:* This is a live chat. Reply in this thread and your reply goes straight to the user's chat window." in header
    assert "// to keep it internal" in header


# ------------------------------------------------------------------ switches and checks

@pytest.mark.parametrize("value", ["", "unset", "placeholder", "not an address", "a@b"])
def test_off_without_a_real_channel_address(client, doors, value):
    doors.patch.setenv("SUPPORT_CHANNEL_EMAIL", value)
    assert post_feedback(client).status_code == 404
    sign_in(client)
    assert client.post("/support/feedback", json={"message": "hi"}).status_code == 404
    assert not doors.graph.sends


def test_off_without_graph_settings(client, doors):
    doors.patch.delenv("GRAPH_TENANT_ID", raising=False)
    assert post_feedback(client).status_code == 404


def test_validation(client, doors):
    assert post_feedback(client, message="   ").status_code == 400
    assert post_feedback(client, message="x" * (config.MAX_MESSAGE_CHARS + 1)).status_code == 400
    assert client.post("/support/feedback", data="message=x", content_type="application/x-www-form-urlencoded").status_code == 415
    assert not doors.graph.sends


def test_filled_hidden_field_is_dropped_quietly(client, doors):
    r = post_feedback(client, website="http://spam.example")
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert not doors.graph.sends


def test_feedback_rate_limit_per_user(client, doors):
    sign_in(client)
    for _ in range(config.CONTACT_RATE_LIMIT_SIGNED_IN):
        assert client.post("/support/feedback", json={"message": "hi"}).status_code == 200
    assert client.post("/support/feedback", json={"message": "hi"}).status_code == 429


# ------------------------------------------------------------------ fallback

def test_failed_channel_send_goes_to_the_fallback_marked_not_posted(client, doors):
    doors.patch.setenv("SUPPORT_FALLBACK_EMAIL", FALLBACK)
    flaky = FlakyGraph(refuse={CHANNEL})
    doors.patch.setattr(notify, "http_post", flaky)
    assert post_feedback(client).status_code == 200
    first, second = [s["message"] for s in flaky.sends]
    assert recipients(first) == [CHANNEL] and recipients(second) == [FALLBACK]
    assert second["subject"] == "NOT POSTED TO SLACK: JustData feedback from Pat Doe"
    assert "NOT posted to Slack" in second["body"]["content"]


def test_failure_everywhere_is_a_502_with_a_plain_message(client, doors):
    doors.patch.setenv("SUPPORT_FALLBACK_EMAIL", FALLBACK)
    doors.patch.setattr(notify, "http_post", FlakyGraph(refuse={CHANNEL, FALLBACK}))
    r = post_feedback(client)
    assert r.status_code == 502 and "didn't go through" in r.get_json()["error"]


def test_failure_without_a_fallback_is_a_502(client, doors):
    doors.patch.setattr(notify, "http_post", FlakyGraph(refuse={CHANNEL}))
    assert post_feedback(client).status_code == 502


# ------------------------------------------------------------------ pages

def test_contact_page_has_no_message_form_and_hides_the_research_address(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    html = client.get("/contact").get_data(as_text=True)
    assert 'id="contactForm"' not in html and "data-api" not in html and 'name="website"' not in html
    assert "Send us a Message" not in html and "buildContactMailto" not in html
    assert 'href="mailto:research@ncrc.org"' not in html
    assert "(202) 628-8866" in html or "tel:" in html
    assert client.post("/support/contact", json={"name": "A", "email": "a@x.org", "message": "hi"}).status_code == 404
    assert not doors.graph.sends


def test_contact_page_looks_the_same_while_the_doors_are_off(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    doors.patch.setenv("SUPPORT_CHANNEL_EMAIL", "unset")
    html = client.get("/contact").get_data(as_text=True)
    assert 'id="contactForm"' not in html and "Send us a Message" not in html
    assert "data-to=" not in html   # the footer may show the mailbox while the doors are off; the page has no form


def test_footer_and_refused_page_point_to_contact_when_on(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    home = client.get("/").get_data(as_text=True)
    assert 'href="/contact">Contact JustData</a>' in home
    assert 'href="mailto:research@ncrc.org"' not in home
    refused = client.get("/access-refused").get_data(as_text=True)
    assert 'href="/contact">contact JustData</a>' in refused
    assert 'href="mailto:research@ncrc.org"' not in refused
    doors.patch.setenv("SUPPORT_CHANNEL_EMAIL", "unset")
    assert 'href="mailto:research@ncrc.org"' in client.get("/").get_data(as_text=True)
