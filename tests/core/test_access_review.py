"""Staff review of access requests (/admin/access-requests) and the HubSpot write behind approval.
Fakes only: Firestore, matching, mail and HubSpot. Nothing here reaches the network, and a test fails if the
HubSpot HTTP function is ever called while the live gate is closed. Every address ends in .example or example.org."""
import json
import re
from datetime import timedelta, datetime, timezone

import pytest

from justdata.main.access_request import blueprint as bp_mod, config, hubspot, review, store as astore
from tests.core.test_access_request import (  # noqa: F401  (fixtures and helpers)
    BASE, EMAIL, INJECT, ORIGIN, Db, Ref, race, channel_posts, confirm, doors, client, flow, optimistic, start)
from tests.core.test_support_chat import sign_in

ADMIN = "admin1"


def admin(env, client=None):
    c = client or env.client
    sign_in(c, uid=ADMIN, user_type="admin")
    return c


def make(env, email="pat@example.org", name="Pat Doe", **over):
    """One confirmed request. Returns its record id."""
    token = start(env, email=email, name=name)
    assert confirm(env, token, name=name, **over).status_code == 200
    return astore.hash_token(token)


def doc(env, rid):
    return env.db.docs[("access_requests_dev", rid)]


def shows_review(resp) -> bool:
    """The review page itself (a refused visitor is sent to the landing page, so check the content)."""
    return resp.status_code == 200 and 'id="accessReview"' in resp.get_data(as_text=True)


APPROVE = {"level": "tester", "days": 90, "reason": "Reporter covering lending in North Carolina"}


def act(env, rid, action, body=None, headers=ORIGIN, client=None):
    c = client or env.client
    if body is None:
        body = dict(APPROVE) if action == "approve" else {}
    return c.post(f"/admin/access-requests/{rid}/{action}", json=body, headers=headers)


@pytest.fixture(autouse=True)
def no_real_hubspot(monkeypatch):
    """Any HubSpot network call in any test is a failure unless the test installs its own fake."""
    def boom(*a, **k):
        raise AssertionError("HubSpot was called")
    monkeypatch.setattr(hubspot, "_http", boom)
    for k in ("ACCESS_HUBSPOT_WRITE", "ACCESS_HUBSPOT_WRITE_TOKEN", "ACCESS_HUBSPOT_LEGAL_BASIS",
              "ACCESS_HUBSPOT_UPDATES_PROPERTY", "ACCESS_HUBSPOT_SOURCE_PROPERTY", "HUBSPOT_ACCESS_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    hubspot.set_client_factory(None)
    yield
    hubspot.set_client_factory(None)


# ================================================================== business days

def _dt(y, m, d, h=15):
    return datetime(y, m, d, h, 0, tzinfo=timezone.utc)


def test_business_days_skip_weekends():
    fri = _dt(2026, 12, 11)
    assert review.business_days_between(fri, _dt(2026, 12, 11, 20)) == 0
    assert review.business_days_between(fri, _dt(2026, 12, 13)) == 0           # Sunday
    assert review.business_days_between(fri, _dt(2026, 12, 14)) == 1           # Monday
    assert review.business_days_between(fri, _dt(2026, 12, 15)) == 2           # Tuesday: still within two
    assert review.business_days_between(fri, _dt(2026, 12, 16)) == 3           # Wednesday: past two
    assert review.business_days_between(None, fri) == 0


# ================================================================== protection

def test_the_page_and_actions_need_an_admin(flow):
    rid = make(flow)
    assert not shows_review(flow.client.get("/admin/access-requests"))
    sign_in(flow.client, user_type="member")
    assert not shows_review(flow.client.get("/admin/access-requests"))
    assert not shows_review(flow.client.get("/admin/access-requests?view=decided"))
    assert act(flow, rid, "approve").status_code == 403
    assert doc(flow, rid)["status"] == "confirmed"
    admin(flow)
    r = flow.client.get("/admin/access-requests")
    assert shows_review(r)
    assert r.headers["Cache-Control"] == "no-store" and "noindex" in r.headers["X-Robots-Tag"]


def test_people_who_already_asked_can_be_answered_after_the_flow_is_switched_off(flow):
    rid = make(flow)
    admin(flow)
    flow.patch.setenv("ACCESS_REQUEST_ENABLED", "false")
    assert flow.client.get("/request-access").status_code != 200
    assert "pat@example.org" in flow.client.get("/admin/access-requests").get_data(as_text=True)
    assert 'href="/admin/access-requests"' in flow.client.get("/admin/users").get_data(as_text=True)
    assert act(flow, rid, "decline").status_code == 200


def test_the_page_is_404_in_an_unnamed_environment(flow):
    admin(flow)
    flow.patch.setenv("JUSTDATA_ENV", "Testing")
    flow.patch.delenv("ACCESS_REQUEST_LOCAL_DEV", raising=False)
    assert flow.client.get("/admin/access-requests").status_code == 404
    assert act(flow, "0" * 64, "approve").status_code == 404


def test_actions_refuse_cross_site_and_non_json_requests(flow):
    rid = make(flow)
    admin(flow)
    assert act(flow, rid, "approve", headers={"Origin": "https://evil.example"}).status_code == 403
    assert act(flow, rid, "approve", headers={}).status_code == 403
    r = flow.client.post(f"/admin/access-requests/{rid}/approve", data="x=1", headers=ORIGIN)
    assert r.status_code == 415
    assert flow.client.get(f"/admin/access-requests/{rid}/approve").status_code == 405
    assert act(flow, rid, "frobnicate").status_code == 404
    assert act(flow, "../x", "approve").status_code == 404
    assert doc(flow, rid)["status"] == "confirmed"


# ================================================================== the list

def test_the_list_shows_every_confirmed_request_oldest_first_even_when_slack_failed(flow):
    flow.patch.setattr(bp_mod.contact, "deliver", lambda s, b: False)
    a = make(flow, "a@one.example", "Alice First")
    b = make(flow, "b@two.example", "Bob Second")
    doc(flow, a)["confirmed_at"] = astore.utcnow() - timedelta(days=1)
    doc(flow, b)["confirmed_at"] = astore.utcnow() - timedelta(days=3)
    admin(flow)
    html = flow.client.get("/admin/access-requests").get_data(as_text=True)
    assert html.index("Bob Second") < html.index("Alice First")
    assert "Not posted (" in html
    assert "2 waiting, oldest first." in html


def test_a_request_past_two_business_days_is_marked(flow):
    rid = make(flow)
    doc(flow, rid)["confirmed_at"] = astore.utcnow() - timedelta(days=10)
    admin(flow)
    html = flow.client.get("/admin/access-requests").get_data(as_text=True)
    assert "Past the 2 business day goal." in html and "ar-overdue" in html
    assert "1 past 2 business days." in html


def test_the_page_shows_every_fact_and_the_updates_wording(flow):
    make(flow, name="Pat Doe", job_title="Policy analyst", group="regulator", purpose="Tract lending")
    admin(flow)
    html = flow.client.get("/admin/access-requests").get_data(as_text=True)
    for text in ("Pat Doe", "pat@example.org", "Regulator or government staff", "Tract lending", "Policy analyst",
                 "Example Housing Alliance (Raleigh, NC)", "matched to an existing organization",
                 "Email domain matches the organization", "lapsed", "Already in HubSpot",
                 "Wants NCRC updates", config.OPT_IN_WORDING, "Slack post", "Posted", "Reference",
                 "Waiting for review" if False else "Received today"):
        assert text in html, text
    assert " ET" in html and "UTC" not in html


def test_a_personal_address_and_a_new_organization_show_their_flags(flow):
    token = start(flow, email="pat@gmail.example")
    confirm(flow, token, organization={"kind": "new", "name": "Brand New Org"})
    admin(flow)
    html = flow.client.get("/admin/access-requests").get_data(as_text=True)
    assert "Personal email address" in html and "new organization, typed by the person" in html
    assert "Brand New Org" in html


def test_everything_a_person_typed_is_escaped(flow):
    token = start(flow, name="Pat " + INJECT)
    confirm(flow, token, name="Pat " + INJECT, job_title=INJECT, purpose=INJECT,
            organization={"kind": "new", "name": INJECT})
    admin(flow)
    for url in ("/admin/access-requests",):
        html = flow.client.get(url).get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html and "<img src=x" not in html
        assert "&lt;script&gt;" in html
    rid = astore.hash_token(token)
    assert act(flow, rid, "decline", {"note": INJECT}).status_code == 200
    html = flow.client.get("/admin/access-requests?view=decided").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_the_page_never_names_the_tester_flag_and_has_no_inline_script(flow):
    rid = make(flow)
    admin(flow)
    html = flow.client.get("/admin/access-requests").get_data(as_text=True)
    assert "justdata_tester_authorized" not in html.lower()
    main = html[html.index('id="accessReview"'):html.index("</section>", html.index('id="accessReview"'))]
    assert "<script" not in main and "onclick" not in main and "style=" not in main
    out = act(flow, rid, "approve").get_data(as_text=True)
    assert "justdata_tester_authorized" not in out.lower()


def test_the_admin_menu_and_the_outbox_page_link_to_the_review_page(flow):
    admin(flow)
    assert 'href="/admin/access-requests"' in flow.client.get("/admin/users").get_data(as_text=True)
    assert 'href="/admin/access-requests"' in flow.client.get("/admin/access-request-outbox").get_data(as_text=True)


def test_the_slack_post_links_to_the_review_page_with_no_personal_data(flow):
    make(flow, email="pat@example.org")
    body = channel_posts(flow)[-1]["body"]["content"]
    m = re.search(r'href="(https://flow\.example\.org/admin/access-requests[^"]*)"', body)
    assert m and m.group(1).startswith(BASE + "/admin/access-requests#r-")
    assert "pat" not in m.group(1).lower() and "example.org" not in m.group(1).replace("flow.example.org", "")


# ================================================================== decisions

def test_approve_records_who_when_and_the_would_be_hubspot_write_and_sends_nothing(flow):
    rid = make(flow)
    admin(flow)
    r = act(flow, rid, "approve", {**APPROVE, "note": "Checked the staff list"})
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "approved" and body["hubspot_state"] == "would_send"
    assert "pat@example.org" in body["reply"] and "create an account with pat@example.org" in body["reply"] and "Your access runs until" in body["reply"]
    d = doc(flow, rid)
    assert d["status"] == "approved" and d["decided_by"]["uid"] == ADMIN and d["decided_at"]
    assert d["decision_note"] == "Checked the staff list"
    assert d["hubspot"]["state"] == "would_send" and d["hubspot"]["would_send"]["ops"]
    assert not [s for s in flow.graph.sends if "Pat" in json.dumps(s) and "approved" in json.dumps(s).lower()]


def test_every_action_is_one_final_state_and_cannot_run_twice(flow):
    admin(flow)
    for action, status in (("approve", "approved"), ("membership", "membership"), ("decline", "declined"),
                           ("spam", "spam")):
        rid = make(flow, f"{action}@one.example", f"Name {action}")
        assert act(flow, rid, action).status_code == 200
        assert doc(flow, rid)["status"] == status
        again = act(flow, rid, "decline")
        assert again.status_code == 409 and again.get_json()["code"] == "already_decided"
        assert act(flow, rid, action).status_code == 409
        assert doc(flow, rid)["status"] == status


def test_spam_deletes_the_details_and_keeps_only_status_time_who_and_reference(flow):
    rid = make(flow)
    admin(flow)
    assert act(flow, rid, "spam", {"note": "bot"}).status_code == 200
    d = doc(flow, rid)
    assert set(d) <= {"status", "decided_at", "decided_by", "env", "keep_until"} and d["status"] == "spam"
    assert "pat@example.org" not in json.dumps(d, default=str) and "Pat" not in json.dumps(d, default=str)
    html = flow.client.get("/admin/access-requests?view=decided").get_data(as_text=True)
    assert "details were deleted" in html and astore.short_id(rid) in html and "pat@example.org" not in html


def test_the_staff_note_is_optional_and_capped_at_500(flow):
    rid = make(flow)
    admin(flow)
    assert act(flow, rid, "decline", {"note": "x" * 501}).status_code == 400
    assert act(flow, rid, "decline", {"note": 5}).status_code == 400
    assert doc(flow, rid)["status"] == "confirmed"
    assert act(flow, rid, "decline", {"note": "y" * 500}).status_code == 200
    assert doc(flow, rid)["decision_note"] == "y" * 500


def test_decided_requests_show_in_the_second_view_not_the_first(flow):
    a, b = make(flow, "a@x.example", "Alice A"), make(flow, "b@x.example", "Bob B")
    admin(flow)
    act(flow, a, "decline", {"note": "Not eligible"})
    first = flow.client.get("/admin/access-requests").get_data(as_text=True)
    second = flow.client.get("/admin/access-requests?view=decided").get_data(as_text=True)
    assert "Alice A" not in first and "Bob B" in first
    assert "Alice A" in second and "Bob B" not in second and "Not eligible" in second 


def test_nothing_reaches_hubspot_for_membership_decline_or_spam(flow):
    admin(flow)
    calls = []
    hubspot.set_client_factory(lambda hint: calls.append(hint) or hubspot.DryRunClient(hint))
    for action in ("membership", "decline", "spam"):
        assert act(flow, make(flow, f"{action}@y.example"), action).status_code == 200
    assert calls == []


# ================================================================== concurrency

def test_two_admins_deciding_at_once_make_exactly_one_decision(optimistic):
    flow = optimistic
    rid = make(flow)
    actions = ["approve", "decline", "spam", "membership", "approve", "spam"]

    def go(i):
        c = flow.client.application.test_client()
        sign_in(c, uid=f"admin{i}", user_type="admin")
        return act(flow, rid, actions[i], client=c).status_code

    codes = race(6, go)
    assert sorted(codes).count(200) == 1 and sorted(codes).count(409) == 5
    assert doc(flow, rid)["status"] in ("approved", "declined", "spam", "membership")
    if doc(flow, rid)["status"] == "spam":
        assert "email" not in doc(flow, rid)


def test_two_windows_retrying_one_failed_write_make_one_attempt(optimistic):
    flow = optimistic
    rid = make(flow)
    attempts = []

    class Fails(hubspot.DryRunClient):
        def execute(self, plan):
            attempts.append(1)
            raise RuntimeError("HubSpot answered 500")

    hubspot.set_client_factory(lambda hint: Fails(hint))
    admin(flow)
    assert act(flow, rid, "approve").get_json()["hubspot_state"] == "failed"
    assert len(attempts) == 1
    hubspot.set_client_factory(lambda hint: hubspot.DryRunClient(hint))

    def go(i):
        c = flow.client.application.test_client()
        sign_in(c, uid=f"admin{i}", user_type="admin")
        return act(flow, rid, "retry", client=c).status_code

    codes = race(4, go)
    assert sorted(codes).count(409) >= 1
    assert doc(flow, rid)["hubspot"]["state"] in ("would_send", "writing")


# ================================================================== retries and next steps

def test_a_failed_hubspot_write_shows_approved_not_in_hubspot_yet_with_try_again(flow):
    rid = make(flow)
    state = {"fail": True}

    class Flaky(hubspot.DryRunClient):
        def execute(self, plan):
            if state["fail"]:
                raise RuntimeError("HubSpot answered 500")
            return super().execute(plan)

    hubspot.set_client_factory(lambda hint: Flaky(hint))
    admin(flow)
    r = act(flow, rid, "approve")
    assert r.status_code == 200 and r.get_json()["hubspot_state"] == "failed"
    assert doc(flow, rid)["hubspot"]["error"] == "RuntimeError"
    html = flow.client.get("/admin/access-requests?view=decided").get_data(as_text=True)
    assert "Approved, not in HubSpot yet" in html and "Try again" in html
    state["fail"] = False
    r = act(flow, rid, "retry")
    assert r.status_code == 200 and r.get_json()["hubspot_state"] == "would_send"
    assert act(flow, rid, "retry").status_code == 409     # nothing left to retry while the write is not live
    assert "Try again" not in flow.client.get("/admin/access-requests?view=decided").get_data(as_text=True)


def test_approved_requests_show_the_next_steps_and_a_copyable_reply(flow):
    rid = make(flow, "pat@example.org", "Pat Doe")
    admin(flow)
    act(flow, rid, "approve")
    html = flow.client.get("/admin/access-requests?view=decided").get_data(as_text=True)
    assert "Access is already on" in html and "Nothing is sent automatically" in html and "tick JustData" not in html
    assert 'data-copy="reply-' in html and "Hello Pat," in html and "create an account with pat@example.org" in html
    assert "justdata_tester_authorized" not in html.lower()


def test_nothing_is_emailed_by_a_decision(flow):
    rid = make(flow)
    before = len(flow.graph.sends)
    admin(flow)
    act(flow, rid, "approve")
    assert len(flow.graph.sends) == before


# ================================================================== account deletion

def test_account_deletion_removes_decided_requests_too_and_spam_holds_no_address(flow):
    admin(flow)
    ids = {a: make(flow, f"{a}@del.example", f"Name {a}") for a in ("approve", "membership", "decline", "spam")}
    keep = make(flow, "keep@del.example", "Keep Me")
    for a, rid in ids.items():
        act(flow, rid, a)
    counts = astore.delete_requests_by_email(flow.db, "Approve@del.example")
    assert counts["access_requests_dev"] == 1
    assert ("access_requests_dev", ids["approve"]) not in flow.db.docs
    for a in ("membership", "decline"):
        assert astore.delete_requests_by_email(flow.db, f"{a}@del.example")["access_requests_dev"] == 1
        assert ("access_requests_dev", ids[a]) not in flow.db.docs
    assert astore.delete_requests_by_email(flow.db, "spam@del.example")["access_requests_dev"] == 0
    assert "spam@del.example" not in json.dumps(doc(flow, ids["spam"]), default=str)
    assert ("access_requests_dev", keep) in flow.db.docs


def test_purge_removes_decided_records_past_keep_until(flow):
    admin(flow)
    rid = make(flow)
    act(flow, rid, "decline")
    doc(flow, rid)["keep_until"] = astore.utcnow() - timedelta(days=1)
    astore.AccessStore(flow.db).purge_expired()
    assert ("access_requests_dev", rid) not in flow.db.docs


# ================================================================== the HubSpot payloads

RECORD = {"name": "Pat Doe", "email": "Pat@Example.org", "job_title": "Policy analyst", "group": "regulator",
          "purpose": "Tract <b>lending</b>",
          "organization": {"kind": "matched", "company_id": "c1", "name": "Example Housing Alliance",
                           "city": "Raleigh", "state": "NC"},
          "opt_in": {"value": True, "wording": config.OPT_IN_WORDING,
                     "at": datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)}}
WHEN = datetime(2026, 12, 17, 15, 0, tzinfo=timezone.utc)


def _settings(monkeypatch):
    monkeypatch.setenv("ACCESS_HUBSPOT_LEGAL_BASIS", "LEGAL_BASIS_VALUE")
    monkeypatch.setenv("ACCESS_HUBSPOT_UPDATES_PROPERTY", "updates_property_name")


def test_new_person_payload(monkeypatch):
    _settings(monkeypatch)
    plan = hubspot.build_plan(RECORD, "abcd1234", hubspot.DryRunClient(False), WHEN)
    assert plan["person"] == "new"
    contact, note = plan["ops"]
    assert contact["properties"] == {"email": "pat@example.org", "firstname": "Pat", "lastname": "Doe",
                                     "jobtitle": "Policy analyst", "hs_legal_basis": "LEGAL_BASIS_VALUE",
                                     "updates_property_name": "true"}
    assert contact["company"] == "c1" and note["contact"] == "$contact"
    assert "JustData access request" in note["body"] and "Tract &lt;b&gt;lending&lt;/b&gt;" in note["body"]
    assert "tester" not in json.dumps(plan).lower()


def test_existing_person_gets_a_note_and_nothing_else(monkeypatch):
    _settings(monkeypatch)
    plan = hubspot.build_plan(RECORD, "abcd1234", hubspot.DryRunClient(True), WHEN)
    assert plan["person"] == "existing" and [o["op"] for o in plan["ops"]] == ["create_note"]
    assert "properties" not in plan["ops"][0] and "unsubscribe" not in json.dumps(plan).lower()


def test_new_organization_is_created_only_when_no_match_exists(monkeypatch):
    _settings(monkeypatch)
    rec = {**RECORD, "organization": {"kind": "new", "company_id": "", "name": "Brand New Org"}}
    plan = hubspot.build_plan(rec, "abcd1234", hubspot.DryRunClient(False), WHEN)
    assert [o["op"] for o in plan["ops"]] == ["create_company", "create_contact", "create_note"]
    assert plan["ops"][0]["properties"] == {"name": "Brand New Org"} and plan["ops"][1]["company"] == "$company"

    class Found(hubspot.DryRunClient):
        def find_company(self, name):
            return "777"

    plan = hubspot.build_plan(rec, "abcd1234", Found(False), WHEN)
    assert [o["op"] for o in plan["ops"]] == ["create_contact", "create_note"] and plan["ops"][0]["company"] == "777"


def test_the_updates_choice_follows_the_box(monkeypatch):
    _settings(monkeypatch)
    rec = {**RECORD, "opt_in": {**RECORD["opt_in"], "value": False}}
    plan = hubspot.build_plan(rec, "abcd1234", hubspot.DryRunClient(False), WHEN)
    assert plan["ops"][0]["properties"]["updates_property_name"] == "false" and plan["updates_choice"]["value"] is False


# ================================================================== the live gate

ENVS = [None, "", "dev", "local", "testing", "staging", "Production", "production "]
WRITES = [None, "", "dry", "LIVE", "true", "1"]


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("token", [False, True])
@pytest.mark.parametrize("basis", [False, True])
@pytest.mark.parametrize("prop", [False, True])
def test_the_live_client_cannot_run_in_any_environment_but_production_set_to_live(
        monkeypatch, env, write, token, basis, prop):
    monkeypatch.delenv("JUSTDATA_ENV", raising=False)
    if env is not None:
        monkeypatch.setenv("JUSTDATA_ENV", env)
    if write is not None:
        monkeypatch.setenv("ACCESS_HUBSPOT_WRITE", write)
    if token:
        monkeypatch.setenv("ACCESS_HUBSPOT_WRITE_TOKEN", "t")
    monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", "the-sync-token")      # never a substitute
    if basis:
        monkeypatch.setenv("ACCESS_HUBSPOT_LEGAL_BASIS", "x")
    if prop:
        monkeypatch.setenv("ACCESS_HUBSPOT_UPDATES_PROPERTY", "p")
    with pytest.raises(hubspot.WriteRefused):
        hubspot.LiveClient()
    assert isinstance(hubspot.get_client(), hubspot.DryRunClient) and not hubspot.live_ready()
    out = hubspot.write_request(RECORD, "abcd1234", False, WHEN)    # _http would raise if it were reached
    assert out["state"] == "would_send"


def test_the_gate_opens_only_with_everything_and_only_then_calls_hubspot(monkeypatch):
    calls = []

    def fake_http(method, path, token, body=None):
        calls.append((method, path, token, body))

        class R:
            status_code = 200
            content = b"{}"

            def json(self_inner):
                if path.endswith("/search"):
                    return {"results": []}
                return {"id": "900"}
        return R()

    monkeypatch.setattr(hubspot, "_http", fake_http)
    monkeypatch.setenv("JUSTDATA_ENV", "production")
    monkeypatch.setenv("ACCESS_HUBSPOT_WRITE", "live")
    monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", "the-sync-token")
    for missing in ("ACCESS_HUBSPOT_WRITE_TOKEN", "ACCESS_HUBSPOT_LEGAL_BASIS", "ACCESS_HUBSPOT_UPDATES_PROPERTY"):
        with pytest.raises(hubspot.WriteRefused):
            hubspot.LiveClient()
    assert not calls
    monkeypatch.setenv("ACCESS_HUBSPOT_WRITE_TOKEN", "write-token")
    monkeypatch.setenv("ACCESS_HUBSPOT_LEGAL_BASIS", "basis")
    monkeypatch.setenv("ACCESS_HUBSPOT_UPDATES_PROPERTY", "prop")
    out = hubspot.write_request(RECORD, "abcd1234", None, WHEN)
    assert out["state"] == "written" and calls
    assert {c[2] for c in calls} == {"write-token"}                      # never the sync token
    assert [c[1] for c in calls][-2:] == ["/crm/v3/objects/contacts", "/crm/v3/objects/notes"]
    assert any("hs_additional_emails" in json.dumps(c[3]) for c in calls)  # found by second address too


def test_the_live_client_rechecks_the_gate_before_every_call(monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "production")
    for k, v in (("ACCESS_HUBSPOT_WRITE", "live"), ("ACCESS_HUBSPOT_WRITE_TOKEN", "t"),
                 ("ACCESS_HUBSPOT_LEGAL_BASIS", "b"), ("ACCESS_HUBSPOT_UPDATES_PROPERTY", "p")):
        monkeypatch.setenv(k, v)
    client = hubspot.LiveClient()
    monkeypatch.setenv("JUSTDATA_ENV", "staging")
    with pytest.raises(hubspot.WriteRefused):
        client.find_contact("a@b.example")
    with pytest.raises(hubspot.WriteRefused):
        client.execute({"ops": [{"op": "create_note", "body": "x", "contact": "1"}]})


def test_the_dry_run_client_sends_nothing_and_records_what_would_be_sent(monkeypatch):
    _settings(monkeypatch)
    client = hubspot.DryRunClient(False)
    result = client.execute(hubspot.build_plan(RECORD, "abcd1234", client, WHEN))
    assert result["state"] == "would_send" and client.sent == []
    assert "Not looked up in HubSpot" in result["would_send"]["lookup"]
