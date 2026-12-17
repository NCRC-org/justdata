"""Support chat (main/support): the site widget's endpoints, the Slack Events
endpoint, the Graph notice email and account deletion. Slack, Microsoft Graph and
Firestore are faked; nothing here reaches the network. The secrets below are
test placeholders, not real credentials."""
import json
from pathlib import Path
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import AlreadyExists

from justdata.main.auth import session_revocation
from justdata.main.auth.services import account_deletion as ad
from justdata.main.support import blueprint as bp_mod
from justdata.main.support import config, notify, slack, store as store_mod

SIGNING_SECRET = "test-signing-secret-not-real"
CHANNEL = config.DEFAULT_CHANNEL


# ------------------------------------------------------------------ fake Firestore

class FakeSnap:
    def __init__(self, ref, data):
        self.reference, self.id = ref, ref.id
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class FakeDocRef:
    def __init__(self, db, path):
        self.db, self.path = db, path
        self.id = path[-1]

    def get(self):
        return FakeSnap(self, self.db.docs.get(self.path))

    def set(self, value, merge=False):
        cur = self.db.docs.get(self.path) or {}
        self.db.docs[self.path] = {**cur, **value} if merge else dict(value)

    def create(self, value):
        if self.path in self.db.docs:
            raise AlreadyExists("exists")
        self.db.docs[self.path] = dict(value)

    def update(self, value):
        if self.path not in self.db.docs:
            raise KeyError(self.path)
        self.db.docs[self.path].update(value)

    def delete(self):
        self.db.docs.pop(self.path, None)

    def collection(self, name):
        return FakeCollection(self.db, self.path + (name,))


class FakeQuery:
    def __init__(self, coll, field, value):
        self.coll, self.field, self.value = coll, field, value

    def stream(self):
        return [s for s in self.coll.stream() if (s.to_dict() or {}).get(self.field) == self.value]


class FakeCollection:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def document(self, key):
        return FakeDocRef(self.db, self.path + (key,))

    def where(self, field, op, value):
        assert op == "=="
        return FakeQuery(self, field, value)

    def stream(self):
        n = len(self.path)
        return [FakeSnap(FakeDocRef(self.db, p), d) for p, d in list(self.db.docs.items())
                if len(p) == n + 1 and p[:n] == self.path]


class FakeBatch:
    def __init__(self):
        self.refs = []

    def delete(self, ref):
        self.refs.append(ref)

    def commit(self):
        for r in self.refs:
            r.delete()


class FakeDb:
    def __init__(self):
        self.docs = {}

    def collection(self, name):
        return FakeCollection(self, (name,))

    def batch(self):
        return FakeBatch()


# ------------------------------------------------------------------ fake HTTP (Slack and Graph)

class FakeResp:
    def __init__(self, data, status=200):
        self._data, self.status_code = data, status

    def json(self):
        return self._data


class FakeSlack:
    def __init__(self):
        self.posts, self.lookups, self.n = [], [], 0
        self.fail = False
        self.profiles = {}      # Slack user ID -> profile dict; an ID not in here answers missing_scope

    def __call__(self, url, headers=None, json=None, data=None, timeout=None):
        assert url.startswith("https://slack.com/api/")
        method = url.rsplit("/", 1)[1]
        if method == "chat.postMessage":
            if self.fail:
                return FakeResp({"ok": False, "error": "channel_not_found"})
            self.n += 1
            ts = f"1700000000.{self.n:06d}"
            self.posts.append({**json, "ts": ts})
            return FakeResp({"ok": True, "ts": ts})
        if method == "users.info":
            self.lookups.append(data["user"])
            if data["user"] in self.profiles:
                return FakeResp({"ok": True, "user": self.profiles[data["user"]]})
            return FakeResp({"ok": False, "error": "missing_scope"})
        raise AssertionError(method)


class FakeGraph:
    def __init__(self):
        self.tokens, self.sends, self.token_forms, self.send_urls = 0, [], [], []

    def __call__(self, url, headers=None, json=None, data=None, timeout=None):
        if "login.microsoftonline.com" in url:
            assert url == "https://login.microsoftonline.com/00000000-0000-4000-8000-000000000001/oauth2/v2.0/token"
            self.tokens += 1
            self.token_forms.append(data)
            return FakeResp({"access_token": "fake-graph-token", "expires_in": 3600})
        assert url.startswith("https://graph.microsoft.com/v1.0/users/") and url.endswith("/sendMail")
        self.send_urls.append(url)
        self.sends.append(json)
        return FakeResp({}, status=202)


def _throwaway_key():
    """A fresh RSA key made for this test run only, and its public key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return pem, key.public_key()


TEST_KEY_PEM, TEST_PUBLIC_KEY = _throwaway_key()
TEST_THUMBPRINT = "00112233445566778899AABBCCDDEEFF00112233"   # placeholder, not a real cert


# ------------------------------------------------------------------ fixtures

@pytest.fixture
def env(monkeypatch):
    db, fslack, fgraph = FakeDb(), FakeSlack(), FakeGraph()
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test-not-real")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", SIGNING_SECRET)
    monkeypatch.delenv("SUPPORT_SLACK_CHANNEL", raising=False)
    for k in ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CERT_THUMBPRINT", "GRAPH_PRIVATE_KEY",
              "GRAPH_CLIENT_SECRET", "SUPPORT_MAILBOX", "SUPPORT_FROM_ADDRESS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("JUSTDATA_ENV", raising=False)
    monkeypatch.setattr(slack, "http_post", fslack)
    monkeypatch.setattr(notify, "http_post", fgraph)
    monkeypatch.setattr(bp_mod, "run_in_background", lambda fn, *a: fn(*a))
    monkeypatch.setattr(session_revocation, "get_firestore_client", lambda: None)
    store_mod.set_store_factory(lambda: store_mod.SupportStore(db))
    notify.clear_token_cache()
    db.collection("users").document("u1").set({"organization": "Example Housing Org"})
    yield SimpleNamespace(db=db, slack=fslack, graph=fgraph)
    store_mod.set_store_factory(None)


@pytest.fixture
def client(env):
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def sign_in(client, uid="u1", user_type="member"):
    with client.session_transaction() as sess:
        sess["firebase_user"] = {"tester_checked_at": int(time.time()), "uid": uid, "email": f"{uid}@example.org",
                                 "name": "Pat Doe", "email_verified": True, "provider": "google.com",
                                 "signed_in_at": int(time.time())}
        sess["user_type"] = user_type


def send(client, text="How do I pick a county?", page="https://example.org/lendsight/"):
    return client.post("/support/chat", json={"text": text, "page_url": page})


def slack_post(client, payload, secret=SIGNING_SECRET, ts=None, signature=None):
    body = json.dumps(payload).encode()
    ts = str(int(time.time())) if ts is None else str(ts)
    sig = signature or slack.sign(secret, ts, body)
    return client.post("/support/slack/events", data=body, content_type="application/json",
                       headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig})


def reply_event(thread_ts, ts="1700000100.000001", text="Use the county picker.", event_id="Ev1", **extra):
    event = {"type": "message", "channel": CHANNEL, "user": "U123", "text": text,
             "ts": ts, "thread_ts": thread_ts, **extra}
    return {"type": "event_callback", "event_id": event_id, "event": event}


def messages(client):
    return client.get("/support/chat").get_json()["messages"]


# ------------------------------------------------------------------ user side

def test_first_message_starts_thread_with_header_then_replies_in_thread(client, env):
    sign_in(client)
    r = send(client)
    assert r.status_code == 200
    header = env.slack.posts[0]
    assert header["channel"] == CHANNEL and "thread_ts" not in header
    for piece in ("Pat Doe", "Example Housing Org", "u1@example.org", "member",
                  "https://example.org/lendsight/", "How do I pick a county?"):
        assert piece in header["text"]
    r = send(client, text="Also, which years?")
    assert r.status_code == 200
    assert env.slack.posts[1]["thread_ts"] == header["ts"]
    assert [m["text"] for m in messages(client)] == ["How do I pick a county?", "Also, which years?"]


def test_conversation_stored_in_env_namespaced_collection(client, env, monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    sign_in(client)
    send(client)
    colls = {p[0] for p in env.db.docs if p[0].startswith("support_conversations_")}
    assert colls == {"support_conversations_testing"}


def test_user_text_cannot_ping_channel(client, env):
    sign_in(client)
    send(client, text="<!channel> hello <@U999>")
    assert "<!channel>" not in env.slack.posts[0]["text"]
    assert "&lt;!channel&gt;" in env.slack.posts[0]["text"]


def test_anonymous_gets_401_and_no_button(client, env):
    assert client.get("/support/chat").status_code == 401
    assert send(client).status_code == 401
    assert env.slack.posts == []
    body = client.get("/").get_data(as_text=True)
    assert 'id="supportChat"' not in body


def test_signed_in_page_shows_button(client, env):
    sign_in(client, user_type="admin")
    body = client.get("/about").get_data(as_text=True)
    assert 'id="supportChat"' in body
    assert "don't share sensitive personal or financial information" in body
    assert "—" not in body.split('id="supportChat"')[1].split("</section>")[0]


@pytest.mark.parametrize("value", ["", "unset", "UNSET", "placeholder", "  unset \n"])
def test_placeholder_credentials_turn_everything_off(client, env, monkeypatch, value):
    monkeypatch.setenv("SLACK_BOT_TOKEN", value)
    monkeypatch.setenv("SLACK_SIGNING_SECRET", value)
    sign_in(client, user_type="admin")
    assert client.get("/support/chat").status_code == 404
    assert send(client).status_code == 404
    assert slack_post(client, {"type": "url_verification", "challenge": "abc"}).status_code == 404
    assert 'id="supportChat"' not in client.get("/about").get_data(as_text=True)


def test_url_verification_works_with_only_the_signing_secret(client, env, monkeypatch):
    """Slack checks the request URL when Events is enabled; the bot token may still be a placeholder."""
    monkeypatch.setenv("SLACK_BOT_TOKEN", "unset")
    r = slack_post(client, {"type": "url_verification", "challenge": "chal-1"})
    assert r.status_code == 200 and r.get_json() == {"challenge": "chal-1"}
    sign_in(client, user_type="admin")
    assert client.get("/support/chat").status_code == 404     # chat itself still off
    assert 'id="supportChat"' not in client.get("/about").get_data(as_text=True)


def test_token_must_look_like_a_bot_token(monkeypatch):
    monkeypatch.setenv("SLACK_SIGNING_SECRET", SIGNING_SECRET)
    monkeypatch.setenv("SLACK_BOT_TOKEN", "not-a-slack-token")
    assert not config.chat_enabled()
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test-not-real")
    assert config.chat_enabled()


def test_message_length_cap(client, env):
    sign_in(client)
    assert send(client, text="x" * 2001).status_code == 400
    assert send(client, text="   ").status_code == 400
    assert send(client, text="x" * 2000).status_code == 200


def test_rate_limit_20_per_hour(client, env):
    sign_in(client)
    for i in range(20):
        assert send(client, text=f"message {i}").status_code == 200
    r = send(client, text="one too many")
    assert r.status_code == 429
    assert len(env.slack.posts) == 20


def test_rate_limit_window_rolls(client, env):
    sign_in(client)
    for i in range(20):
        send(client, text=f"m{i}")
    old = store_mod.utcnow() - timedelta(hours=2)
    for path, doc in env.db.docs.items():
        if "messages" in path:
            doc["at"] = old
    assert send(client, text="later").status_code == 200


def test_slack_failure_returns_502_and_stores_nothing(client, env):
    sign_in(client)
    env.slack.fail = True
    assert send(client).status_code == 502
    assert messages(client) == []


def test_requires_json(client, env):
    sign_in(client)
    r = client.post("/support/chat", data={"text": "hi"})
    assert r.status_code == 415


# ------------------------------------------------------------------ Slack events

def _thread(client, env):
    sign_in(client)
    send(client)
    return env.slack.posts[0]["ts"]


def test_signature_good_bad_stale(client, env):
    payload = {"type": "url_verification", "challenge": "chal-123"}
    r = slack_post(client, payload)
    assert r.status_code == 200 and r.get_json() == {"challenge": "chal-123"}
    assert slack_post(client, payload, signature="v0=" + "0" * 64).status_code == 401
    assert slack_post(client, payload, secret="wrong-secret").status_code == 401
    stale = int(time.time()) - 301
    assert slack_post(client, payload, ts=stale).status_code == 401


def test_missing_signing_secret_is_404(client, env, monkeypatch):
    monkeypatch.delenv("SLACK_SIGNING_SECRET")
    assert slack_post(client, {"type": "url_verification", "challenge": "x"}).status_code == 404


def test_verify_signature_unit():
    body = b'{"a":1}'
    now = 1_700_000_000
    sig = slack.sign("s", str(now), body)
    assert slack.verify_signature("s", str(now), body, sig, now=now)
    assert not slack.verify_signature("s", str(now), body + b" ", sig, now=now)
    assert not slack.verify_signature("s", str(now - 400), body, slack.sign("s", str(now - 400), body), now=now)
    assert not slack.verify_signature("", str(now), body, sig, now=now)
    assert not slack.verify_signature("s", "not-a-number", body, sig, now=now)


def test_human_reply_forwarded_as_ncrc_staff(client, env):
    thread = _thread(client, env)
    r = slack_post(client, reply_event(thread, text="Use the <https://example.org/help|help page>."))
    assert r.status_code == 200
    staff = [m for m in messages(client) if m["sender"] == "staff"]
    assert len(staff) == 1
    assert staff[0]["name"] == "NCRC staff"
    assert staff[0]["text"] == "Use the help page (https://example.org/help)."
    assert all(not p.get("user") for p in env.slack.posts)
    assert env.slack.lookups == ["U123"]   # asked Slack who this is; missing_scope fell back to the generic label


def test_a_staging_conversation_gets_its_reply_through_the_testing_site(client, env, monkeypatch):
    """Slack sends every reply to the testing site; a staging user must still see it, and the email links to staging."""
    from justdata.shared.core.environment import SITE_URLS
    _graph_env(monkeypatch)
    monkeypatch.setenv("JUSTDATA_ENV", "staging")
    thread = _thread(client, env)
    _away(env)
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    assert slack_post(client, reply_event(thread, text="Answer for staging.")).status_code == 200
    assert slack_post(client, reply_event(thread, text="Answer for staging.")).status_code == 200   # redelivery
    assert not any(path[0] == "support_conversations_testing" for path in env.db.docs)
    assert len(env.graph.sends) == 1 and SITE_URLS["staging"] in env.graph.sends[0]["message"]["body"]["content"]
    monkeypatch.setenv("JUSTDATA_ENV", "staging")
    assert [m["text"] for m in messages(client) if m["sender"] == "staff"] == ["Answer for staging."]


def test_bot_reply_not_forwarded(client, env):
    thread = _thread(client, env)
    slack_post(client, reply_event(thread, bot_id="B1", text="I'm the on-call bot."))
    slack_post(client, reply_event(thread, ts="1700000100.000002", event_id="Ev2",
                                   subtype="bot_message", text="bot message"))
    slack_post(client, reply_event(thread, ts="1700000100.000003", event_id="Ev3",
                                   bot_profile={"name": "Claude"}, text="also a bot"))
    assert [m for m in messages(client) if m["sender"] == "staff"] == []


def test_internal_note_not_forwarded(client, env):
    thread = _thread(client, env)
    slack_post(client, reply_event(thread, text="// checking with Jad first"))
    slack_post(client, reply_event(thread, ts="1700000100.000009", event_id="Ev9",
                                   text="   //also internal"))
    assert [m for m in messages(client) if m["sender"] == "staff"] == []


def test_edits_deletes_joins_not_forwarded(client, env):
    thread = _thread(client, env)
    for i, st in enumerate(("message_changed", "message_deleted", "channel_join")):
        slack_post(client, reply_event(thread, ts=f"1700000100.00010{i}", event_id=f"E{i}", subtype=st))
    assert [m for m in messages(client) if m["sender"] == "staff"] == []


def test_duplicate_delivery_ignored(client, env, monkeypatch):
    _graph_env(monkeypatch)
    thread = _thread(client, env)
    _away(env)       # the notice email only goes out when the user is away
    ev = reply_event(thread)
    assert slack_post(client, ev).status_code == 200
    assert slack_post(client, ev).status_code == 200   # Slack retry, same message
    assert len([m for m in messages(client) if m["sender"] == "staff"]) == 1
    assert len(env.graph.sends) == 1


def test_unknown_thread_ignored(client, env):
    _thread(client, env)
    r = slack_post(client, reply_event("1699999999.000001"))
    assert r.status_code == 200
    assert [m for m in messages(client) if m["sender"] == "staff"] == []


def test_other_channel_and_top_level_ignored(client, env):
    thread = _thread(client, env)
    ev = reply_event(thread)
    ev["event"]["channel"] = "C_OTHER"
    slack_post(client, ev)
    top = reply_event(thread, ts=thread)   # the thread parent itself
    slack_post(client, top)
    assert [m for m in messages(client) if m["sender"] == "staff"] == []


def test_other_users_do_not_see_the_reply(client, env):
    thread = _thread(client, env)
    slack_post(client, reply_event(thread))
    sign_in(client, uid="u2")
    assert messages(client) == []


# ------------------------------------------------------------------ notice email

def _graph_env(monkeypatch, cert=True):
    monkeypatch.setenv("GRAPH_TENANT_ID", "00000000-0000-4000-8000-000000000001")
    monkeypatch.setenv("GRAPH_CLIENT_ID", "00000000-0000-4000-8000-000000000002")
    monkeypatch.delenv("SUPPORT_MAILBOX", raising=False)
    monkeypatch.delenv("SUPPORT_FROM_ADDRESS", raising=False)
    monkeypatch.delenv("GRAPH_CLIENT_SECRET", raising=False)
    if cert:
        monkeypatch.setenv("GRAPH_CERT_THUMBPRINT", TEST_THUMBPRINT)
        monkeypatch.setenv("GRAPH_PRIVATE_KEY", TEST_KEY_PEM.replace("\n", "\\n"))   # one-line form
    else:
        monkeypatch.delenv("GRAPH_CERT_THUMBPRINT", raising=False)
        monkeypatch.delenv("GRAPH_PRIVATE_KEY", raising=False)
        monkeypatch.setenv("GRAPH_CLIENT_SECRET", "secret-placeholder")


def test_email_off_without_graph_settings(client, env, monkeypatch, caplog):
    thread = _thread(client, env)
    with caplog.at_level("INFO"):
        slack_post(client, reply_event(thread))
    assert env.graph.sends == [] and env.graph.tokens == 0
    assert "missing Graph setting" in caplog.text


def test_email_off_with_placeholder_graph_settings(client, env, monkeypatch, caplog):
    for k in ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CERT_THUMBPRINT", "GRAPH_PRIVATE_KEY"):
        monkeypatch.setenv(k, "unset")
    thread = _thread(client, env)
    with caplog.at_level("INFO"):
        assert slack_post(client, reply_event(thread)).status_code == 200
    assert env.graph.sends == []
    assert "missing Graph setting" in caplog.text


def _conv_docs(env):
    return [doc for path, doc in env.db.docs.items() if path[0].startswith("support_conversations_") and len(path) == 2]


def _away(env, minutes=10):
    """The user's page last checked in this long ago."""
    for doc in _conv_docs(env):
        doc["last_seen_at"] = store_mod.utcnow() - timedelta(minutes=minutes)


def test_email_sent_without_reply_text_only_when_away_and_once(client, env, monkeypatch):
    monkeypatch.setenv("SUPPORT_SITE_URL", "https://justdata.example/")
    _graph_env(monkeypatch)
    thread = _thread(client, env)
    _away(env)
    slack_post(client, reply_event(thread, text="Secret answer text"))
    slack_post(client, reply_event(thread, ts="1700000100.000002", event_id="Ev2", text="Second reply"))
    assert len(env.graph.sends) == 1                       # one per absence, not one per reply
    msg = env.graph.sends[0]["message"]
    assert msg["subject"] == "NCRC staff replied to your JustData question"
    assert msg["toRecipients"][0]["emailAddress"]["address"] == "u1@example.org"
    assert "https://justdata.example/" in msg["body"]["content"]
    assert "Secret answer text" not in json.dumps(env.graph.sends)
    assert env.graph.send_urls[0].endswith("/users/research-notifications@ncrc.org/sendMail")
    assert "from" not in msg
    assert len([m for m in messages(client) if m["sender"] == "staff"]) == 2

    # A day later, if they never came back, one reminder goes out.
    for doc in _conv_docs(env):
        doc["last_notice_at"] = store_mod.utcnow() - timedelta(hours=25)
    slack_post(client, reply_event(thread, ts="1700000100.000003", event_id="Ev3", text="Third"))
    assert len(env.graph.sends) == 2


def test_no_email_while_the_user_is_on_the_page(client, env, monkeypatch):
    _graph_env(monkeypatch)
    thread = _thread(client, env)                          # sending a message counts as being here
    slack_post(client, reply_event(thread, text="Right away"))
    assert env.graph.sends == []
    _away(env)                                              # they step away...
    assert client.get("/support/chat?v=1").status_code == 200   # ...and the visible page checks in again
    slack_post(client, reply_event(thread, ts="1700000100.000002", event_id="Ev2", text="Another"))
    assert env.graph.sends == []


def test_a_background_tab_does_not_count_as_being_here(client, env, monkeypatch):
    _graph_env(monkeypatch)
    thread = _thread(client, env)
    _away(env)
    client.get("/support/chat")                             # no ?v=1: the widget sends it only while the tab is visible
    slack_post(client, reply_event(thread, text="Reply"))
    assert len(env.graph.sends) == 1


def test_a_new_email_goes_out_after_the_user_looks_and_leaves_again(client, env, monkeypatch):
    _graph_env(monkeypatch)
    thread = _thread(client, env)
    _away(env)
    slack_post(client, reply_event(thread, text="First"))
    assert len(env.graph.sends) == 1
    for doc in _conv_docs(env):                             # they came back after that email, then left again
        doc["last_notice_at"] = store_mod.utcnow() - timedelta(minutes=20)
        doc["last_seen_at"] = store_mod.utcnow() - timedelta(minutes=10)
    slack_post(client, reply_event(thread, ts="1700000100.000002", event_id="Ev2", text="Second"))
    assert len(env.graph.sends) == 2


def test_notice_skip_reason_rules():
    now = store_mod.utcnow()
    skip = lambda **c: store_mod.SupportStore.notice_skip_reason(c, 150, 86400, now=now)
    assert skip(last_seen_at=now - timedelta(seconds=60)) == "the user is on the page"
    assert skip(last_seen_at=now - timedelta(minutes=10)) is None
    assert skip(last_seen_at=now - timedelta(minutes=10), last_notice_at=now - timedelta(minutes=5)) == "already emailed since they last looked"
    assert skip(last_seen_at=now - timedelta(minutes=10), last_notice_at=now - timedelta(minutes=20)) is None
    assert skip(last_seen_at=now - timedelta(days=3), last_notice_at=now - timedelta(days=2)) is None      # reminder after a day
    assert skip(last_notice_at=now - timedelta(minutes=5)) == "already emailed since they last looked"       # never seen: the same rule


def test_widget_tells_the_server_when_the_tab_is_visible():
    js = (Path(__file__).resolve().parents[2] / "justdata/shared/web/static/js/support-chat.js").read_text(encoding="utf-8")
    assert "document.hidden ? '' : '?v=1'" in js


# ------------------------------------------------------------------ account deletion

class FakeAuth:
    class UserNotFoundError(Exception):
        pass

    def __init__(self):
        self.deleted = []

    def get_user(self, uid):
        return SimpleNamespace(email="u1@example.org")

    def delete_user(self, uid):
        self.deleted.append(uid)


def test_account_deletion_removes_conversations_in_every_env(client, env, monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    thread = _thread(client, env)
    slack_post(client, reply_event(thread))
    monkeypatch.setenv("JUSTDATA_ENV", "production")
    send(client, text="from production")
    sign_in(client, uid="u2")
    send(client, text="someone else")

    def owned(uid):
        return [p for p, d in env.db.docs.items()
                if p[0].startswith("support_conversations_") and len(p) == 2 and d.get("uid") == uid]
    assert len(owned("u1")) == 2

    result = ad.delete_account("u1", "self", email="u1@example.org", bigquery_client=object(),
                               db=env.db, firebase_auth=FakeAuth(), bigquery_steps=lambda *a: [])
    assert result.ok, result.failed
    assert result.counts["support_conversations_testing"] == 1
    assert result.counts["support_conversations_production"] == 1
    assert owned("u1") == []
    remaining_msgs = [p for p in env.db.docs if "messages" in p]
    assert remaining_msgs and all(env.db.docs[p[:2]]["uid"] == "u2" for p in remaining_msgs)
    assert len(owned("u2")) == 1
    assert len(env.slack.posts) == 3   # nothing deleted in Slack (no Slack delete call exists)


def test_account_page_mentions_slack_when_on(client, env, monkeypatch):
    from justdata.main import account as account_mod
    from justdata.main.account import history
    monkeypatch.setattr(account_mod, "get_user_doc", lambda uid: {})
    monkeypatch.setattr(account_mod, "_auth_record", lambda uid: None)
    monkeypatch.setattr(history, "fetch_rows", lambda uid: [])
    sign_in(client, user_type="admin")
    body = client.get("/account").get_data(as_text=True)
    assert "internal Slack workspace" in body
    monkeypatch.setenv("SLACK_BOT_TOKEN", "unset")
    body = client.get("/account").get_data(as_text=True)
    assert "internal Slack workspace" not in body


# ------------------------------------------------------------------ units

def test_forwardable_reply_rules():
    base = {"type": "message", "channel": "C1", "user": "U1", "text": "hi", "ts": "2.0", "thread_ts": "1.0"}
    assert slack.forwardable_reply(base, "C1") is None
    assert slack.forwardable_reply({**base, "subtype": "thread_broadcast"}, "C1") is None
    assert slack.forwardable_reply({**base, "bot_id": "B"}, "C1") == "bot"
    assert slack.forwardable_reply({**base, "subtype": "bot_message"}, "C1")
    assert slack.forwardable_reply({**base, "text": "//note"}, "C1") == "internal note"
    assert slack.forwardable_reply({**base, "thread_ts": None}, "C1") == "not a thread reply"
    assert slack.forwardable_reply(base, "C2") == "other channel"


def test_graph_settings_validation(monkeypatch):
    monkeypatch.setenv("GRAPH_TENANT_ID", "not-a-guid")
    monkeypatch.setenv("GRAPH_CERT_THUMBPRINT", "AB:CD")
    monkeypatch.setenv("GRAPH_PRIVATE_KEY", "unset")
    s = config.graph_settings()
    assert s["tenant_id"] == "" and s["cert_thumbprint"] == "" and s["private_key"] == ""
    assert s["mailbox"] == "research-notifications@ncrc.org"


def test_manifest_lists_users_read_for_staff_names():
    root = Path(__file__).resolve().parents[2]
    assert "- users:read" in (root / "docs/support-chat/slack-app-manifest.yaml").read_text(encoding="utf-8")


def test_staff_name_comes_from_slack_when_the_scope_works(client, env):
    from justdata.main.support import slack
    slack._NAME_CACHE.clear()
    env.slack.profiles["U9"] = {"profile": {"display_name": "Dana Whitfield", "real_name": "Dana W"}}
    thread = _thread(client, env)
    event = reply_event(thread, text="On it.")
    event["event"]["user"] = "U9"
    assert slack_post(client, event).status_code == 200
    assert [m["name"] for m in messages(client) if m["sender"] == "staff"] == ["Dana, NCRC staff"]
    # a second reply from the same person reuses the cached name: no second lookup
    event2 = reply_event(thread, ts="1700000200.000001", text="More soon.", event_id="Ev2")
    event2["event"]["user"] = "U9"
    assert slack_post(client, event2).status_code == 200
    assert env.slack.lookups.count("U9") == 1


def test_slack_lookup_wins_over_the_built_in_list_and_falls_back_to_it(client, env):
    from justdata.main.support import slack
    slack._NAME_CACHE.clear()
    thread = _thread(client, env)
    event = reply_event(thread, text="Hello.")
    event["event"]["user"] = "U7X3KCV1N"               # listed as Jay, but Slack has no scope yet: the list answers
    slack_post(client, event)
    assert [m["name"] for m in messages(client) if m["sender"] == "staff"] == ["Jay, NCRC staff"]


def test_bots_and_failed_lookups_never_block_a_reply(client, env, monkeypatch):
    from justdata.main.support import slack
    slack._NAME_CACHE.clear()
    env.slack.profiles["UBOT"] = {"is_bot": True, "profile": {"display_name": "Some App"}}
    assert slack.user_first_name("UBOT") is None and slack.user_first_name("") is None and slack.user_first_name(None) is None
    def boom(*a, **k):
        raise RuntimeError("network down")
    monkeypatch.setattr(slack, "http_post", boom)
    slack._NAME_CACHE.clear()
    assert slack.user_first_name("U1") is None


def test_certificate_client_assertion(client, env, monkeypatch):
    """The token request carries a JWT signed with the app's key, x5t = thumbprint."""
    import base64
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    _graph_env(monkeypatch)
    monkeypatch.setenv("SUPPORT_FROM_ADDRESS", "research@ncrc.example")
    thread = _thread(client, env)
    _away(env)       # the notice email only goes out when the user is away
    slack_post(client, reply_event(thread))
    form = env.graph.token_forms[0]
    assert "client_secret" not in form
    assert form["grant_type"] == "client_credentials"
    assert form["scope"] == "https://graph.microsoft.com/.default"
    assert form["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"

    def b64(seg):
        return base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4))
    head, body, sig = form["client_assertion"].split(".")
    header, claims = json.loads(b64(head)), json.loads(b64(body))
    assert header["alg"] == "RS256"
    assert b64(header["x5t"]) == bytes.fromhex(TEST_THUMBPRINT)
    assert claims["aud"] == "https://login.microsoftonline.com/00000000-0000-4000-8000-000000000001/oauth2/v2.0/token"
    assert claims["iss"] == claims["sub"] == "00000000-0000-4000-8000-000000000002"
    assert claims["exp"] > claims["nbf"] and claims["jti"]
    TEST_PUBLIC_KEY.verify(b64(sig), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
    assert env.graph.sends[0]["message"]["from"] == {"emailAddress": {"address": "research@ncrc.example"}}


def test_client_secret_fallback(client, env, monkeypatch):
    _graph_env(monkeypatch, cert=False)
    thread = _thread(client, env)
    _away(env)       # the notice email only goes out when the user is away
    slack_post(client, reply_event(thread))
    form = env.graph.token_forms[0]
    assert form["client_secret"] == "secret-placeholder" and "client_assertion" not in form
    assert len(env.graph.sends) == 1


def test_staff_reply_shows_the_first_name_of_listed_staff(client, env):
    thread = _thread(client, env)
    event = reply_event(thread, text="Happy to help.")
    event["event"]["user"] = "U7X3KCV1N"
    assert slack_post(client, event).status_code == 200
    staff = [m for m in messages(client) if m["sender"] == "staff"]
    assert staff[0]["name"] == "Jay, NCRC staff"


def test_staff_label_list_can_be_extended_and_unknown_people_stay_generic(monkeypatch):
    from justdata.main.support import config
    assert config.staff_label("UJMPJK01E") == "Jad, NCRC staff"
    assert config.staff_label("U_NOT_LISTED") == "NCRC staff" and config.staff_label(None) == "NCRC staff"
    monkeypatch.setenv("SUPPORT_STAFF_NAMES", "U_NEW: Dana ,bad-entry,U7X3KCV1N:Jason")
    assert config.staff_label("U_NEW") == "Dana, NCRC staff"
    assert config.staff_label("U7X3KCV1N") == "Jason, NCRC staff"     # the env list overrides the built-in one


def test_chat_window_polls_fast_while_waiting_and_slow_when_hidden():
    js = (Path(__file__).resolve().parents[2] / "justdata/shared/web/static/js/support-chat.js").read_text(encoding="utf-8")
    assert "WAITING_POLL_MS = 3000" in js and "OPEN_POLL_MS = 8000" in js and "CLOSED_POLL_MS = 120000" in js
    assert "!document.hidden" in js and "visibilitychange" in js
    assert "m.name || 'NCRC staff'" in js


def test_chat_window_states_the_staffed_hours_and_offers_feedback_when_away():
    root = Path(__file__).resolve().parents[2]
    html = (root / "justdata/shared/web/templates/partials/_support_chat.html").read_text(encoding="utf-8")
    flat = " ".join(html.split())
    assert "Staff answer questions 9 am to 5 pm ET, Monday through Friday, except holidays." in flat
    assert "Staff are away right now." in flat and "Chat is staffed 9 am to 5 pm ET, Monday through Friday, except holidays." in flat
    assert 'id="supportChatFeedback"' in html and "sensitive personal or financial information" in flat
    js = (root / "justdata/shared/web/static/js/support-chat.js").read_text(encoding="utf-8")
    assert "America/New_York" in js and "STAFFED_FROM = 9 * 60" in js and "STAFFED_UNTIL = 17 * 60" in js
    assert "'Sat'" in js and "'Sun'" in js and "getElementById('eaFeedback')" in js


def test_holidays_follow_the_handbook_names_and_the_usual_weekend_rule():
    from datetime import date
    from justdata.main.support import hours
    h26, h27 = hours.holidays_for_year(2026), hours.holidays_for_year(2027)
    assert h26[date(2026, 1, 19)] == "Martin Luther King Jr. Day" and date(2026, 2, 16) in h26 and date(2026, 5, 25) in h26
    assert h26[date(2026, 7, 3)] == "Independence Day (observed)"        # July 4, 2026 is a Saturday
    assert h26[date(2026, 10, 12)] == "Indigenous Peoples' Day" and h26[date(2026, 11, 3)] == "Election Day"
    assert date(2026, 11, 26) in h26 and h26[date(2026, 11, 27)] == "the day after Thanksgiving"
    assert h26[date(2026, 12, 25)] == "Christmas Day"
    assert [d.day for d in sorted(d for d in h26 if d.month == 12 and d.day > 25)] == [28, 29, 30, 31]   # weekdays only
    assert h27[date(2027, 6, 18)] == "Juneteenth (observed)"             # June 19, 2027 is a Saturday
    assert h27[date(2027, 7, 5)] == "Independence Day (observed)"        # July 4, 2027 is a Sunday
    assert h27[date(2027, 12, 24)] == "Christmas Day (observed)"         # December 25, 2027 is a Saturday
    assert all(d.weekday() < 5 for d in list(h26) + list(h27))           # never a weekend day


def test_2027_closures_match_ncrcs_published_list():
    """NCRC's 2027 holiday list (received 2026-12-14; L5 "NCRC 2027 Holiday Schedule (canonical)")."""
    from datetime import date, timedelta
    from justdata.main.support import hours
    h = hours.holidays_for_year(2027)
    week = [date(2027, 6, 28) + timedelta(days=i) for i in range(5)]       # Independence Day Week, Monday to Friday
    assert all(h[d] == "Independence Day Week" for d in week)
    assert h[date(2027, 7, 5)] == "Independence Day (observed)"
    expected = {date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 5, 31), date(2027, 6, 18),
                *week, date(2027, 7, 5), date(2027, 9, 6), date(2027, 10, 11), date(2027, 11, 2), date(2027, 11, 11),
                date(2027, 11, 25), date(2027, 11, 26), date(2027, 12, 24),
                *[date(2027, 12, d) for d in range(27, 32)]}
    assert set(h) == expected
    assert hours.closures(today=date(2027, 6, 29))["2027-06-30"] == "Staff are out for Independence Day Week."
    assert "2027-06-29" not in hours.holidays_for_year(2026) and not hours.EXTRA_CLOSURES.get(2026)


def test_temporary_closures_parse_ranges_win_over_holidays_and_bad_entries_are_skipped(monkeypatch):
    from datetime import date
    from justdata.main.support import hours
    raw = "2026-12-28..2026-12-30=Staff are at a conference.; 2027-01-05=Team meeting. ;nonsense;2026-13-45=bad;2026-12-02..2026-12-01=backwards"
    got = hours.temporary_closures(raw)
    assert sorted(got) == [date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30), date(2027, 1, 5)]
    assert got[date(2026, 12, 29)] == "Staff are at a conference." and got[date(2027, 1, 5)] == "Team meeting."
    assert hours.temporary_closures("2026-12-02") == {date(2026, 12, 2): "Staff are away."}   # no note: a default
    monkeypatch.setenv("SUPPORT_CLOSED_DATES", "2026-12-25=Everyone is at the annual meeting.")
    c = hours.closures(today=date(2026, 12, 11))
    assert c["2026-12-25"] == "Everyone is at the annual meeting."        # temporary beats the holiday
    assert c["2026-12-28"] == "Staff are out for the year-end closure." and "2026-12-10" not in c


def test_chat_window_gets_the_closed_days_and_reads_them():
    import json as _json
    from justdata.main.support import hours
    assert isinstance(_json.loads(hours.closures_json()), dict)
    root = Path(__file__).resolve().parents[2]
    html = (root / "justdata/shared/web/templates/partials/_support_chat.html").read_text(encoding="utf-8")
    assert "data-closures=" in html and "support_closures_json" in html and "except holidays" in " ".join(html.split())
    js = (root / "justdata/shared/web/static/js/support-chat.js").read_text(encoding="utf-8")
    assert "data-closures" in js and "closures[key]" in js and "supportChatAwayWhy" in js
