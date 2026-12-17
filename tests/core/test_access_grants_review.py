"""Approving a request grants access in one step; renewals; staff changes to a grant. Fakes only: Firestore,
matching, mail, HubSpot and BigQuery. Every address ends in .example or example.org."""
import time
import re
from datetime import timedelta

import pytest

from justdata.main.access_grants import hubspot_box, rules, store as gs, usage
from justdata.main.access_request import mailer, store as astore
from tests.core.grant_helpers import put_grant, read_grant
from tests.core.test_access_request import (  # noqa: F401  (fixtures and helpers)
    FINISH_RE, ORIGIN, channel_posts, client, confirm, doors, flow, optimistic, race, start)
from tests.core.test_access_review import (  # noqa: F401
    APPROVE, act, admin, doc, make, no_real_hubspot, shows_review)
from tests.core.test_support_chat import sign_in

PAT = "pat@example.org"


@pytest.fixture(autouse=True)
def no_bigquery(monkeypatch):
    monkeypatch.setattr(usage, "_count", lambda email: 7)


def own_admin(env, i):
    """A test client of its own for one racing admin (a Flask test client is not shared between threads)."""
    c = env.client.application.test_client()
    sign_in(c, uid=f"admin{i}", user_type="admin")
    return c


def grant_of(env, email=PAT):
    return read_grant(env.db, email, env="dev")


def today():
    return rules.eastern_date(rules.now_utc())


# ================================================================== approving grants access

def test_approving_writes_the_decision_and_the_grant_together(flow):
    rid = make(flow)
    admin(flow)
    r = act(flow, rid, "approve", {"level": "member", "days": 180, "reason": "Staff list confirmed by phone"})
    assert r.status_code == 200
    g = grant_of(flow)
    assert (g["level"], g["status"], g["reason"]) == ("member", "active", "Staff list confirmed by phone")
    assert rules.eastern_date(g["ends_at"]) == today() + timedelta(days=180)
    assert g["granted_by"]["uid"] == "admin1" and g["request_ref"] == rid[:8]
    assert [h["action"] for h in g["history"]] == ["granted"] and g["reminders"] == {}
    d = doc(flow, rid)
    assert d["status"] == "approved" and d["grant"]["level"] == "member" and d["grant"]["days"] == 180
    assert "Your access runs until" in r.get_json()["reply"] and r.get_json()["grant"]["level"] == "NCRC member"


def test_the_grant_is_keyed_by_the_lowercase_address(flow):
    rid = make(flow, email="Pat.Doe@Example.Org")
    admin(flow)
    act(flow, rid, "approve")
    assert flow.db.docs[("access_grants_dev", gs.grant_key("pat.doe@example.org"))]["email"] == "pat.doe@example.org"
    assert gs.grant_key("Pat.Doe@Example.Org") == gs.grant_key("pat.doe@example.org")
    assert gs.grant_key("pat.doe+x@example.org") != gs.grant_key("pat.doe@example.org")


@pytest.mark.parametrize("body,field", [
    ({"level": "staff", "days": 90, "reason": "x"}, "level"), ({"level": "admin", "days": 90, "reason": "x"}, "level"),
    ({"level": "senior_executive", "days": 90, "reason": "x"}, "level"),
    ({"level": "public_registered", "days": 90, "reason": "x"}, "level"),
    ({"level": "bogus", "days": 90, "reason": "x"}, "level"), ({"days": 90, "reason": "x"}, "level"),
    ({"level": "tester", "days": 45, "reason": "x"}, "days"), ({"level": "tester", "days": "90", "reason": "x"}, "days"),
    ({"level": "tester", "days": True, "reason": "x"}, "days"),
    ({"level": "tester", "days": 90, "reason": "   "}, "reason"), ({"level": "tester", "days": 90}, "reason"),
    ({"level": "tester", "days": 90, "reason": "x" * 301}, "reason")])
def test_the_approve_form_is_checked_and_a_refused_form_changes_nothing(flow, body, field):
    rid = make(flow)
    admin(flow)
    r = act(flow, rid, "approve", body)
    assert r.status_code == 400 and r.get_json()["field"] == field
    assert doc(flow, rid)["status"] == "confirmed" and grant_of(flow) is None


def test_a_reason_of_exactly_300_characters_is_accepted(flow):
    rid = make(flow)
    admin(flow)
    assert act(flow, rid, "approve", {**APPROVE, "reason": "r" * 300}).status_code == 200
    assert len(grant_of(flow)["reason"]) == 300


@pytest.mark.parametrize("action", ["membership", "decline", "spam"])
def test_the_other_decisions_grant_nothing(flow, action):
    rid = make(flow)
    admin(flow)
    assert act(flow, rid, action).status_code == 200
    assert flow.db.count("access_grants") == 0


def test_if_the_grant_cannot_be_written_the_request_stays_undecided(flow, monkeypatch):
    rid = make(flow)
    admin(flow)

    def broken(self, **kw):
        def apply(txn, rec):
            raise RuntimeError("firestore down")
        return apply
    monkeypatch.setattr(gs.GrantStore, "grant_writer", broken)
    assert act(flow, rid, "approve").status_code == 503
    assert doc(flow, rid)["status"] == "confirmed" and flow.db.count("access_grants") == 0


def test_two_admins_approving_at_once_make_one_decision_and_one_grant(optimistic):
    flow = optimistic
    rid = make(flow)
    admin(flow)
    codes = race(4, lambda i: act(flow, rid, "approve", {**APPROVE, "reason": f"admin {i}"}, client=own_admin(flow, i)).status_code)
    assert sorted(codes) == [200, 409, 409, 409]
    assert len(grant_of(flow)["history"]) == 1 and flow.db.count("access_grants") == 1


def test_the_page_offers_levels_lengths_and_a_required_reason(flow):
    make(flow, group="member_staff")
    admin(flow)
    html = flow.client.get("/admin/access-requests").get_data(as_text=True)
    for text in ("NCRC member", "Partner organization", "Early access user", "NCRC premium member", "Opens LendSight",
                 "30 days", "90 days", "180 days", "365 days", "Why this person gets access", "up to 300 characters"):
        assert text in html, text
    assert re.search(r'<option value="member" [^>]*selected', html)
    assert not re.search(r'<option value="(staff|admin|senior_executive|public_registered)"', html)
    assert re.search(r'<option value="90" selected', html)


def test_the_approved_card_has_no_hubspot_step_and_gives_the_date(flow):
    rid = make(flow)
    admin(flow)
    act(flow, rid, "approve")
    html = flow.client.get("/admin/access-requests?view=decided").get_data(as_text=True)
    assert "tick JustData" not in html and "Access is already on" in html and "Early access user, until " in html
    assert "Your access runs until" in html and "create an account with pat@example.org" in html


def test_approving_never_calls_hubspot_or_names_the_tester_box(flow):
    rid = make(flow)
    admin(flow)
    out = act(flow, rid, "approve").get_data(as_text=True)      # no_real_hubspot fails the test on any HTTP call
    assert "justdata_tester_authorized" not in out.lower()
    assert "justdata_tester_authorized" not in str(grant_of(flow)).lower()


# ================================================================== renewal

def renew_start(env, email=PAT):
    return env.client.post("/request-access/renew", json={"email": email, "website": "", "turnstile": "tok"},
                           headers=ORIGIN)


def renewal_mails(env):
    return [s["message"] for s in env.graph.sends if s["message"]["subject"] == mailer.RENEWAL_SUBJECT]


def renewal_token(env):
    return FINISH_RE.search(renewal_mails(env)[-1]["body"]["content"]).group(1)


def renew_body(**over):
    body = {"still_there": True, "now_at": "", "used_for": "County lending stories", "needs_next": "Another year"}
    body.update(over)
    return body


def finish_renewal(env, token, **over):
    return env.client.post(f"/request-access/finish/{token}", json=renew_body(**over), headers=ORIGIN)


def test_the_renew_page_is_there_and_gives_the_same_answer_for_every_address(flow):
    put_grant(flow.db, PAT, env="dev")
    assert flow.client.get("/request-access/renew").status_code == 200
    known, unknown = renew_start(flow, PAT), renew_start(flow, "nobody@example.org")
    assert known.status_code == unknown.status_code == 200 and known.get_json() == unknown.get_json() == {"ok": True}
    assert len(renewal_mails(flow)) == 2
    bodies = [m["body"]["content"] for m in renewal_mails(flow)]
    assert [re.sub(r"[A-Za-z0-9_-]{30,}", "T", b) for b in bodies][0] == [re.sub(r"[A-Za-z0-9_-]{30,}", "T", b) for b in bodies][1]


def test_a_renewal_uses_the_same_limits_as_a_new_request(flow):
    assert renew_start(flow).status_code == 200 and renew_start(flow).status_code == 200
    assert len(renewal_mails(flow)) == 1                         # one link a day per address
    flow.patch.setattr(flow.ts, "ok", False)
    assert renew_start(flow, "other@example.org").status_code == 400    # the robot check applies


def test_the_questions_page_shows_what_is_on_file_to_the_person_with_the_link(flow):
    put_grant(flow.db, PAT, env="dev", organization="Example Housing Alliance", ends_in_days=-2)
    renew_start(flow)
    html = flow.client.get(f"/request-access/finish/{renewal_token(flow)}").get_data(as_text=True)
    assert "Are you still at Example Housing Alliance?" in html and "Your access ended" in html
    assert "What have you used JustData for?" in html and "What do you need next?" in html


def test_an_address_with_no_grant_is_told_only_on_the_private_page(flow):
    renew_start(flow, "nobody@example.org")
    html = flow.client.get(f"/request-access/finish/{renewal_token(flow)}").get_data(as_text=True)
    assert "We found no access to renew for this address" in html
    assert finish_renewal(flow, renewal_token(flow)).status_code == 400


def test_confirming_a_renewal_records_the_answers_and_posts_it(flow):
    put_grant(flow.db, PAT, env="dev", history=[{"action": "granted"}, {"action": "renewed"}])
    renew_start(flow)
    token = renewal_token(flow)
    assert finish_renewal(flow, token, still_there=False, now_at="Other Org").status_code == 200
    rec = doc(flow, astore.hash_token(token))
    assert rec["status"] == "confirmed" and rec["kind"] == "renewal" and rec["name"] == "Pat Doe"
    assert rec["renewal"]["reports_run"] == 7 and rec["renewal"]["renewals"] == 1
    assert rec["renewal"]["still_there"] is False and rec["renewal"]["now_at"] == "Other Org"
    post = channel_posts(flow)[-1]
    assert "renewal request" in post["subject"] and "Reports run: 7" in post["body"]["content"]
    assert finish_renewal(flow, token).status_code == 410           # a link works once


@pytest.mark.parametrize("over,field", [({"still_there": None}, "still_there"), ({"still_there": "yes"}, "still_there"),
                                        ({"used_for": " "}, "used_for"), ({"needs_next": ""}, "needs_next")])
def test_the_three_answers_are_required(flow, over, field):
    put_grant(flow.db, PAT, env="dev")
    renew_start(flow)
    r = finish_renewal(flow, renewal_token(flow), **over)
    assert r.status_code == 400 and r.get_json()["field"] == field


def test_the_review_page_marks_a_renewal_and_shows_the_history(flow):
    put_grant(flow.db, PAT, env="dev", level="member")
    renew_start(flow)
    finish_renewal(flow, renewal_token(flow), used_for="Mortgage reports <b>x</b>")
    admin(flow)
    html = flow.client.get("/admin/access-requests").get_data(as_text=True)
    for text in ("Renewal", "Organization on file", "Still at that organization", "Reports run", "7",
                 "Times renewed before", "Current level", "NCRC member", "Current access ends"):
        assert text in html, text
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html
    assert re.search(r'<option value="member" [^>]*selected', html)       # the suggested level is the current one
    assert "Opt" not in html.split("Renewal")[1].split("</dl>")[0]


def test_a_renewal_after_staff_ended_access_early_says_so(flow):
    put_grant(flow.db, PAT, env="dev", status="revoked", ends_in_days=0)
    renew_start(flow)
    finish_renewal(flow, renewal_token(flow))
    admin(flow)
    html = flow.client.get("/admin/access-requests").get_data(as_text=True)
    assert "Staff ended this access early, on " in html and "Current access ends" not in html


def renew_and_approve(flow, body=None):
    renew_start(flow)
    token = renewal_token(flow)
    finish_renewal(flow, token)
    admin(flow)
    return act(flow, astore.hash_token(token), "approve", body or {**APPROVE, "reason": "Renewal reviewed"})


def test_a_renewal_before_expiry_extends_from_the_current_end_date(flow):
    old = put_grant(flow.db, PAT, env="dev", ends_in_days=10, reminders={"14": 1})
    assert renew_and_approve(flow).status_code == 200
    g = grant_of(flow)
    assert rules.eastern_date(g["ends_at"]) == rules.eastern_date(old["ends_at"]) + timedelta(days=90)
    assert g["status"] == "active" and g["reminders"] == {} and g["starts_at"] == old["starts_at"]
    assert [h["action"] for h in g["history"]] == ["renewed"] and flow.db.count("access_grants") == 1


def test_a_renewal_after_expiry_extends_from_today(flow):
    put_grant(flow.db, PAT, env="dev", ends_in_days=-30, status="ended")
    assert renew_and_approve(flow).status_code == 200
    g = grant_of(flow)
    assert rules.eastern_date(g["ends_at"]) == today() + timedelta(days=90) and g["status"] == "active"


def test_approving_a_renewal_leaves_hubspot_alone_and_says_so_in_the_reply(flow):
    put_grant(flow.db, PAT, env="dev")
    out = renew_and_approve(flow).get_json()
    assert "hubspot_state" not in out and "renew access to JustData is approved" in out["reply"]
    assert "hubspot" not in doc(flow, [k for k in flow.db.docs if k[0] == "access_requests_dev"][-1][1])


def test_two_admins_renewing_at_once_extend_once(optimistic):
    flow = optimistic
    put_grant(flow.db, PAT, env="dev", ends_in_days=10)
    renew_start(flow)
    token = renewal_token(flow)
    finish_renewal(flow, token)
    admin(flow)
    rid = astore.hash_token(token)
    codes = race(4, lambda i: act(flow, rid, "approve", client=own_admin(flow, i)).status_code)
    assert sorted(codes) == [200, 409, 409, 409] and len(grant_of(flow)["history"]) == 1


# ================================================================== staff changes to a grant

def change(env, action, body, headers=ORIGIN, client=None):
    return (client or env.client).post(f"/admin/access-grants/{action}", json=body, headers=headers)


def ends_of(env):
    return int(grant_of(env)["ends_at"].timestamp())


def test_extend_end_now_and_change_level_are_each_recorded_with_who_and_when(flow):
    put_grant(flow.db, PAT, env="dev", level="tester", ends_in_days=10)
    admin(flow)
    r = change(flow, "extend", {"email": PAT, "days": 30, "expect_ends_at": ends_of(flow)})
    assert r.status_code == 200 and r.get_json()["grant"]["active"] is True
    assert change(flow, "level", {"email": PAT, "level": "member", "expect_level": "tester"}).status_code == 200
    assert change(flow, "end", {"email": PAT, "expect_ends_at": ends_of(flow)}).status_code == 200
    g = grant_of(flow)
    assert [h["action"] for h in g["history"]] == ["extended", "level_changed", "ended_early"]
    assert all(h["by"]["uid"] == "admin1" and h["at"] for h in g["history"])
    assert g["status"] == "revoked" and g["level"] == "member" and rules.view(g, rules.now_utc()).state == rules.REVOKED


@pytest.mark.parametrize("result", [hubspot_box.UNTICKED, hubspot_box.FAILED])
def test_end_now_unticks_hubspot_and_says_what_happened(flow, monkeypatch, result):
    asked = []
    monkeypatch.setattr(hubspot_box, "untick", lambda email: asked.append(email) or result)
    put_grant(flow.db, PAT, env="dev", ends_in_days=10)
    admin(flow)
    assert "hubspot" not in change(flow, "extend", {"email": PAT, "days": 30, "expect_ends_at": ends_of(flow)}).get_json()
    assert change(flow, "end", {"email": PAT, "expect_ends_at": 1}).status_code == 409 and asked == []
    data = change(flow, "end", {"email": PAT, "expect_ends_at": ends_of(flow)}).get_json()
    assert asked == [PAT] and data["hubspot"] == hubspot_box.MESSAGES[result]
    assert data["hubspot_failed"] is (result == hubspot_box.FAILED) and grant_of(flow)["status"] == "revoked"


def test_a_change_made_from_a_stale_page_is_refused(flow):
    put_grant(flow.db, PAT, env="dev", ends_in_days=10)
    admin(flow)
    stale = ends_of(flow)
    assert change(flow, "extend", {"email": PAT, "days": 30, "expect_ends_at": stale}).status_code == 200
    r = change(flow, "extend", {"email": PAT, "days": 30, "expect_ends_at": stale})
    assert r.status_code == 409 and r.get_json()["code"] == "changed"
    assert change(flow, "level", {"email": PAT, "level": "member", "expect_level": "tester"}).status_code == 200
    assert change(flow, "level", {"email": PAT, "level": "member_premium", "expect_level": "tester"}).status_code == 409


def test_two_admins_extending_at_once_extend_once(optimistic):
    flow = optimistic
    put_grant(flow.db, PAT, env="dev", ends_in_days=10)
    admin(flow)
    expect = ends_of(flow)
    codes = race(4, lambda i: change(flow, "extend", {"email": PAT, "days": 30, "expect_ends_at": expect}, client=own_admin(flow, i)).status_code)
    assert sorted(codes) == [200, 409, 409, 409] and len(grant_of(flow)["history"]) == 1


@pytest.mark.parametrize("body", [{"email": PAT, "days": 45}, {"email": PAT, "days": True}, {"email": "not an email", "days": 30}])
def test_extend_checks_its_input(flow, body):
    put_grant(flow.db, PAT, env="dev")
    admin(flow)
    assert change(flow, "extend", body).status_code == 400


def test_change_level_offers_only_grantable_levels(flow):
    put_grant(flow.db, PAT, env="dev")
    admin(flow)
    for level in ("admin", "staff", "public_registered", "nope"):
        assert change(flow, "level", {"email": PAT, "level": level, "expect_level": "tester"}).status_code == 400
    assert grant_of(flow)["level"] == "tester"


def test_extending_an_ended_grant_starts_from_today_and_reopens_it(flow):
    put_grant(flow.db, PAT, env="dev", ends_in_days=-20, status="ended")
    admin(flow)
    assert change(flow, "extend", {"email": PAT, "days": 30, "expect_ends_at": ends_of(flow)}).status_code == 200
    g = grant_of(flow)
    assert g["status"] == "active" and rules.eastern_date(g["ends_at"]) == today() + timedelta(days=30)


def test_the_changes_need_an_admin_from_this_site_and_a_real_grant(flow):
    put_grant(flow.db, PAT, env="dev")
    body = {"email": PAT, "days": 30}
    assert change(flow, "extend", body).status_code in (302, 401, 403)        # signed out
    sign_in(flow.client, user_type="member")
    assert change(flow, "extend", body).status_code == 403
    admin(flow)
    assert change(flow, "extend", body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert change(flow, "frobnicate", body).status_code == 404
    assert change(flow, "extend", {**body, "email": "nobody@example.org"}).status_code == 404
    assert flow.client.get("/admin/access-grants/extend").status_code == 405


def test_the_address_is_in_the_body_never_in_the_path_or_the_logs(flow, caplog):
    put_grant(flow.db, PAT, env="dev")
    admin(flow)
    with caplog.at_level("DEBUG"):
        change(flow, "extend", {"email": PAT, "days": 30})
    assert "pat@example.org" not in caplog.text and "Pat Doe" not in caplog.text


def test_the_user_list_shows_the_end_date_level_source_and_reason(admin_client_with_grants):
    body = admin_client_with_grants.get("/api/auth/users").get_json()
    by_uid = {u["uid"]: u for u in body["users"]}
    g = by_uid["u-grant"]["grant"]
    assert g["active"] and g["level_label"] == "NCRC member" and g["reason"] == "Reporter covering lending"
    assert g["ends"] and by_uid["u-grant"]["accessSource"] == "Access grant"
    assert by_uid["u-both"]["accessSource"] == "Access grant and HubSpot"
    assert by_uid["u-hub"]["accessSource"] == "HubSpot" and by_uid["u-hub"]["grant"] is None
    assert by_uid["u-none"]["accessSource"] == "" and body["grantsReadable"] is True


@pytest.fixture
def admin_client_with_grants(unified_client, monkeypatch):
    from types import SimpleNamespace
    from justdata.main.auth.routes import users
    from tests.core.firestore_fakes import Db
    from tests.core.test_admin_users_step4 import FakeDb as UsersDb, _auth_user

    docs = {"u-grant": {"email": "g@example.org", "userType": "public_registered"},
            "u-both": {"email": "b@example.org", "userType": "tester", "testerAccess": {"authorized": True, "reason": "authorized"}},
            "u-hub": {"email": "h@example.org", "userType": "tester", "testerAccess": {"authorized": True, "reason": "authorized"}},
            "u-none": {"email": "n@example.org", "userType": "public_registered"}}
    page = SimpleNamespace(users=[_auth_user(uid, ["google.com"], True) for uid in docs], get_next_page=lambda: None)
    monkeypatch.setattr(users, "get_firestore_client", lambda: UsersDb(docs))
    monkeypatch.setattr(users, "get_firebase_app", lambda: object())
    monkeypatch.setattr(users.firebase_auth, "list_users", lambda: page)
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    grants = Db()
    put_grant(grants, "g@example.org", level="member")
    put_grant(grants, "b@example.org")
    monkeypatch.setattr(gs, "_store_factory", lambda: gs.GrantStore(grants))
    with unified_client.session_transaction() as sess:
        sess["user_type"] = "admin"
        sess["firebase_user"] = {"uid": "admin-uid", "email": "admin@example.org", "email_verified": True,
                                 "tester_checked_at": int(time.time())}
    return unified_client
