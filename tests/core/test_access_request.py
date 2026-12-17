"""The public access request flow (main/access_request): the page, the confirmation email, the private finish
page, limits, the gate, the testing outbox and logging. Mail, Turnstile, Firestore and matching are all faked;
nothing here reaches the network. Every address ends in .example, .test or example.org."""
import logging
import re
import sys
import threading
import types
from dataclasses import dataclass
from datetime import timedelta

import pytest

from justdata.main.access_request import blueprint as bp_mod
from justdata.main.access_request import config, mailer, slack_post, store as astore, turnstile
from tests.core.test_support_chat import FakeResp, sign_in
from tests.core.test_support_contact import CHANNEL, client, doors  # noqa: F401  (fixtures)

ORIGIN = {"Origin": "http://localhost"}
BASE = "https://flow.example.org"
EMAIL = "Pat.Doe@Example.Org"
FINISH_RE = re.compile(r"/request-access/finish/([A-Za-z0-9_-]+)")
INJECT = '"><script>alert(1)</script><img src=x onerror=alert(2)>'


# ------------------------------------------------------------------ fake Firestore with transactions

class Snap:
    def __init__(self, ref, data):
        self.reference, self.id, self._data, self.exists = ref, ref.id, data, data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class Ref:
    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path[-1]

    def get(self, transaction=None):
        return Snap(self, self.db.docs.get(self.path))

    def set(self, value):
        self.db.docs[self.path] = dict(value)

    def update(self, value):
        self.db.docs[self.path].update(value)

    def delete(self):
        self.db.docs.pop(self.path, None)


class Query:
    def __init__(self, coll, filters=(), order=None, n=None):
        self.coll, self.filters, self.order, self.n = coll, filters, order, n

    def where(self, field, op, value):
        return Query(self.coll, self.filters + ((field, op, value),), self.order, self.n)

    def order_by(self, field, direction="ASCENDING"):
        return Query(self.coll, self.filters, (field, direction), self.n)

    def limit(self, n):
        return Query(self.coll, self.filters, self.order, n)

    def stream(self):
        rows = self.coll.all()
        for field, op, value in self.filters:
            def ok(d, field=field, op=op, value=value):
                v = d.get(field)
                if op == "==":
                    return v == value
                return v is not None and op == "<=" and v <= value
            rows = [s for s in rows if ok(s.to_dict())]
        if self.order:
            rows.sort(key=lambda s: s.to_dict().get(self.order[0]), reverse=self.order[1] == "DESCENDING")
        return rows[:self.n] if self.n else rows


class Coll(Query):
    def __init__(self, db, name):
        self.db, self.name = db, name
        super().__init__(self)

    def document(self, key=None):
        self.db.auto += 1
        return Ref(self.db, (self.name, key or f"auto{self.db.auto}"))

    def all(self):
        return [Snap(Ref(self.db, p), d) for p, d in list(self.db.docs.items()) if p[0] == self.name]


class Db:
    def __init__(self):
        self.docs = {}
        self.auto = 0
        self.broken = False

    def collection(self, name):
        return Coll(self, name)

    def count(self, prefix):
        return sum(1 for p in self.docs if p[0].startswith(prefix))

    def rows(self, prefix):
        return [d for p, d in self.docs.items() if p[0].startswith(prefix)]


_txn_lock = threading.RLock()


def _runner(db, fn):
    if db.broken:
        raise RuntimeError("firestore down")
    with _txn_lock:
        return fn(None)


# ------------------------------------------------------------------ fake matching

@dataclass(frozen=True)
class Company:
    id: str
    name: str
    city: str
    state: str
    secret_note: str = "hubspot-only-field"     # a field the visitor must never see


class FakeMatching(types.ModuleType):
    Company = Company

    def __init__(self):
        super().__init__("justdata.main.access_request.matching")
        self.by_email = [Company("c1", "Example Housing Alliance", "Raleigh", "NC"),
                         Company("c2", "Example Lending Fund", "Durham", "NC")]
        self.by_name = [Company(f"n{i}", f"Example Org {i}", "Austin", "TX") for i in range(8)]
        self.directory = {c.id: c for c in self.by_email + self.by_name}
        self.facts = {"contact_exists": True, "membership_status": "lapsed"}
        self.name_queries, self.fact_calls = [], []

    def is_personal_email(self, email):
        return email.endswith("@gmail.example") or email.endswith("@mail.test")

    def suggest_by_email(self, email, limit=5):
        return self.by_email[:limit]

    def suggest_by_name(self, query, limit=5):
        self.name_queries.append(query)
        return self.by_name            # more than the limit on purpose: the route must cap

    def get_company(self, company_id):
        return self.directory.get(company_id)

    def email_matches_company(self, email, company_id):
        return True

    def staff_facts(self, email, company_id):
        self.fact_calls.append((email, company_id))
        return dict(self.facts)


@pytest.fixture
def flow(doors, client, monkeypatch):  # noqa: F811
    """The flow on, fakes in place. doors supplies Graph (mail) and the channel address."""
    db = Db()
    astore.set_store_factory(lambda: astore.AccessStore(db))
    astore.set_transaction_runner(_runner)
    matching = FakeMatching()
    monkeypatch.setitem(sys.modules, "justdata.main.access_request.matching", matching)
    monkeypatch.setattr("justdata.main.access_request.matching", matching, raising=False)
    ts = types.SimpleNamespace(calls=[], ok=True, raises=False)

    def fake_post(url, data=None, timeout=None):
        ts.calls.append({"url": url, "data": data, "timeout": timeout})
        if ts.raises:
            raise TimeoutError("slow")
        return FakeResp({"success": ts.ok})

    monkeypatch.setattr(turnstile, "http_post", fake_post)
    monkeypatch.setenv("ACCESS_REQUEST_ENABLED", "true")
    monkeypatch.setenv("ACCESS_REQUEST_BASE_URL", BASE)
    for k in ("ACCESS_REQUEST_EMAIL_DAILY", "ACCESS_REQUEST_IP_HOURLY", "ACCESS_REQUEST_SITE_HOURLY",
              "ACCESS_OPT_IN_DEFAULT", "TURNSTILE_SITE_KEY", "TURNSTILE_SECRET_KEY", "SUPPORT_SITE_URL",
              "PUBLIC_BASE_URL", "JUSTDATA_ENV"):
        monkeypatch.delenv(k, raising=False)
    env = types.SimpleNamespace(db=db, graph=doors.graph, matching=matching, ts=ts, patch=monkeypatch,
                                client=client, doors=doors)
    yield env
    astore.set_store_factory(None)
    astore.set_transaction_runner(None)


def post_request(env, headers=ORIGIN, **over):
    body = {"name": "Pat Doe", "email": EMAIL, "group": "journalist", "purpose": "County lending",
            "website": "", "turnstile": "tok"}
    body.update(over)
    return env.client.post("/request-access", json=body, headers=headers)


def _to(send):
    return [r["emailAddress"]["address"] for r in send["message"]["toRecipients"]]


def confirmations(env):
    return [s["message"] for s in env.graph.sends
            if _to(s) != [CHANNEL] and s["message"]["subject"] == mailer.SUBJECT]


def channel_posts(env):
    return [s["message"] for s in env.graph.sends if _to(s) == [CHANNEL]]


def token_of(env):
    return FINISH_RE.search(confirmations(env)[-1]["body"]["content"]).group(1)


def start(env, **over):
    assert post_request(env, **over).status_code == 200
    return token_of(env)


def finish_body(**over):
    body = {"name": "Pat Doe", "job_title": "Policy analyst",
            "organization": {"kind": "matched", "company_id": "c1"}, "opt_in": True,
            "group": "regulator", "purpose": "Tract lending", "wording_version": config.wording_version()}
    body.update(over)
    return body


def confirm(env, token, headers=ORIGIN, **over):
    return env.client.post(f"/request-access/finish/{token}", json=finish_body(**over), headers=headers)


def search(env, token, q="exam", headers=ORIGIN):
    return env.client.post(f"/request-access/finish/{token}/companies", json={"q": q}, headers=headers)


def set_production_keys(env):
    env.patch.setenv("TURNSTILE_SITE_KEY", "real-site-key")
    env.patch.setenv("TURNSTILE_SECRET_KEY", "real-secret-key")


# ================================================================== the public page

def test_page_is_server_rendered_with_statement_form_honeypot_and_privacy_line(flow):
    r = flow.client.get("/request-access")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "<title>Request access to JustData | NCRC</title>" in html
    from justdata.main import landing_content as lc
    assert lc.ACCESS_STATEMENT in html
    for needle in ('name="name"', 'name="email"', 'name="group"', 'name="purpose"', 'name="website"',
                   "What do you want to look up?", "I am (optional)",
                   "NCRC uses these details to answer your request and may contact you about it."):
        assert needle in html
    assert '<link rel="canonical" href="https://justdata.org/request-access">' in html
    assert re.search(r'<meta name="description" content="Request access to JustData', html)
    main = html.split("<main")[1].split("</main>")[0]
    assert "mailto:" not in html and CHANNEL not in html
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", main)          # no email address in the page content


def test_page_is_indexable_in_production_and_noindex_elsewhere(flow):
    set_production_keys(flow)
    flow.patch.setenv("JUSTDATA_ENV", "production")
    assert "X-Robots-Tag" not in flow.client.get("/request-access").headers
    flow.patch.setenv("JUSTDATA_ENV", "staging")
    assert flow.client.get("/request-access").headers["X-Robots-Tag"] == "noindex, nofollow"


def test_turnstile_widget_uses_the_site_key_and_never_the_secret(flow):
    flow.patch.setenv("TURNSTILE_SITE_KEY", "site-key-xyz")
    flow.patch.setenv("TURNSTILE_SECRET_KEY", "secret-key-xyz")
    html = flow.client.get("/request-access").get_data(as_text=True)
    assert 'data-sitekey="site-key-xyz"' in html and "secret-key-xyz" not in html


# ================================================================== ready() and the gate

@pytest.mark.parametrize("unset", ["GRAPH_TENANT_ID", "SUPPORT_CHANNEL_EMAIL", "ACCESS_REQUEST_BASE_URL"])
def test_incomplete_setup_leaves_every_route_behind_the_gate(flow, unset):
    assert flow.client.get("/request-access").status_code == 200
    flow.patch.delenv(unset)
    assert config.switched_on() and not config.enabled() and not config.ready()
    for method, path in (("get", "/request-access"), ("post", "/request-access"),
                         ("get", "/request-access/finish/abc"), ("post", "/request-access/finish/abc"),
                         ("post", "/request-access/finish/abc/companies")):
        r = getattr(flow.client, method)(path, headers=ORIGIN, **({"json": {}} if method == "post" else {}))
        closed = getattr(flow.client, method)("/some-closed-page", headers=ORIGIN,
                                              **({"json": {}} if method == "post" else {}))
        assert (r.status_code, r.get_data()) == (closed.status_code, closed.get_data()), (method, path)


def test_ready_needs_real_turnstile_keys_in_production(flow):
    flow.patch.setenv("JUSTDATA_ENV", "production")
    assert not config.ready()                                   # unset keys: off in production
    flow.patch.setenv("TURNSTILE_SITE_KEY", config.TURNSTILE_TEST_SITE_KEY)
    flow.patch.setenv("TURNSTILE_SECRET_KEY", config.TURNSTILE_TEST_SECRET_KEY)
    assert not config.ready()                                   # Cloudflare's test keys: off in production
    flow.patch.setenv("TURNSTILE_SITE_KEY", "real-site")
    flow.patch.setenv("TURNSTILE_SECRET_KEY", "real-secret")
    assert config.ready()
    flow.patch.setenv("JUSTDATA_ENV", "staging")
    flow.patch.delenv("TURNSTILE_SITE_KEY")
    assert config.ready()
    assert config.turnstile_keys() == (config.TURNSTILE_TEST_SITE_KEY, "real-secret")


@pytest.mark.parametrize("env", [None, "staging", "testing", "production"])
def test_gate_admits_request_paths_when_enabled_in_every_environment(flow, env):
    set_production_keys(flow)
    if env:
        flow.patch.setenv("JUSTDATA_ENV", env)
    assert flow.client.get("/request-access").status_code == 200            # signed out
    gone = flow.client.get("/request-access/finish/nope")
    assert gone.status_code == 404 and "expired or was already used" in gone.get_data(as_text=True)
    for lookalike in ("/request-accessX", "/request-access2", "/request-accessories"):
        assert flow.client.get(lookalike).status_code == 401, lookalike    # still behind the gate


@pytest.mark.parametrize("env", [None, "staging", "testing", "production"])
def test_gate_is_unchanged_when_the_flow_is_off(flow, env):
    flow.patch.setenv("ACCESS_REQUEST_ENABLED", "false")
    if env:
        flow.patch.setenv("JUSTDATA_ENV", env)
    other = flow.client.get("/some-closed-page")
    for path in ("/request-access", "/request-access/finish/abc"):
        r = flow.client.get(path)
        assert (r.status_code, r.get_data()) == (other.status_code, other.get_data())
    closed_post = flow.client.post("/some-closed-page", json={}, headers=ORIGIN)
    off_post = flow.client.post("/request-access", json={}, headers=ORIGIN)
    assert (off_post.status_code, off_post.get_data()) == (closed_post.status_code, closed_post.get_data())
    assert not config.gate_admits("/request-access") and not config.gate_admits("/request-access/finish/x")


def test_off_means_staff_get_the_same_404_as_today(flow):
    flow.patch.setenv("ACCESS_REQUEST_ENABLED", "")
    sign_in(flow.client, user_type="admin")
    assert flow.client.get("/request-access").status_code == 404


def test_gate_function_matches_exact_path_and_children_only(flow):
    assert config.gate_admits("/request-access") and config.gate_admits("/request-access/x/y")
    assert not config.gate_admits("/request-accessX") and not config.gate_admits("/request-access.html")
    assert not config.gate_admits("/")


# ================================================================== POST /request-access

def test_success_sends_one_confirmation_and_stores_only_the_token_hash(flow):
    r = post_request(flow)
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    [msg] = confirmations(flow)
    assert [x["emailAddress"]["address"] for x in msg["toRecipients"]] == [EMAIL] or \
        [x["emailAddress"]["address"] for x in msg["toRecipients"]] == ["pat.doe@example.org"]
    assert msg["body"]["contentType"] == "Text"
    body = msg["body"]["content"]
    token = token_of(flow)
    assert f"{BASE}/request-access/finish/{token}" in body
    assert "24 hours" in body and "ignore this email" in body
    assert "Pat" not in body and "County lending" not in body        # nothing typed is echoed back
    [rec] = flow.db.rows("access_requests_")
    assert rec["status"] == "pending" and rec["email"] == "pat.doe@example.org" and rec["name"] == "Pat Doe"
    assert rec["group"] == "journalist" and rec["personal_email"] is False and rec["env"] == "dev"
    assert rec["expires_at"] - rec["created_at"] == timedelta(hours=24)
    assert ("access_requests_dev", astore.hash_token(token)) in flow.db.docs
    assert token not in repr(flow.db.docs)


def test_link_uses_the_configured_base_not_the_host_header(flow):
    r = flow.client.post("/request-access", base_url="http://evil.test",
                         json={"name": "Pat", "email": EMAIL, "turnstile": "t"},
                         headers={"Origin": "http://evil.test"})
    assert r.status_code == 200
    body = confirmations(flow)[0]["body"]["content"]
    assert f"{BASE}/request-access/finish/" in body and "evil.test" not in body


def test_unknown_group_is_dropped_and_personal_email_is_flagged(flow):
    post_request(flow, group="<b>x</b>", email="pat@gmail.example")
    [rec] = flow.db.rows("access_requests_")
    assert rec["group"] == "" and rec["personal_email"] is True


def test_post_must_be_json_from_this_site(flow):
    assert flow.client.post("/request-access", data={"name": "x"}, headers=ORIGIN).status_code == 415
    assert post_request(flow, headers={}).status_code == 403
    assert post_request(flow, headers={"Origin": "https://evil.example"}).status_code == 403
    assert post_request(flow, headers={"Origin": "http://localhost.evil.example"}).status_code == 403
    assert len(confirmations(flow)) == 0
    assert post_request(flow, headers={"Referer": "http://localhost/request-access"}).status_code == 200
    assert len(confirmations(flow)) == 1


def test_honeypot_gets_the_normal_answer_and_nothing_happens(flow):
    r = post_request(flow, website="http://spam.example")
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert not confirmations(flow) and flow.db.count("access_requests_") == 0
    assert flow.ts.calls == []                                   # not even a Turnstile call


@pytest.mark.parametrize("over,field", [({"name": ""}, "name"), ({"name": "  \n "}, "name"),
                                        ({"email": "not an email"}, "email"), ({"email": ""}, "email"),
                                        ({"email": "a@b.example, c@d.example"}, "email")])
def test_invalid_fields_are_refused_without_sending(flow, over, field):
    r = post_request(flow, **over)
    assert r.status_code == 400 and r.get_json()["field"] == field
    assert not confirmations(flow)


def test_turnstile_failure_and_timeout_refuse_and_send_nothing(flow):
    flow.ts.ok = False
    assert post_request(flow).status_code == 400
    flow.ts.ok, flow.ts.raises = True, True
    assert post_request(flow).status_code == 400
    flow.ts.raises = False
    assert post_request(flow, turnstile="").status_code == 400
    assert not confirmations(flow) and flow.db.count("access_requests_") == 0
    assert all(c["timeout"] and c["timeout"] <= 10 for c in flow.ts.calls)


def test_turnstile_sends_the_secret_to_cloudflare_and_nothing_else_private(flow):
    flow.patch.setenv("TURNSTILE_SITE_KEY", "site-k")
    flow.patch.setenv("TURNSTILE_SECRET_KEY", "secret-k")
    post_request(flow, turnstile="widget-token")
    [call] = flow.ts.calls
    assert call["url"] == turnstile.VERIFY_URL
    assert call["data"]["secret"] == "secret-k" and call["data"]["response"] == "widget-token"
    assert "pat" not in repr(call).lower()


def test_same_answer_when_the_email_is_over_its_daily_limit(flow):
    first = post_request(flow)
    second = post_request(flow, name="Someone Else")
    assert (second.status_code, second.get_json()) == (first.status_code, first.get_json())
    assert len(confirmations(flow)) == 1 and flow.db.count("access_requests_dev") == 1
    flow.patch.setenv("ACCESS_REQUEST_EMAIL_DAILY", "2")
    post_request(flow)
    assert len(confirmations(flow)) == 2


def test_network_address_limit_gives_429(flow):
    flow.patch.setenv("ACCESS_REQUEST_IP_HOURLY", "2")
    hdr = {**ORIGIN, "X-Forwarded-For": "203.0.113.9"}
    assert post_request(flow, headers=hdr, email="a@a.example").status_code == 200
    assert post_request(flow, headers=hdr, email="b@b.example").status_code == 200
    r = post_request(flow, headers=hdr, email="c@c.example")
    assert r.status_code == 429 and "Too many requests" in r.get_json()["error"]
    other = {**ORIGIN, "X-Forwarded-For": "203.0.113.10"}
    assert post_request(flow, headers=other, email="d@d.example").status_code == 200
    assert len(confirmations(flow)) == 3


def test_site_wide_limit_gives_429(flow):
    flow.patch.setenv("ACCESS_REQUEST_SITE_HOURLY", "1")
    assert post_request(flow, email="a@a.example").status_code == 200
    assert post_request(flow, email="b@b.example").status_code == 429


def test_counters_are_keyed_by_hash_and_hold_no_address(flow):
    post_request(flow)
    keys = [p for p in flow.db.docs if p[0].startswith("access_request_limits_")]
    assert keys
    for p in keys:
        assert re.fullmatch(r"[0-9a-f]{64}", p[1])
    assert "pat.doe" not in repr(flow.db.rows("access_request_limits_"))


def test_unreadable_counters_refuse_to_send(flow):
    flow.db.broken = True
    r = post_request(flow)
    assert r.status_code == 503 and not confirmations(flow)


def test_storage_down_gives_503_not_a_false_check_email(flow):
    def down():
        raise astore.StoreUnavailable("no db")
    astore.set_store_factory(down)
    assert post_request(flow).status_code == 503


def test_failed_send_releases_the_email_count_so_the_person_can_retry(flow):
    calls = []
    flow.patch.setattr(mailer.notify, "send_message", lambda *a, **k: calls.append(a) or False)
    r = post_request(flow)
    assert r.status_code == 503 and r.get_json()["error"] == bp_mod.SERVER_TROUBLE   # not "Check your email"
    assert len(calls) == 1
    ref = astore.AccessStore(flow.db)._counter_ref("email", "pat.doe@example.org", astore.window_key(86400))
    assert flow.db.docs[ref.path]["count"] == 0


def test_expired_pending_records_are_deleted_seven_days_after_expiry(flow):
    s = astore.AccessStore(flow.db)
    now = astore.utcnow()
    s.create_pending("old", {"name": "x", "email": "o@o.example", "created_at": now - timedelta(days=9),
                             "expires_at": now - timedelta(days=8)})
    s.create_pending("recent", {"name": "x", "email": "r@r.example", "created_at": now - timedelta(days=3),
                                "expires_at": now - timedelta(days=2)})
    s.create_pending("done", {"name": "x", "email": "d@d.example", "created_at": now - timedelta(days=9),
                              "expires_at": now - timedelta(days=8)})
    assert s.confirm("done", {"job_title": "t"}, now - timedelta(days=8, hours=12))[0] == "ok"
    post_request(flow)                                               # cleanup runs on a request
    ids = {p[1] for p in flow.db.docs if p[0] == "access_requests_dev"}
    assert "old" not in ids and "recent" in ids and "done" in ids


# ================================================================== finish page

def test_finish_page_headers_prefill_and_no_analytics(flow):
    token = start(flow, name="Pat Doe")
    r = flow.client.get(f"/request-access/finish/{token}")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "no-store" and r.headers["Referrer-Policy"] == "no-referrer"
    assert r.headers["X-Robots-Tag"] == "noindex, nofollow" and 'content="noindex, nofollow"' in html
    assert 'value="Pat Doe"' in html and "pat.doe@example.org" in html
    main = html.split("<main")[1].split("</main>")[0]               # the sign-in modal has its own email field
    assert not re.search(r'<input[^>]*type="email"', main) and 'name="email"' not in main   # not editable
    assert "firebase-analytics" not in html and "data-public-analytics" not in html
    assert "gtag" not in html and "request_access_finish.js" in html
    assert "Your organization" in html and "Job title (optional)" in html and "Send request" in html
    assert "Your email address is confirmed." in html
    assert not re.search(r'id="fnTitle"[^>]*required', html)
    assert token not in html                                          # the page never repeats its own address
    assert 'rel="canonical"' not in html


def test_finish_page_offers_matches_for_a_work_address(flow):
    token = start(flow)
    html = flow.client.get(f"/request-access/finish/{token}").get_data(as_text=True)
    assert "Is one of these your organization?" in html and "None of these" in html
    assert "Example Housing Alliance" in html and "Raleigh, NC" in html
    assert "hubspot-only-field" not in html
    assert "Did you mean" in html                      # the live suggestions field is on the page too


def test_finish_page_for_a_personal_address_skips_the_matches(flow):
    token = start(flow, email="pat@gmail.example")
    html = flow.client.get(f"/request-access/finish/{token}").get_data(as_text=True)
    assert "Is one of these your organization?" not in html and "None of these" not in html
    assert 'id="fnOrg"' in html and "Did you mean" in html


def test_finish_page_updates_box_follows_the_setting(flow):
    token = start(flow)
    url = f"/request-access/finish/{token}"
    assert re.search(r'id="fnUpdates" name="opt_in" checked', flow.client.get(url).get_data(as_text=True))
    flow.patch.setenv("ACCESS_OPT_IN_DEFAULT", "false")
    html = flow.client.get(url).get_data(as_text=True)
    assert not re.search(r'id="fnUpdates" name="opt_in" checked', html) and 'id="fnUpdates"' in html
    assert config.OPT_IN_WORDING in html


def test_opening_the_link_changes_nothing(flow):
    token = start(flow)
    before = [dict(d) for d in flow.db.rows("access_requests_")]
    for _ in range(3):
        assert flow.client.get(f"/request-access/finish/{token}").status_code == 200
    assert [dict(d) for d in flow.db.rows("access_requests_")] == before
    assert flow.db.rows("access_requests_")[0]["status"] == "pending" and not channel_posts(flow)


def test_expired_used_and_unknown_links_show_the_same_page(flow):
    used = start(flow, email="u@u.example")
    assert confirm(flow, used).status_code == 200
    expired = start(flow, email="e@e.example")
    flow.db.docs[("access_requests_dev", astore.hash_token(expired))]["expires_at"] = (
        astore.utcnow() - timedelta(seconds=1))
    tokens = (used, expired, "unknown-token")
    pages = [flow.client.get(f"/request-access/finish/{t}") for t in tokens]
    assert {p.status_code for p in pages} == {404}
    assert len({p.get_data() for p in pages}) == 1
    page = pages[0].get_data(as_text=True)
    assert "expired or was already used" in page and 'href="/request-access"' in page
    assert pages[0].headers["Cache-Control"] == "no-store"
    for t in tokens:
        r = confirm(flow, t)
        assert r.status_code == 410 and r.get_json()["code"] == "unavailable"


def test_finish_page_escapes_the_name(flow):
    token = start(flow, name=INJECT)
    html = flow.client.get(f"/request-access/finish/{token}").get_data(as_text=True)
    assert "<script>alert(1)" not in html and "&lt;script&gt;" in html


# ================================================================== company search

def test_company_search_returns_five_at_most_with_four_fields(flow):
    token = start(flow)
    r = search(flow, token)
    rows = r.get_json()["companies"]
    assert r.status_code == 200 and len(rows) == 5
    assert set(rows[0]) == {"id", "name", "city", "state"}
    assert "hubspot-only-field" not in r.get_data(as_text=True)
    assert r.headers["Cache-Control"] == "no-store"


def test_company_search_needs_three_characters_and_does_not_count_short_ones(flow):
    token = start(flow)
    assert search(flow, token, "ex").get_json()["companies"] == []
    assert search(flow, token, "  e  ").get_json()["companies"] == []
    assert flow.matching.name_queries == []
    assert search(flow, token, "exa").get_json()["companies"]


def test_company_search_is_limited_to_twenty_per_token(flow):
    token = start(flow)
    for _ in range(20):
        assert search(flow, token).status_code == 200
    r = search(flow, token)
    assert r.status_code == 429 and len(flow.matching.name_queries) == 20
    other = start(flow, email="other@other.example")
    assert search(flow, other).status_code == 200


def test_company_search_needs_a_valid_pending_token_and_this_site(flow):
    assert search(flow, "unknown").status_code == 410
    token = start(flow)
    assert search(flow, token, headers={"Origin": "https://evil.example"}).status_code == 403
    assert flow.client.post(f"/request-access/finish/{token}/companies", data={"q": "exam"},
                            headers=ORIGIN).status_code == 415
    confirm(flow, token)
    assert search(flow, token).status_code == 410
    assert flow.matching.name_queries == []


def test_company_search_has_no_get(flow):
    token = start(flow)
    assert flow.client.get(f"/request-access/finish/{token}/companies").status_code == 405


# ================================================================== confirming

def test_confirm_stores_the_choice_and_posts_to_slack(flow):
    token = start(flow, group="regulator", purpose="Tract lending")
    r = confirm(flow, token, opt_in=True)
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert r.headers["Cache-Control"] == "no-store"
    [rec] = flow.db.rows("access_requests_")
    assert rec["status"] == "confirmed" and rec["job_title"] == "Policy analyst"
    assert rec["organization"] == {"kind": "matched", "company_id": "c1", "name": "Example Housing Alliance",
                                   "city": "Raleigh", "state": "NC"}
    assert rec["opt_in"]["value"] is True and rec["opt_in"]["default_checked"] is True
    assert rec["opt_in"]["wording"] == config.OPT_IN_WORDING and rec["opt_in"]["at"]
    assert rec["confirmed_at"] and rec["slack_posted_at"] and rec["purge_after"] is None
    [post] = channel_posts(flow)
    html = post["body"]["content"]
    assert post["subject"] == "JustData access request from Pat Doe"
    for needle in ("Name: Pat Doe", "Email: pat.doe@example.org", "Group: Regulator or government staff",
                   "Purpose: Tract lending", "Job title: Policy analyst",
                   "Organization: Example Housing Alliance (Raleigh, NC) (matched to an existing organization)",
                   "Wants NCRC updates: Yes", "Already in HubSpot: Yes", "Membership status: lapsed",
                   "Replying in this Slack thread will NOT reach the user"):
        assert needle in html
    assert "Personal email address" not in html and "staff list" not in html
    assert flow.matching.fact_calls == [("pat.doe@example.org", "c1")]


def test_updates_choice_no_and_a_new_organization(flow):
    token = start(flow)
    confirm(flow, token, opt_in=False, organization={"kind": "new", "name": "Brand New Co-op"})
    [rec] = flow.db.rows("access_requests_")
    assert rec["opt_in"]["value"] is False
    assert rec["organization"] == {"kind": "new", "company_id": "", "name": "Brand New Co-op",
                                   "city": "", "state": ""}
    html = channel_posts(flow)[0]["body"]["content"]
    assert "Wants NCRC updates: No" in html and "Brand New Co-op (new organization, typed by the person)" in html
    assert flow.matching.fact_calls == [("pat.doe@example.org", None)]


def test_updates_value_must_be_a_real_true(flow):
    token = start(flow)
    confirm(flow, token, opt_in="yes")
    assert flow.db.rows("access_requests_")[0]["opt_in"]["value"] is False


def test_personal_address_is_flagged_for_the_reviewer(flow):
    token = start(flow, email="pat@gmail.example")
    confirm(flow, token, organization={"kind": "new", "name": "Self"})
    assert "Flag: Personal email address" in channel_posts(flow)[0]["body"]["content"]


@pytest.mark.parametrize("status", ["CURRENT", "GRACE PERIOD", "LIFETIME MEMBER", "NATIONAL PARTNER",
                                    "RECIPROCAL", "current", "Grace Period", " lifetime  member ", "Reciprocal"])
def test_every_current_membership_status_adds_the_staff_list_line(flow, status):
    flow.matching.facts = {"contact_exists": False, "membership_status": status}
    token = start(flow)
    confirm(flow, token)
    html = channel_posts(flow)[0]["body"]["content"]
    assert slack_post.MEMBER_NOTE in html and "Already in HubSpot: No" in html
    assert slack_post.LAPSED_NOTE not in html
    assert "member organizations get access through their staff list" in html.lower()


def test_the_flagged_statuses_are_exactly_the_hubspot_membership_set(flow):
    from justdata.apps.hubspot.membership import _ACTIVE_MEMBERSHIP
    assert slack_post.active_statuses() == frozenset(_ACTIVE_MEMBERSHIP)
    for status in _ACTIVE_MEMBERSHIP:
        assert slack_post.membership_note(status) == slack_post.MEMBER_NOTE
        assert slack_post.membership_note(status.lower()) == slack_post.MEMBER_NOTE


@pytest.mark.parametrize("status", ["LAPSED", "lapsed", " Lapsed "])
def test_a_lapsed_member_gets_its_own_short_line(flow, status):
    flow.matching.facts = {"contact_exists": True, "membership_status": status}
    token = start(flow)
    confirm(flow, token)
    html = channel_posts(flow)[0]["body"]["content"]
    assert "This organization&#x27;s membership has lapsed." in html
    assert slack_post.MEMBER_NOTE not in html


@pytest.mark.parametrize("status", [None, "", "PROSPECT", "NON-MEMBER", "ACTIVE", "active"])
def test_other_statuses_add_no_membership_line(flow, status):
    flow.matching.facts = {"contact_exists": True, "membership_status": status}
    token = start(flow)
    confirm(flow, token)
    html = channel_posts(flow)[0]["body"]["content"]
    assert slack_post.MEMBER_NOTE not in html and "lapsed" not in html


def test_job_title_is_optional_and_slack_says_not_given(flow):
    token = start(flow)
    assert confirm(flow, token, job_title="").status_code == 200
    assert flow.db.rows("access_requests_")[0]["job_title"] == ""
    assert "Job title: Not given" in channel_posts(flow)[0]["body"]["content"]


def test_unknown_facts_read_as_unknown(flow):
    flow.matching.facts = {}
    token = start(flow)
    confirm(flow, token)
    html = channel_posts(flow)[0]["body"]["content"]
    assert "Already in HubSpot: Unknown" in html and "Membership status: Unknown" in html


def test_reply_link_is_built_only_from_the_validated_email(flow):
    token = start(flow)
    confirm(flow, token)
    html = channel_posts(flow)[0]["body"]["content"]
    href = re.search(r'<a href="(mailto:[^"]+)">Reply to Pat</a>', html).group(1)
    assert href.startswith("mailto:pat.doe@example.org?bcc=")
    assert "subject=Re%3A%20JustData%20access%20request" in href
    # A record whose email is not valid gets no link.
    _subject, body = slack_post.build({"name": "X", "email": 'a"><b>@x.example', "organization": {}}, {},
                                      bp_mod.GROUPS)
    assert "mailto:" not in body


def test_token_cannot_be_used_twice(flow):
    token = start(flow)
    assert confirm(flow, token).status_code == 200
    r = confirm(flow, token, name="Changed")
    assert r.status_code == 410 and len(channel_posts(flow)) == 1
    assert flow.db.rows("access_requests_")[0]["name"] == "Pat Doe"


def test_two_confirms_at_once_make_one_confirmation_and_one_post(flow):
    token = start(flow)
    barrier = threading.Barrier(2)
    results = []

    def go():
        with flow.client.application.test_client() as c:
            barrier.wait()
            r = c.post(f"/request-access/finish/{token}", json=finish_body(), headers=ORIGIN)
            results.append(r.status_code)

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [200, 410]
    assert len(channel_posts(flow)) == 1


def test_expired_token_cannot_confirm(flow):
    token = start(flow)
    flow.db.docs[("access_requests_dev", astore.hash_token(token))]["expires_at"] = (
        astore.utcnow() - timedelta(seconds=1))
    assert confirm(flow, token).status_code == 410 and not channel_posts(flow)
    assert flow.db.rows("access_requests_")[0]["status"] == "pending"


def test_expiry_is_exactly_24_hours(flow):
    s = astore.AccessStore(flow.db)
    now = astore.utcnow()
    s.create_pending("h", {"name": "n", "email": "e@e.example", "created_at": now})
    assert s.usable("h", now + timedelta(hours=23, minutes=59)) is not None
    assert s.usable("h", now + timedelta(hours=24)) is None


def test_forged_company_ids_are_refused(flow):
    token = start(flow)
    for forged in ("nope", "../../x", "c1' OR '1'='1", "", "x" * 500):
        r = confirm(flow, token, organization={"kind": "matched", "company_id": forged})
        assert r.status_code == 400 and r.get_json()["field"] == "organization"
    assert flow.db.rows("access_requests_")[0]["status"] == "pending" and not channel_posts(flow)


def test_company_details_sent_by_the_browser_are_ignored(flow):
    token = start(flow)
    confirm(flow, token, organization={"kind": "matched", "company_id": "c2", "name": "Evil Inc",
                                       "city": "Nowhere", "state": "ZZ", "membership_status": "active"})
    org = flow.db.rows("access_requests_")[0]["organization"]
    assert org["name"] == "Example Lending Fund" and org["city"] == "Durham" and org["state"] == "NC"
    assert "Evil Inc" not in channel_posts(flow)[0]["body"]["content"]


@pytest.mark.parametrize("over,field", [
    ({"name": ""}, "name"), ({"organization": {}}, "organization"),
    ({"organization": {"kind": "new", "name": ""}}, "organization"), ({"organization": "c1"}, "organization")])
def test_confirm_validates_the_fields(flow, over, field):
    token = start(flow)
    r = confirm(flow, token, **over)
    assert r.status_code == 400 and r.get_json()["field"] == field
    assert flow.db.rows("access_requests_")[0]["status"] == "pending"


def test_confirm_needs_json_from_this_site(flow):
    token = start(flow)
    assert confirm(flow, token, headers={}).status_code == 403
    assert confirm(flow, token, headers={"Origin": "https://evil.example"}).status_code == 403
    assert flow.client.post(f"/request-access/finish/{token}", data="x", headers=ORIGIN).status_code == 415
    assert flow.db.rows("access_requests_")[0]["status"] == "pending"


def test_slack_failure_keeps_the_record_confirmed_and_logs_it(flow, caplog):
    flow.patch.setattr(bp_mod.contact, "deliver", lambda s, b: False)
    token = start(flow)
    with caplog.at_level(logging.INFO):
        r = confirm(flow, token)
    assert r.status_code == 200
    [rec] = flow.db.rows("access_requests_")
    assert rec["status"] == "confirmed" and rec["slack_posted_at"] is None
    assert any("NOT posted to Slack" in m for m in caplog.messages)


def test_fallback_address_gets_the_post_when_the_channel_send_fails(flow):
    flow.patch.setenv("SUPPORT_FALLBACK_EMAIL", "jay@example.org")
    token = start(flow)
    real = flow.graph

    def refuse_channel(url, headers=None, json=None, data=None, timeout=None):
        if json and CHANNEL in repr(json.get("message", {}).get("toRecipients")):
            real.sends.append(json)
            return FakeResp({}, status=500)
        return real(url, headers=headers, json=json, data=data, timeout=timeout)

    flow.patch.setattr("justdata.main.support.notify.http_post", refuse_channel)
    assert confirm(flow, token).status_code == 200
    assert flow.db.rows("access_requests_")[0]["slack_posted_at"]
    assert any(s["message"]["subject"].startswith("NOT POSTED TO SLACK") for s in flow.graph.sends)


def test_works_when_matching_cannot_be_loaded(flow):
    flow.patch.setitem(sys.modules, "justdata.main.access_request.matching", None)
    flow.patch.delattr("justdata.main.access_request.matching", raising=False)
    token = start(flow)
    html = flow.client.get(f"/request-access/finish/{token}").get_data(as_text=True)
    assert "Is one of these" not in html
    assert search(flow, token).get_json()["companies"] == []
    assert confirm(flow, token, organization={"kind": "matched", "company_id": "c1"}).status_code == 400
    assert confirm(flow, token, organization={"kind": "new", "name": "Typed Org"}).status_code == 200
    assert "Already in HubSpot: Unknown" in channel_posts(flow)[0]["body"]["content"]


def test_matching_that_raises_never_breaks_the_flow(flow):
    def boom(*a, **k):
        raise RuntimeError("bigquery down")
    for fn in ("is_personal_email", "suggest_by_email", "suggest_by_name", "staff_facts"):
        flow.patch.setattr(flow.matching, fn, boom)
    token = start(flow)
    assert flow.client.get(f"/request-access/finish/{token}").status_code == 200
    assert search(flow, token).get_json()["companies"] == []
    assert confirm(flow, token).status_code == 200


# ================================================================== HTML injection

def test_html_injection_in_every_field_is_escaped_everywhere(flow):
    token = start(flow, name=INJECT, purpose=INJECT, group=INJECT)
    page = flow.client.get(f"/request-access/finish/{token}").get_data(as_text=True)
    assert "<script>alert" not in page and "<img src=x" not in page
    r = confirm(flow, token, name=INJECT, job_title=INJECT, organization={"kind": "new", "name": INJECT})
    assert r.status_code == 200
    html = channel_posts(flow)[0]["body"]["content"]
    assert "<script>" not in html and "<img" not in html and "&lt;script&gt;" in html
    assert "onerror=alert(2)&gt;" in html
    # The confirmation email is plain text and holds nothing the visitor typed.
    assert "script" not in confirmations(flow)[0]["body"]["content"]


def test_injection_in_company_search_text_is_not_echoed(flow):
    token = start(flow)
    r = search(flow, token, INJECT)
    assert INJECT not in r.get_data(as_text=True)
    assert flow.matching.name_queries == [INJECT[:100]]


def test_control_characters_are_flattened(flow):
    messy = "Pat\r\nBcc: x@evil.example\x00Doe"
    token = start(flow, name=messy)
    assert confirm(flow, token, name=messy).status_code == 200
    subject = channel_posts(flow)[0]["subject"]
    assert "\n" not in subject and "\r" not in subject and "\x00" not in subject


# ================================================================== outbox (testing deploy only)

def admin(env):
    with env.client.session_transaction() as sess:
        sess["firebase_user"] = {"tester_checked_at": 1, "uid": "admin1", "email": "admin1@ncrc.org",
                                 "email_verified": True, "name": "Admin"}
        sess["user_type"] = "admin"


def test_testing_deploy_stores_fake_domain_mail_and_does_not_send(flow):
    flow.patch.setenv("JUSTDATA_ENV", "testing")
    for addr in ("a@tester.example", "b@team.test", "C@Deep.Sub.EXAMPLE"):
        assert post_request(flow, email=addr).status_code == 200
    assert confirmations(flow) == []
    rows = flow.db.rows("access_request_outbox_testing")
    assert len(rows) == 3 and rows[0]["subject"] == mailer.SUBJECT
    assert re.search(r"/request-access/finish/[\w-]+$", rows[0]["link"]) and rows[0]["link"] in rows[0]["body"]
    assert flow.db.rows("access_requests_testing")                # the request itself is stored as usual


def test_testing_deploy_with_real_keys_sends_to_real_domains(flow):
    set_production_keys(flow)
    flow.patch.setenv("JUSTDATA_ENV", "testing")
    for addr in ("a@example.org", "b@example.com", "c@notexample.test.org"):
        post_request(flow, email=addr)
    assert len(confirmations(flow)) == 3 and flow.db.count("access_request_outbox") == 0


@pytest.mark.parametrize("env", [None, "staging", "production"])
def test_outbox_is_impossible_outside_testing(flow, env):
    set_production_keys(flow)
    if env:
        flow.patch.setenv("JUSTDATA_ENV", env)
    assert not mailer.goes_to_outbox("a@tester.example")
    assert post_request(flow, email="a@tester.example").status_code == 200
    assert len(confirmations(flow)) == 1 and flow.db.count("access_request_outbox") == 0
    with pytest.raises(RuntimeError):
        astore.outbox_collection()
    with pytest.raises(RuntimeError):
        astore.OutboxStore(flow.db).add("a@tester.example", "s", "b", "l", "r")
    with pytest.raises(RuntimeError):
        astore.OutboxStore(flow.db).recent()
    admin(flow)
    page = flow.client.get("/admin/access-request-outbox")      # the unposted section works everywhere
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "Not posted to Slack" in html and "Stored confirmation emails" not in html
    assert flow.db.count("access_request_outbox") == 0


def test_outbox_page_is_staff_only_and_lists_stored_mail(flow):
    flow.patch.setenv("JUSTDATA_ENV", "testing")
    post_request(flow, email="a@tester.example")
    anon = flow.client.get("/admin/access-request-outbox")
    assert "tester.example" not in anon.get_data(as_text=True)
    sign_in(flow.client, user_type="member")
    assert "tester.example" not in flow.client.get("/admin/access-request-outbox").get_data(as_text=True)
    admin(flow)
    r = flow.client.get("/admin/access-request-outbox")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Access request outbox" in html and "a@tester.example" in html
    token = FINISH_RE.search(html).group(1)
    assert flow.client.get(f"/request-access/finish/{token}").status_code == 200   # the stored link works


def test_the_outbox_page_is_not_admitted_by_the_public_gate(flow):
    assert config.gate_admits("/admin/access-request-outbox") is False


# ================================================================== settings

def test_confirm_base_url_rules(flow):
    flow.patch.delenv("ACCESS_REQUEST_BASE_URL")
    assert config.confirm_base_url() == ""                       # no default off production
    flow.patch.setenv("SUPPORT_SITE_URL", "https://testing.example.org/")
    assert config.confirm_base_url() == "https://testing.example.org"
    flow.patch.setenv("ACCESS_REQUEST_BASE_URL", "https://explicit.example.org///")
    assert config.confirm_base_url() == "https://explicit.example.org"
    flow.patch.setenv("ACCESS_REQUEST_BASE_URL", "javascript:alert(1)")
    assert config.confirm_base_url() == ""
    flow.patch.setenv("JUSTDATA_ENV", "production")
    flow.patch.delenv("ACCESS_REQUEST_BASE_URL")
    assert config.confirm_base_url() == "https://justdata.org"   # SUPPORT_SITE_URL is not used in production
    flow.patch.setenv("ACCESS_REQUEST_BASE_URL", "http://insecure.example.org")
    assert config.confirm_base_url() == ""


def test_limit_settings_default_and_reject_bad_values(flow):
    assert (config.email_daily(), config.ip_hourly(), config.site_hourly()) == (1, 5, 100)
    flow.patch.setenv("ACCESS_REQUEST_EMAIL_DAILY", "3")
    flow.patch.setenv("ACCESS_REQUEST_IP_HOURLY", "abc")
    flow.patch.setenv("ACCESS_REQUEST_SITE_HOURLY", "-4")
    assert (config.email_daily(), config.ip_hourly(), config.site_hourly()) == (3, 5, 100)


def test_opt_in_default_setting(flow):
    assert config.opt_in_default() is True
    for off in ("0", "false", "No", "off"):
        flow.patch.setenv("ACCESS_OPT_IN_DEFAULT", off)
        assert config.opt_in_default() is False
    flow.patch.setenv("ACCESS_OPT_IN_DEFAULT", "true")
    assert config.opt_in_default() is True


def test_why_not_ready_names_settings_never_values(flow):
    flow.patch.delenv("SUPPORT_CHANNEL_EMAIL")
    flow.patch.delenv("ACCESS_REQUEST_BASE_URL")
    why = config.why_not_ready()
    assert "SUPPORT_CHANNEL_EMAIL" in why and "ACCESS_REQUEST_BASE_URL" in why
    flow.patch.setenv("ACCESS_REQUEST_ENABLED", "no")
    assert config.ready() is False


# ================================================================== logging

def test_no_log_line_holds_an_email_address_a_name_or_a_token(flow, caplog):
    caplog.set_level(logging.DEBUG)
    token = start(flow, email="log.check@example.org", name="Zelda Quux")
    flow.client.get(f"/request-access/finish/{token}")
    search(flow, token)
    confirm(flow, token, name="Zelda Quux", job_title="Dr Quux")
    confirm(flow, token)                                            # reuse
    flow.client.get("/request-access/finish/bad-token-value")      # unknown link
    flow.ts.ok = False
    post_request(flow, email="refused@example.org")                # robot check fails
    flow.ts.ok = True
    flow.patch.setattr(bp_mod.contact, "deliver", lambda s, b: False)
    t2 = start(flow, email="second@example.org")
    confirm(flow, t2)                                               # Slack fails
    flow.db.broken = True
    post_request(flow, email="third@example.org")                  # counters down
    flow.db.broken = False
    flow.patch.setenv("JUSTDATA_ENV", "testing")
    post_request(flow, email="fake@box.example")                   # outbox
    text = "\n".join(f"{r.getMessage()} {r.args}" for r in caplog.records)
    for forbidden in ("log.check", "example.org", "box.example", "Zelda", "Quux", token, t2, "bad-token-value",
                      astore.hash_token(token)):
        assert forbidden not in text, forbidden
    assert re.search(r"access request [0-9a-f]{8}:", text)          # records are named by 8 characters


def test_short_id_is_eight_characters():
    assert astore.short_id("a" * 64) == "a" * 8


# ================================================================== one meaning of "on"

def test_switched_on_but_incomplete_is_off_everywhere_at_once(flow, caplog):
    flow.patch.delenv("TURNSTILE_SITE_KEY", raising=False)
    flow.patch.setenv("JUSTDATA_ENV", "production")           # production needs real keys: they are missing
    assert config.switched_on() and not config.enabled()
    assert not config.gate_admits("/request-access")
    from justdata.main import crawl_rules
    assert "request-access" not in crawl_rules.robots_text() and "request-access" not in crawl_rules.sitemap_xml()
    assert flow.client.get("/request-access").status_code == 401           # the gate, as today
    assert "/request-access" not in flow.client.get("/").get_data(as_text=True)


def test_a_complete_setup_is_on_everywhere_at_once(flow):
    set_production_keys(flow)
    flow.patch.setenv("JUSTDATA_ENV", "production")
    from justdata.main import crawl_rules
    assert config.enabled() and config.gate_admits("/request-access")
    assert "request-access" in crawl_rules.robots_text() and "/request-access" in crawl_rules.sitemap_xml()
    assert 'href="/request-access"' in flow.client.get("/").get_data(as_text=True)
    assert flow.client.get("/request-access").status_code == 200


def test_incomplete_logs_one_warning_per_process_naming_settings_never_values(flow, caplog):
    flow.patch.setattr(config, "_warned", False)
    flow.patch.delenv("SUPPORT_CHANNEL_EMAIL")
    flow.patch.setenv("ACCESS_REQUEST_BASE_URL", "https://secret-value.example.org")
    flow.patch.delenv("ACCESS_REQUEST_BASE_URL")
    with caplog.at_level(logging.WARNING, logger=config.logger.name):
        for _ in range(25):
            assert config.enabled() is False
    warnings = [r for r in caplog.records if "ACCESS_REQUEST_ENABLED is on" in r.getMessage()]
    assert len(warnings) == 1
    assert "SUPPORT_CHANNEL_EMAIL" in warnings[0].getMessage() and "ACCESS_REQUEST_BASE_URL" in warnings[0].getMessage()
    assert "secret-value" not in warnings[0].getMessage() and "example.slack.com" not in warnings[0].getMessage()


def test_off_logs_nothing_and_enabled_makes_no_network_call(flow, caplog):
    flow.patch.setattr(config, "_warned", False)
    flow.patch.setenv("ACCESS_REQUEST_ENABLED", "false")
    with caplog.at_level(logging.DEBUG):
        assert config.enabled() is False
    assert not [r for r in caplog.records if "access request" in r.getMessage()]
    flow.patch.setenv("ACCESS_REQUEST_ENABLED", "true")
    flow.patch.setattr(turnstile, "http_post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    assert config.enabled() is True


# ================================================================== keep the token out of shared tools

def _signed_in_tester(env):
    with env.client.session_transaction() as sess:
        sess["firebase_user"] = {"tester_checked_at": 1, "uid": "t1", "email": "t1@example.org",
                                 "name": "Pat", "email_verified": True}
        sess["user_type"] = "tester"


def test_finish_page_has_no_chat_feedback_tour_or_early_access_note(flow):
    set_production_keys(flow)
    flow.patch.setenv("JUSTDATA_ENV", "testing")
    flow.patch.setenv("SLACK_BOT_TOKEN", "xoxb-test-not-real")
    flow.patch.setenv("SLACK_SIGNING_SECRET", "test-signing-secret-not-real")
    _signed_in_tester(flow)
    # Sanity: on an ordinary page these tools do render for this visitor, so the check below means something.
    home = flow.client.get("/contact").get_data(as_text=True)
    for marker in ('id="supportChat"', 'id="eaNote"', 'id="eaBadge"', "js/early-access.js", "js/tour.js", "js/hints.js"):
        assert marker in home, marker
    token = start(flow)
    for path in (f"/request-access/finish/{token}", "/request-access/finish/unknown-token"):
        page = flow.client.get(path).get_data(as_text=True)
        for marker in ('id="supportChat"', "support-chat.js", 'id="eaNote"', 'id="eaBadge"', "early-access",
                       "js/tour.js", "driver", "js/hints.js", "data-tour-start", "data-ea-feedback"):
            assert marker not in page, (path, marker)


def test_page_urls_lose_everything_after_the_finish_path(flow):
    flow.patch.setenv("SLACK_BOT_TOKEN", "xoxb-test-not-real")
    flow.patch.setenv("SLACK_SIGNING_SECRET", "test-signing-secret-not-real")
    from justdata.main.support import config as sc, contact
    dirty = "https://x.example.org/request-access/finish/SECRETTOKEN123?x=1#frag"
    assert sc.strip_private_path(dirty) == "https://x.example.org/request-access/finish/"
    assert sc.strip_private_path("https://x.example.org/lendsight/?a=1") == "https://x.example.org/lendsight/?a=1"
    assert contact._clean_page_url(dirty) == "https://x.example.org/request-access/finish/"
    from justdata.main.support import blueprint as chat_bp
    assert chat_bp._clean_page_url(dirty) == "https://x.example.org/request-access/finish/"
    # End to end through the feedback door: the token never reaches the channel email.
    sign_in(flow.client)
    r = flow.client.post("/support/feedback", json={"message": "hi", "page_url": dirty, "website": ""})
    assert r.status_code == 200
    assert "SECRETTOKEN123" not in repr(flow.graph.sends)
    assert "/request-access/finish/" in repr(flow.graph.sends)


def test_other_pages_still_render_the_shared_tools_exactly_as_before(flow):
    flow.patch.setenv("JUSTDATA_ENV", "testing")
    _signed_in_tester(flow)
    for path in ("/contact", "/about", "/"):
        page = flow.client.get(path).get_data(as_text=True)
        assert 'id="eaNote"' in page and "js/early-access.js" in page, path


# ================================================================== with the real matching module

@pytest.fixture
def real(flow):
    """The real matching.py over its own invented-name rows (tests/core/test_access_matching.py); the two
    BigQuery reads are replaced, so nothing reaches BigQuery."""
    import importlib
    from tests.core.test_access_matching import ROWS
    flow.patch.delitem(sys.modules, "justdata.main.access_request.matching", raising=False)
    flow.patch.delattr("justdata.main.access_request.matching", raising=False)
    real_matching = importlib.import_module("justdata.main.access_request.matching")
    real_matching.reset_cache()
    flow.patch.setitem(sys.modules, "justdata.main.access_request.matching", real_matching)
    flow.patch.setattr("justdata.main.access_request.matching", real_matching, raising=False)
    flow.patch.setattr(real_matching, "_fetch_rows", lambda: list(ROWS))
    seen = []

    class FakeBQ:
        def query(self, sql, job_config=None):
            seen.append(sql)
            rows = [1] if "hubspot.contacts" in sql else [{"membership_status": flow.status}]
            return types.SimpleNamespace(result=lambda: rows)

    flow.status = "CURRENT"
    flow.queries = seen
    flow.patch.setattr(real_matching, "_bq_client", lambda: FakeBQ())
    yield flow
    real_matching.reset_cache()


def test_real_matching_domain_match_search_confirm_and_staff_facts(real):
    token = start(real, email="pat@brookdalecdc.example")
    page = real.client.get(f"/request-access/finish/{token}").get_data(as_text=True)
    assert "Is one of these your organization?" in page
    assert "Community Development Corporation of Brookdale" in page and "Brookdale, ZZ" in page
    r = search(real, token, "CDC of Plainfield")
    rows = r.get_json()["companies"]
    assert rows[0] == {"id": "1", "name": "Community Development Corporation of Plainfield",
                       "city": "Plainfield", "state": "ZZ"}
    assert all(set(c) == {"id", "name", "city", "state"} for c in rows) and len(rows) <= 5
    assert confirm(real, token, organization={"kind": "matched", "company_id": "2"}).status_code == 200
    org = real.db.rows("access_requests_")[0]["organization"]
    assert org == {"kind": "matched", "company_id": "2", "name": "Community Development Corporation of Brookdale",
                   "city": "Brookdale", "state": "ZZ"}
    html = channel_posts(real)[0]["body"]["content"]
    assert "Already in HubSpot: Yes" in html and "Membership status: CURRENT" in html
    assert "member organizations get access through their staff list" in html.lower()


def test_real_matching_lapsed_and_forged_and_personal(real):
    real.status = "LAPSED"
    token = start(real, email="pat@gmail.com")
    page = real.client.get(f"/request-access/finish/{token}").get_data(as_text=True)
    assert "Is one of these" not in page                       # a personal address never gets domain matches
    assert confirm(real, token, organization={"kind": "matched", "company_id": "99999"}).status_code == 400
    assert confirm(real, token, organization={"kind": "matched", "company_id": "4"}).status_code == 200
    html = channel_posts(real)[0]["body"]["content"]
    assert "Flag: Personal email address" in html and "membership has lapsed" in html


def test_real_matching_new_organization_looks_up_the_contact_only(real):
    token = start(real, email="pat@nowhere.example")
    assert confirm(real, token, organization={"kind": "new", "name": "Invented Co-op"}).status_code == 200
    assert not any("hubspot.companies" in q for q in real.queries)
    assert "Membership status: Unknown" in channel_posts(real)[0]["body"]["content"]


# ================================================================== test keys: allowlist (item 1)

def digest_env(env, *addresses):
    env.patch.setenv("ACCESS_REQUEST_TEST_RECIPIENTS", ",".join(config.recipient_digest(a) for a in addresses))


@pytest.mark.parametrize("deployed", ["testing", "staging"])
def test_test_keys_on_a_deployed_site_refuse_real_addresses_and_store_nothing(flow, deployed):
    flow.patch.setenv("JUSTDATA_ENV", deployed)
    assert config.deployed_test_mode() and config.using_test_keys()
    r = post_request(flow, email="stranger@example.org")
    assert r.status_code == 403 and r.get_json()["error"] == "This is a test site. It can only email test addresses."
    assert confirmations(flow) == [] and flow.db.docs == {} and flow.ts.calls == []


def test_test_keys_on_testing_still_store_example_and_test_addresses_in_the_outbox(flow):
    flow.patch.setenv("JUSTDATA_ENV", "testing")
    assert post_request(flow, email="a@tester.example").status_code == 200
    assert post_request(flow, email="b@tester.test").status_code == 200
    assert confirmations(flow) == [] and flow.db.count("access_request_outbox_testing") == 2


def test_staging_has_no_outbox_so_example_addresses_are_refused_there(flow):
    flow.patch.setenv("JUSTDATA_ENV", "staging")
    assert post_request(flow, email="a@tester.example").status_code == 403


@pytest.mark.parametrize("deployed", ["testing", "staging"])
def test_allowlisted_digest_gets_real_mail_in_any_typed_form(flow, deployed):
    flow.patch.setenv("JUSTDATA_ENV", deployed)
    digest_env(flow, "owner@example.org", "someone@gmail.com")
    assert post_request(flow, email="Owner+test@Example.org").status_code == 200
    assert post_request(flow, email="some.one+x@googlemail.com").status_code == 200
    assert post_request(flow, email="notlisted@example.org").status_code == 403
    sent_to = [_to({"message": m})[0] for m in confirmations(flow)]
    assert sent_to == ["owner+test@example.org", "some.one+x@googlemail.com"]       # as typed (lowercased)


def test_real_keys_do_not_use_the_allowlist(flow):
    set_production_keys(flow)
    flow.patch.setenv("JUSTDATA_ENV", "testing")
    digest_env(flow, "owner@example.org")
    assert not config.deployed_test_mode()
    assert post_request(flow, email="anyone@example.org").status_code == 200
    flow.patch.setenv("JUSTDATA_ENV", "staging")
    assert post_request(flow, email="another@example.org").status_code == 200


def test_local_dev_and_production_are_unchanged(flow):
    assert not config.deployed_test_mode()
    assert post_request(flow, email="anyone@example.org").status_code == 200       # JUSTDATA_ENV unset
    flow.patch.setenv("JUSTDATA_ENV", "production")
    assert not config.ready() and flow.client.get("/request-access").status_code == 401   # no real keys, no flow


def test_digest_is_of_the_canonical_address_and_the_script_prints_only_it(flow, monkeypatch, capsys):
    assert config.recipient_digest("Pat.Doe+x@Gmail.com") == config.recipient_digest("patdoe@googlemail.com")
    import getpass, importlib.util, pathlib
    path = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "access_request_digest.py"
    spec = importlib.util.spec_from_file_location("digest_script", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "Owner+x@Example.org")
    assert mod.main() == 0
    out = capsys.readouterr().out
    assert out.strip() == config.recipient_digest("owner@example.org")
    assert "owner" not in out.lower() and "example.org" not in out


# ================================================================== canonical limits (item 2)

@pytest.mark.parametrize("a,b", [("pat@x.example", "PAT+news@x.example"), ("p.a.t@gmail.com", "pat+z@googlemail.com"),
                                 ("pat@gmail.com", "Pat.@gmail.com")])
def test_variants_of_one_address_share_one_daily_count(flow, a, b):
    assert post_request(flow, email=a).status_code == 200
    assert post_request(flow, email=b).status_code == 200
    assert len(confirmations(flow)) == 1


def test_dots_only_matter_outside_gmail_and_mail_goes_as_typed(flow):
    assert config.canonical_email("a.b+c@Corp.example") == "a.b@corp.example"
    assert config.canonical_email("a.b+c@GoogleMail.com") == "ab@gmail.com"
    post_request(flow, email="a.b@corp.example")
    post_request(flow, email="ab@corp.example")
    assert len(confirmations(flow)) == 2
    post_request(flow, email="c.d@gmail.com")
    assert _to({"message": confirmations(flow)[-1]}) == ["c.d@gmail.com"]


def test_email_daily_can_be_raised(flow):
    flow.patch.setenv("ACCESS_REQUEST_EMAIL_DAILY", "2")
    for _ in range(3):
        post_request(flow)
    assert len(confirmations(flow)) == 2


def test_ipv6_is_counted_by_its_64(flow):
    assert config.network_key("2001:db8:1:2:aaaa:bbbb:cccc:dddd") == config.network_key("2001:db8:1:2::1")
    assert config.network_key("2001:db8:1:2::1") != config.network_key("2001:db8:1:3::1")
    assert config.network_key("203.0.113.9") == "203.0.113.9"
    flow.patch.setenv("ACCESS_REQUEST_IP_HOURLY", "1")
    h1 = {**ORIGIN, "X-Forwarded-For": "2001:db8:1:2:aaaa::1"}
    h2 = {**ORIGIN, "X-Forwarded-For": "2001:db8:1:2:bbbb::2"}
    assert post_request(flow, headers=h1, email="a@a.example").status_code == 200
    assert post_request(flow, headers=h2, email="b@b.example").status_code == 429


def test_site_count_is_taken_last_and_only_for_an_email_that_goes_out(flow):
    def site_counts():
        return sum(d["count"] for p, d in flow.db.docs.items()
                   if p[0].startswith("access_request_limits_") and d["kind"].startswith("site"))
    post_request(flow)
    assert site_counts() == 2                                    # one hour count, one day count
    post_request(flow)                                           # same address: over its daily limit
    post_request(flow, turnstile="")                             # robot check fails
    post_request(flow, email="bad")                              # invalid
    assert site_counts() == 2


def test_a_daily_site_cap_exists_and_defaults_to_300(flow):
    assert config.site_daily() == 300
    flow.patch.setenv("ACCESS_REQUEST_SITE_DAILY", "1")
    assert post_request(flow, email="a@a.example").status_code == 200
    r = post_request(flow, email="b@b.example")
    assert r.status_code == 429 and "today" in r.get_json()["error"]
    assert len(confirmations(flow)) == 1
    # the refused one gave its email count back
    flow.patch.setenv("ACCESS_REQUEST_SITE_DAILY", "5")
    assert post_request(flow, email="b@b.example").status_code == 200


# ================================================================== the finish page asks again (items 3, 4, 5)

def test_finish_page_shows_group_and_purpose_prefilled_and_editable(flow):
    token = start(flow, group="journalist", purpose="County lending")
    html = flow.client.get(f"/request-access/finish/{token}").get_data(as_text=True)
    assert 'id="fnGroup"' in html and re.search(r'<option value="journalist" selected>', html)
    assert re.search(r'<textarea id="fnPurpose"[^>]*>County lending</textarea>', html)
    assert "I am (optional)" in html and "What do you want to look up? (optional)" in html


def test_what_is_submitted_on_the_finish_page_is_stored_and_posted(flow):
    token = start(flow, group="journalist", purpose="Stranger's purpose")
    confirm(flow, token, group="regulator", purpose="My own purpose", job_title="Examiner")
    rec = flow.db.rows("access_requests_")[0]
    assert rec["group"] == "regulator" and rec["purpose"] == "My own purpose"
    html = channel_posts(flow)[0]["body"]["content"]
    assert "Group: Regulator or government staff" in html and "Purpose: My own purpose" in html
    assert "Stranger" not in html


def test_finish_group_must_be_a_known_key(flow):
    token = start(flow)
    confirm(flow, token, group=["x"], purpose={"a": 1})
    rec = flow.db.rows("access_requests_")[0]
    assert rec["group"] == "" and rec["purpose"] == ""


def test_the_form_says_one_link_a_day(flow):
    assert "We send one link a day to each address." in flow.client.get("/request-access").get_data(as_text=True)


@pytest.mark.parametrize("email,org,expect", [
    ("pat@brookdalecdc.example", {"kind": "matched", "company_id": "2"}, "Email domain matches this organization: Yes"),
    ("pat@elsewhere.example", {"kind": "matched", "company_id": "2"}, "Email domain matches this organization: No"),
    ("pat@gmail.com", {"kind": "matched", "company_id": "2"}, "Email domain matches this organization: Personal address"),
    ("pat@elsewhere.example", {"kind": "new", "name": "Typed"}, "Email domain matches this organization: Not checked"),
    ("pat@sub.brookdalecdc.example", {"kind": "matched", "company_id": "2"}, "Email domain matches this organization: Yes"),
    ("pat@nodomain.example", {"kind": "matched", "company_id": "9"}, "Email domain matches this organization: Unknown"),
])
def test_slack_says_whether_the_email_domain_fits_the_organization(real, email, org, expect):
    token = start(real, email=email)
    assert confirm(real, token, organization=org).status_code == 200
    html = channel_posts(real)[0]["body"]["content"]
    assert expect in html
    page = real.client.get(f"/request-access/finish/{token}")
    assert "domain matches" not in page.get_data(as_text=True)        # never shown to the visitor


def test_email_matches_company_is_staff_only_and_never_raises(real):
    from justdata.main.access_request import matching
    assert matching.email_matches_company("x@plainfieldcdc.example", "1") is True
    assert matching.email_matches_company("x@other.example", "1") is False
    assert matching.email_matches_company("x@gmail.com", "1") is None
    assert matching.email_matches_company("x@plainfieldcdc.example", "nope") is None
    assert matching.email_matches_company("", "1") is None and matching.email_matches_company("x@y.example", "") is None
    real.patch.setattr(matching, "_get_index", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert matching.email_matches_company("x@plainfieldcdc.example", "1") is None


# ================================================================== never lose a confirmed request (item 6)

def test_an_unposted_confirmed_request_is_retried_on_a_later_post_oldest_first(flow):
    ok = {"v": False}
    real_deliver = bp_mod.contact.deliver
    flow.patch.setattr(bp_mod.contact, "deliver", lambda s, b: real_deliver(s, b) if ok["v"] else False)
    t1 = start(flow, email="one@one.example", name="First Person")
    confirm(flow, t1, name="First Person")
    t2 = start(flow, email="two@two.example", name="Second Person")
    confirm(flow, t2, name="Second Person")
    assert channel_posts(flow) == []
    for rec in flow.db.rows("access_requests_"):       # their first claims are old
        rec["slack_claimed_at"] = astore.utcnow() - timedelta(minutes=10)
    flow.db.docs[("access_requests_dev", astore.hash_token(t1))]["confirmed_at"] -= timedelta(hours=2)
    ok["v"] = True
    post_request(flow, email="three@three.example", name="Third Person")
    posts = [p["subject"] for p in channel_posts(flow)]
    assert posts == ["JustData access request from First Person", "JustData access request from Second Person"]
    assert all(r["slack_posted_at"] for r in flow.db.rows("access_requests_") if r["status"] == "confirmed")
    post_request(flow, email="four@four.example")
    assert len(channel_posts(flow)) == 2                                  # nothing is posted twice


def test_retries_stop_after_three_and_keep_the_record(flow):
    flow.patch.setattr(bp_mod.contact, "deliver", lambda s, b: False)
    token = start(flow)
    confirm(flow, token)
    key = ("access_requests_dev", astore.hash_token(token))
    for i in range(6):
        flow.db.docs[key]["slack_claimed_at"] = astore.utcnow() - timedelta(minutes=10)
        post_request(flow, email=f"n{i}@n{i}.example")
    rec = flow.db.docs[key]
    assert rec["status"] == "confirmed" and rec["slack_posted_at"] is None and rec["slack_retries"] == 3


def test_a_claimed_record_is_not_posted_by_a_second_instance(flow):
    flow.patch.setattr(bp_mod.contact, "deliver", lambda s, b: False)
    token = start(flow)
    confirm(flow, token)
    s = astore.AccessStore(flow.db)
    key = ("access_requests_dev", astore.hash_token(token))
    assert s.claim_post(astore.hash_token(token)) is None            # just claimed by the first post
    flow.db.docs[key]["slack_claimed_at"] = astore.utcnow() - timedelta(minutes=10)
    first = s.claim_post(astore.hash_token(token))
    second = s.claim_post(astore.hash_token(token))
    assert first is not None and second is None


def test_staff_facts_get_five_seconds_and_then_the_post_goes_without_them(flow):
    import time
    flow.patch.setattr(bp_mod, "FACTS_TIMEOUT_SECONDS", 0.2)
    flow.patch.setattr(flow.matching, "staff_facts", lambda e, c: time.sleep(1.5) or {"membership_status": "CURRENT"})
    token = start(flow)
    started = time.time()
    assert confirm(flow, token).status_code == 200
    assert time.time() - started < 1.3
    assert "Membership status: Unknown" in channel_posts(flow)[0]["body"]["content"]


def test_the_timeout_constant_is_five_seconds():
    import inspect
    assert inspect.signature(bp_mod._staff_facts) and bp_mod.FACTS_TIMEOUT_SECONDS == 5


def test_unposted_records_are_listed_for_staff_in_every_environment(flow):
    flow.patch.setattr(bp_mod.contact, "deliver", lambda s, b: False)
    token = start(flow, name="Waiting Person")
    confirm(flow, token, name="Waiting Person", organization={"kind": "new", "name": "Waiting Org"})
    admin(flow)
    html = flow.client.get("/admin/access-request-outbox").get_data(as_text=True)
    assert "Waiting Person" in html and "Waiting Org" in html and "pat.doe@example.org" in html
    assert astore.hash_token(token)[:8] in html and astore.hash_token(token) not in html
    assert token not in html          # JUSTDATA_ENV is unset here, so this is not the testing deploy


def test_posted_records_are_not_in_the_unposted_list(flow):
    token = start(flow, name="Posted Person")
    confirm(flow, token)
    admin(flow)
    html = flow.client.get("/admin/access-request-outbox").get_data(as_text=True)
    assert "Posted Person" not in html and "Every confirmed request has been posted" in html


# ================================================================== the token in the path (item 7)

def test_the_module_says_the_finish_address_is_in_request_logs():
    doc = bp_mod.__doc__
    assert "DOES appear in Cloud Run's request logs" in doc and "token-free" not in doc
    assert "none of its\nown log lines holds a token" in doc


# ================================================================== company search limits (item 8)

def test_company_search_has_network_and_site_limits_beside_the_per_link_one(flow):
    flow.patch.setattr(config, "COMPANY_SEARCHES_PER_IP_HOURLY", 3)
    t1 = start(flow, email="a@a.example")
    t2 = start(flow, email="b@b.example")
    assert [search(flow, t1).status_code for _ in range(3)] == [200, 200, 200]
    assert search(flow, t2).status_code == 429                    # another link, same network address
    flow.patch.setattr(config, "COMPANY_SEARCHES_PER_IP_HOURLY", 60)
    flow.patch.setattr(config, "COMPANY_SEARCHES_SITE_DAILY", 4)
    assert search(flow, t2).status_code == 200                    # the 4th for the site today
    assert search(flow, t2).status_code == 429
    assert config.COMPANY_SEARCHES_PER_IP_HOURLY == 60


def test_company_search_defaults(flow):
    assert (config.COMPANY_SEARCHES_PER_TOKEN, config.COMPANY_SEARCHES_PER_IP_HOURLY,
            config.COMPANY_SEARCHES_SITE_DAILY) == (20, 60, 2000)


# ================================================================== minor hardening (item 9)

WEIRD = [["x"], {"a": 1}, 7, 3.5, True, None, [[["deep"]]], {"a": {"b": [1, 2]}}, "", " "]


@pytest.mark.parametrize("value", WEIRD)
def test_non_string_input_never_gives_a_500(flow, value):
    flow.patch.setenv("ACCESS_REQUEST_IP_HOURLY", "100000")
    flow.patch.setenv("ACCESS_REQUEST_EMAIL_DAILY", "100000")
    for field in ("name", "email", "group", "purpose", "website", "turnstile"):
        r = post_request(flow, **{field: value})
        assert r.status_code < 500, (field, value, r.status_code)
    token = start(flow, email=f"w{abs(hash(repr(value))) % 9999}@w.example")
    for field in ("name", "job_title", "group", "purpose", "organization", "opt_in", "wording_version"):
        r = confirm(flow, token, **{field: value})
        assert r.status_code < 500, (field, value, r.status_code)
        if r.status_code == 200:
            break
    for q in WEIRD:
        assert search(flow, start(flow, email=f"s{abs(hash(repr(q) + repr(value))) % 99999}@s.example"), q).status_code < 500


def test_a_json_list_or_scalar_body_is_a_400_not_a_500(flow):
    for body in ([1, 2], "str", 5):
        assert flow.client.post("/request-access", json=body, headers=ORIGIN).status_code == 400
    token = start(flow)
    for body in ([1, 2], "str", 5):
        assert flow.client.post(f"/request-access/finish/{token}", json=body, headers=ORIGIN).status_code in (400, 409)
    assert flow.client.post("/request-access", data=b"{not json", content_type="application/json",
                            headers=ORIGIN).status_code == 400


def test_the_mailto_email_is_quoted(flow):
    _s, body = slack_post.build({"name": "X", "email": "o'brien+x@x.example", "organization": {}}, {}, bp_mod.GROUPS)
    assert "mailto:o%27brien%2Bx@x.example?bcc=" in body


def test_frame_ancestors_none_on_every_flow_route(flow):
    token = start(flow)
    responses = [flow.client.get("/request-access"), flow.client.get(f"/request-access/finish/{token}"),
                 flow.client.get("/request-access/finish/unknown"), post_request(flow, email="q@q.example"),
                 search(flow, token), confirm(flow, token), flow.client.post("/request-access", data="x")]
    for r in responses:
        assert r.headers["Content-Security-Policy"] == "frame-ancestors 'none'", r.status_code


def test_counter_ids_are_hmac_under_the_secret_key(flow):
    import hashlib, hmac
    post_request(flow)
    ids = {p[1] for p in flow.db.docs if p[0].startswith("access_request_limits_")}
    key = flow.client.application.secret_key.encode()
    day = astore.window_key(86400)
    assert hmac.new(key, f"email|pat.doe@example.org|{day}".encode(), hashlib.sha256).hexdigest() in ids
    assert hashlib.sha256(f"email|pat.doe@example.org|{day}".encode()).hexdigest() not in ids
    flow.client.application.secret_key = "another-secret"
    other = astore.AccessStore(flow.db)
    with flow.client.application.app_context():
        assert other._counter_ref("email", "pat.doe@example.org", day).id not in ids


def test_finish_submits_are_limited_to_twenty_per_link(flow):
    token = start(flow)
    codes = [confirm(flow, token, organization={}).status_code for _ in range(22)]
    assert codes[:20] == [400] * 20 and codes[20:] == [429, 429]
    assert flow.db.rows("access_requests_")[0]["status"] == "pending"


def test_a_changed_wording_is_refused_and_the_shown_version_is_stored(flow):
    token = start(flow)
    html = flow.client.get(f"/request-access/finish/{token}").get_data(as_text=True)
    assert f'data-wording-version="{config.wording_version()}"' in html
    r = confirm(flow, token, wording_version="deadbeef")
    assert r.status_code == 409 and "Reload" in r.get_json()["error"]
    assert confirm(flow, token, wording_version=None).status_code == 409
    assert flow.db.rows("access_requests_")[0]["status"] == "pending"
    assert confirm(flow, token).status_code == 200
    assert flow.db.rows("access_requests_")[0]["opt_in"]["wording_version"] == config.wording_version()
    flow.patch.setattr(config, "OPT_IN_WORDING", config.OPT_IN_WORDING + " More.")
    assert config.wording_version() != html.split('data-wording-version="')[1][:8]


# ================================================================== retention (item 10)

def test_purge_removes_expired_counters_old_outbox_rows_and_unconfirmed_records(flow):
    flow.patch.setenv("JUSTDATA_ENV", "testing")
    s = astore.AccessStore(flow.db)
    now = astore.utcnow()
    s.take("ip", "1.2.3.4", astore.window_key(3600), 5, keep_days=2)
    for p, d in flow.db.docs.items():
        if p[0].startswith("access_request_limits_"):
            d["expires_at"] = now - timedelta(minutes=1)
    s.take("ip", "5.6.7.8", astore.window_key(3600), 5, keep_days=2)         # still live
    out = astore.OutboxStore(flow.db)
    out.add("old@a.example", "s", "b", "l", "r1")
    out.add("new@a.example", "s", "b", "l", "r2")
    oldest = [d for p, d in flow.db.docs.items() if p[0] == "access_request_outbox_testing"][0]
    oldest["created_at"] = now - timedelta(days=8)
    s.create_pending("gone", {"name": "x", "email": "g@g.example", "created_at": now - timedelta(days=12),
                              "expires_at": now - timedelta(days=9)})
    assert s.purge_expired(now) == 3
    assert flow.db.count("access_request_limits_") == 1
    assert [d["record"] for p, d in flow.db.docs.items() if p[0] == "access_request_outbox_testing"] == ["r2"]
    assert ("access_requests_testing", "gone") not in flow.db.docs


def test_confirmed_records_get_a_keep_until_from_one_constant(flow):
    assert config.CONFIRMED_KEEP_MONTHS == 24
    token = start(flow)
    confirm(flow, token)
    rec = flow.db.rows("access_requests_")[0]
    gap = rec["keep_until"] - rec["confirmed_at"]
    assert timedelta(days=729) <= gap <= timedelta(days=731)
    flow.patch.setattr(config, "CONFIRMED_KEEP_MONTHS", 12)
    t2 = start(flow, email="b@b.example")
    confirm(flow, t2, name="Second Person")
    rec2 = [r for r in flow.db.rows("access_requests_") if r["email"] == "b@b.example"][0]
    assert timedelta(days=364) <= rec2["keep_until"] - rec2["confirmed_at"] <= timedelta(days=367)


def test_purge_deletes_confirmed_posted_records_past_keep_until_and_never_unposted_ones(flow):
    s = astore.AccessStore(flow.db)
    now = astore.utcnow()
    for key, posted in (("posted", now), ("unposted", None)):
        s.create_pending(key, {"name": "x", "email": f"{key}@x.example"})
        s.confirm(key, {}, now)
        flow.db.docs[("access_requests_dev", key)].update(keep_until=now - timedelta(days=1), slack_posted_at=posted)
    s.purge_expired(now)
    assert ("access_requests_dev", "posted") not in flow.db.docs and ("access_requests_dev", "unposted") in flow.db.docs


# ================================================================== account deletion (item 11)

def test_account_deletion_removes_access_requests_in_every_environment_by_email(flow):
    from tests.core.test_account_deletion import FakeAuth, FakeDb, _steps
    from justdata.main.auth.services import account_deletion as ad
    data = {"users": {"u1": {"email": "pat@example.org", "userType": "tester"}}}
    for env in ("testing", "staging", "production", "dev"):
        data[f"access_requests_{env}"] = {"mine": {"email": "pat@example.org", "name": "Pat"},
                                          "other": {"email": "someone@example.org", "name": "Else"}}
    db = FakeDb(data)
    result = ad.delete_account("u1", "self", email="Pat@Example.org", bigquery_client=object(), db=db,
                               firebase_auth=FakeAuth(db), bigquery_steps=_steps(db.order))
    assert result.ok and result.account_deleted
    for env in ("testing", "staging", "production", "dev"):
        assert list(db.data[f"access_requests_{env}"]) == ["other"]
        assert result.counts[f"access_requests_{env}"] == 1


def test_a_failed_access_request_deletion_keeps_the_account_so_it_can_be_retried(flow, monkeypatch):
    from tests.core.test_account_deletion import FakeAuth, FakeDb, _steps
    from justdata.main.auth.services import account_deletion as ad
    db = FakeDb({"users": {"u1": {"email": "pat@example.org", "userType": "tester"}}})
    monkeypatch.setattr(astore, "delete_requests_by_email", lambda d, e: (_ for _ in ()).throw(RuntimeError("down")))
    auth = FakeAuth(db)
    result = ad.delete_account("u1", "self", email="pat@example.org", bigquery_client=object(), db=db,
                               firebase_auth=auth, bigquery_steps=_steps(db.order))
    assert "access_requests" in result.failed and not result.ok and auth.deleted == []
