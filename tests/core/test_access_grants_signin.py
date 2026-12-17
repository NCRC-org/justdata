"""Sign-in on the testing site with access grants: admission by grant and by HubSpot, the role a grant gives,
sessions that stop when a grant ends, and nothing changing outside the testing site. Firebase, Firestore and
HubSpot are faked."""
import time

import httpx
import pytest

from justdata.main.access_grants import admission, hubspot_box, rules, session_check, session_keys, store as grant_store
from justdata.main.auth import session_revocation
from justdata.main.auth.access_overlay import TESTER_STAMP
from justdata.main.auth.routes import login
from justdata.main.auth.services import tester_access as ta
from tests.core.grant_helpers import put_grant, read_grant
from tests.core.test_tester_access import (  # noqa: F401  (fixtures and helpers)
    EMAIL, UID, _post_login, _response, hubspot, mirror, signin)

PAT = "fake.tester@example.org"      # the address the sign-in fixture uses


def sign_in(client, **kw):
    return _post_login(client)


def session_of(client):
    with client.session_transaction() as sess:
        return dict(sess)


@pytest.fixture
def grants(signin):
    return signin.grants_db


# ------------------------------------------------------------------ who is admitted

def test_a_grant_admits_without_calling_hubspot_and_sets_the_level(unified_client, signin, grants, hubspot, mirror):
    put_grant(grants, PAT, level="non_member_org")
    resp = sign_in(unified_client)
    assert resp.status_code == 200 and resp.get_json()["user_type"] == "non_member_org"
    assert hubspot.calls == [] and mirror.calls == 0
    sess = session_of(unified_client)
    assert sess["user_type"] == "non_member_org"
    assert sess["firebase_user"][session_keys.STAMP_ENDS] > time.time()


def test_the_level_is_never_written_to_the_shared_user_record(unified_client, signin, grants, hubspot, mirror):
    """The users collection is read by production too: a level set on testing must not reach it."""
    put_grant(grants, PAT, level="member_premium")
    sign_in(unified_client)
    assert signin.db.updates == []


def test_hubspot_alone_still_admits_as_before(unified_client, signin, grants, hubspot, mirror):
    hubspot.reply = _response(200, {ta.TESTER_PROPERTY: "true"})
    resp = sign_in(unified_client)
    assert resp.status_code == 200 and resp.get_json()["user_type"] == "tester"
    assert session_keys.STAMP_ENDS not in session_of(unified_client)["firebase_user"]


def test_neither_a_grant_nor_hubspot_is_refused(unified_client, signin, grants, hubspot, mirror):
    hubspot.reply = _response(404)
    resp = sign_in(unified_client)
    assert resp.status_code == 403 and resp.get_json()["redirect"] == "/access-refused?reason=not_listed"
    assert "firebase_user" not in session_of(unified_client)


@pytest.fixture
def box(hubspot, monkeypatch):
    """HubSpot with the box ticked; unticking it changes what the next lookup answers."""
    hubspot.reply = _response(200, {ta.TESTER_PROPERTY: "true"})
    state = {"patches": [], "fail": False}

    def fake_patch(url, params, headers, body):
        if state["fail"]:
            raise httpx.ConnectError("down")
        state["patches"].append((url, params, body))
        hubspot.reply = _response(200, {ta.TESTER_PROPERTY: body["properties"][ta.TESTER_PROPERTY]})
        return _response(200)

    monkeypatch.setattr(hubspot_box, "_patch", fake_patch)
    return state


def test_unticking_only_ever_sets_the_box_to_false(signin, hubspot, box):
    assert hubspot_box.untick(PAT) == hubspot_box.UNTICKED
    url, params, body = box["patches"][0]
    assert body == {"properties": {ta.TESTER_PROPERTY: "false"}} and params == {"idProperty": "email"}
    assert hubspot_box.untick(PAT) == hubspot_box.NOT_TICKED and len(box["patches"]) == 1
    hubspot.reply = _response(404)
    assert hubspot_box.untick("nobody@example.org") == hubspot_box.NOT_TICKED


def test_the_named_admins_and_production_are_never_unticked(signin, hubspot, box, monkeypatch):
    from justdata.main.auth import ADMIN_EMAILS
    assert hubspot_box.untick(ADMIN_EMAILS[0].upper()) == hubspot_box.KEPT
    monkeypatch.setenv("JUSTDATA_ENV", "production")
    assert hubspot_box.untick(PAT) == hubspot_box.KEPT
    assert box["patches"] == [] and hubspot.calls == []


def test_a_grant_that_runs_out_closes_the_box_too_and_only_once(unified_client, signin, grants, hubspot, mirror, box):
    put_grant(grants, PAT, ends_in_days=-1)
    assert sign_in(unified_client).status_code == 403
    assert len(box["patches"]) == 1 and read_grant(grants, PAT)["status"] == "ended"
    hubspot.reply = _response(200, {ta.TESTER_PROPERTY: "true"})     # staff tick it again by hand
    assert sign_in(unified_client).status_code == 200 and len(box["patches"]) == 1


def test_if_hubspot_cannot_be_updated_the_next_check_tries_again(unified_client, signin, grants, hubspot, mirror, box):
    put_grant(grants, PAT, ends_in_days=-1)
    box["fail"] = True
    assert sign_in(unified_client).status_code == 403                 # the box is still ticked, and admits nobody
    assert read_grant(grants, PAT)["box_pending"] is True
    box["fail"] = False
    assert sign_in(unified_client).status_code == 403
    assert read_grant(grants, PAT)["box_pending"] is False and len(box["patches"]) == 1


@pytest.mark.parametrize("status", ["revoked", "ended"])
def test_the_nightly_copy_never_readmits_someone_whose_access_ended(unified_client, signin, grants, hubspot, mirror,
                                                                    box, status):
    hubspot.reply, mirror.rows = httpx.ConnectError("down"), ["true"]
    assert sign_in(unified_client).status_code == 200                 # the copy still helps everyone else
    put_grant(grants, PAT, status=status, ends_in_days=-1)
    assert sign_in(unified_client).status_code == 403
    old = int(time.time()) - session_check.HUBSPOT_RECHECK_SECONDS - 1
    assert session_check.check({"uid": UID, "email": PAT, "email_verified": True, TESTER_STAMP: old}).ended


def test_a_stale_closer_does_not_touch_an_extended_grant(signin, grants, hubspot, box):
    stale = dict(put_grant(grants, PAT, ends_in_days=-1))
    put_grant(grants, PAT, ends_in_days=30)                           # staff extended it in the meantime
    assert admission.close_if_over(PAT, stale, rules.ENDED) is True
    assert box["patches"] == [] and read_grant(grants, PAT)["status"] == "active"


def test_two_checks_at_once_untick_once_and_a_later_hand_tick_stays(signin, grants, hubspot, box):
    stale = dict(put_grant(grants, PAT, ends_in_days=-1))
    admission.close_if_over(PAT, stale, rules.ENDED)
    hubspot.reply = _response(200, {ta.TESTER_PROPERTY: "true"})      # ticked again by hand
    admission.close_if_over(PAT, stale, rules.ENDED)                  # the second check, still holding the old read
    assert len(box["patches"]) == 1


def test_on_staging_only_the_box_admits_while_the_request_form_is_off(unified_client, signin, grants, hubspot,
                                                                      mirror, monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "staging")
    monkeypatch.setenv("EARLY_ACCESS_SITE", "true")
    monkeypatch.setenv("ACCESS_REQUEST_ENABLED", "false")
    put_grant(grants, PAT, level="member", env="staging")
    hubspot.reply = _response(404)
    assert sign_in(unified_client).status_code == 403
    monkeypatch.setenv("ACCESS_REQUEST_ENABLED", "true")
    assert sign_in(unified_client).status_code == 200


def test_both_a_grant_and_the_box_the_grant_is_read_first(unified_client, signin, grants, hubspot, mirror):
    put_grant(grants, PAT, level="member")
    hubspot.reply = _response(200, {ta.TESTER_PROPERTY: "true"})
    assert sign_in(unified_client).get_json()["user_type"] == "member"
    assert hubspot.calls == []


def test_an_ended_grant_already_closed_does_not_stop_a_box_ticked_since(unified_client, signin, grants, hubspot, mirror):
    put_grant(grants, PAT, ends_in_days=-3, status="ended")
    hubspot.reply = _response(200, {ta.TESTER_PROPERTY: "true"})
    resp = sign_in(unified_client)
    assert resp.status_code == 200 and resp.get_json()["user_type"] == "tester"


def test_an_ended_grant_without_the_box_shows_the_access_ended_page(unified_client, signin, grants, hubspot, mirror):
    put_grant(grants, PAT, ends_in_days=-3)
    hubspot.reply = _response(404)
    resp = sign_in(unified_client)
    assert resp.status_code == 403 and resp.get_json()["redirect"] == "/access-ended"
    page = unified_client.get("/access-ended")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "Your access ended on " in html and "Ask NCRC to renew it." in html
    assert ">Renew<" not in html or "/request-access/renew" in html


def test_a_revoked_grant_reads_the_same_as_an_ended_one(unified_client, signin, grants, hubspot, mirror):
    put_grant(grants, PAT, status="revoked", ends_in_days=0)
    hubspot.reply = _response(404)
    assert sign_in(unified_client).get_json()["redirect"] == "/access-ended"


def test_an_unverified_address_is_not_admitted_by_a_grant(unified_client, signin, grants, hubspot, mirror, monkeypatch):
    put_grant(grants, PAT)
    monkeypatch.setattr(login, "verify_firebase_token", lambda token: {
        "uid": UID, "email": PAT, "email_verified": False, "firebase": {"sign_in_provider": "google.com"}})
    hubspot.reply = _response(404)
    assert sign_in(unified_client).status_code == 403
    assert len(hubspot.calls) == 1                    # HubSpot was asked, the grant did not count


def test_the_address_is_matched_in_lowercase_and_exactly(unified_client, signin, grants, hubspot, mirror):
    put_grant(grants, PAT)
    signin.email = PAT.upper()
    assert sign_in(unified_client).status_code == 200
    unified_client.post("/api/auth/logout")
    signin.email = "fake.tester+news@example.org"      # a different address, not a variant of the granted one
    hubspot.reply = _response(404)
    assert sign_in(unified_client).status_code == 403


@pytest.mark.parametrize("role", ["staff", "senior_executive", "admin"])
def test_a_grant_never_changes_a_staff_senior_executive_or_admin_account(unified_client, signin, grants, hubspot,
                                                                        mirror, role):
    signin.user_doc = {"userType": role}
    signin.email = "someone@ncrc.org"
    put_grant(grants, "someone@ncrc.org", level="tester")
    resp = sign_in(unified_client)
    assert resp.status_code == 200 and resp.get_json()["user_type"] == role
    assert hubspot.calls == [] and signin.db.updates == []


def test_a_member_level_set_by_an_admin_is_kept(unified_client, signin, grants, hubspot, mirror):
    signin.user_doc = {"userType": "member_premium"}
    put_grant(grants, PAT, level="tester")
    assert sign_in(unified_client).get_json()["user_type"] == "member_premium"


def test_an_unreadable_grant_refuses_a_grant_only_person_and_not_one_the_box_admits(unified_client, signin, grants,
                                                                                    hubspot, mirror, monkeypatch):
    def broken():
        raise RuntimeError("firestore down")
    monkeypatch.setattr(grant_store, "_store_factory", broken)
    hubspot.reply = _response(404)
    resp = sign_in(unified_client)
    assert resp.status_code == 403 and resp.get_json()["reason"] == "unavailable"
    hubspot.reply = _response(200, {ta.TESTER_PROPERTY: "true"})
    assert sign_in(unified_client).status_code == 200


def test_a_deleted_grant_does_not_let_the_address_back_in(unified_client, signin, grants, hubspot, mirror):
    from justdata.main.access_grants.store import delete_grants_by_email
    put_grant(grants, PAT)
    put_grant(grants, PAT, env="staging")
    assert delete_grants_by_email(grants, PAT)["access_grants_testing"] == 1
    hubspot.reply = _response(404)
    assert sign_in(unified_client).status_code == 403
    assert read_grant(grants, PAT, "staging") is None            # every environment's copy is gone


# ------------------------------------------------------------------ other environments

@pytest.mark.parametrize("env", ["staging", "production"])
def test_staging_and_production_keep_todays_gate(unified_client, signin, grants, hubspot, mirror, monkeypatch, env):
    monkeypatch.setenv("JUSTDATA_ENV", env)
    put_grant(grants, PAT, env=env)
    resp = sign_in(unified_client)
    assert resp.status_code == 200 and hubspot.calls == []       # no HubSpot check, and no grant read either
    assert session_keys.STAMP_ENDS not in session_of(unified_client)["firebase_user"]


def test_a_grant_in_another_environments_collection_means_nothing_here(unified_client, signin, grants, hubspot,
                                                                      mirror):
    put_grant(grants, PAT, env="production")
    hubspot.reply = _response(404)
    assert sign_in(unified_client).status_code == 403


# ------------------------------------------------------------------ open sessions

def test_a_session_stops_when_the_grant_ends(unified_client, signin, grants, hubspot, mirror):
    put_grant(grants, PAT)
    sign_in(unified_client)
    assert unified_client.get("/api/auth/status").get_json()["authenticated"] is True
    put_grant(grants, PAT, ends_in_days=-1)                      # staff end it, or the date passes
    with unified_client.session_transaction() as sess:           # the five-minute check is due
        sess["firebase_user"][session_keys.STAMP_CHECKED] = int(time.time()) - 600
    hubspot.reply = _response(404)
    assert unified_client.get("/api/auth/status").get_json()["authenticated"] is False
    page = unified_client.get("/access-ended").get_data(as_text=True)
    assert "Your access ended on " in page


def test_a_session_whose_stamped_end_has_passed_is_checked_at_once(unified_client, signin, grants, hubspot, mirror):
    put_grant(grants, PAT)
    sign_in(unified_client)
    put_grant(grants, PAT, ends_in_days=-1)
    with unified_client.session_transaction() as sess:
        sess["firebase_user"][session_keys.STAMP_ENDS] = int(time.time()) - 5
        sess["firebase_user"][session_keys.STAMP_CHECKED] = int(time.time())
    hubspot.reply = _response(404)
    assert unified_client.get("/api/auth/status").get_json()["authenticated"] is False


def test_a_browser_is_sent_to_the_access_ended_page_when_it_happens(unified_client, signin, grants, hubspot, mirror):
    put_grant(grants, PAT)
    sign_in(unified_client)
    put_grant(grants, PAT, ends_in_days=-1)
    with unified_client.session_transaction() as sess:
        sess["firebase_user"][session_keys.STAMP_CHECKED] = 0
    hubspot.reply = _response(404)
    resp = unified_client.get("/apps")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/access-ended")


def test_an_extension_and_a_level_change_reach_an_open_session(unified_client, signin, grants, hubspot, mirror):
    put_grant(grants, PAT, level="tester", ends_in_days=2)
    sign_in(unified_client)
    before = session_of(unified_client)["firebase_user"][session_keys.STAMP_ENDS]
    put_grant(grants, PAT, level="member", ends_in_days=40)
    with unified_client.session_transaction() as sess:
        sess["firebase_user"][session_keys.STAMP_CHECKED] = 0
    assert unified_client.get("/api/auth/status").get_json()["authenticated"] is True
    sess = session_of(unified_client)
    assert sess["firebase_user"][session_keys.STAMP_ENDS] > before and sess["user_type"] == "member"


def test_a_session_ends_with_the_grant_even_if_the_box_was_ticked(unified_client, signin, grants, hubspot, mirror, box):
    """Jay, 2026-12-17: ending access closes both ways in."""
    put_grant(grants, PAT)
    sign_in(unified_client)
    put_grant(grants, PAT, ends_in_days=-1)
    with unified_client.session_transaction() as sess:
        sess["firebase_user"][session_keys.STAMP_CHECKED] = 0
    assert unified_client.get("/api/auth/status").get_json()["authenticated"] is False
    assert len(box["patches"]) == 1


def test_a_storage_outage_mid_session_keeps_it_only_until_the_stamped_date(grants, monkeypatch):
    user = {"uid": "u", "email": PAT, session_keys.STAMP_ENDS: 2000, session_keys.STAMP_CHECKED: 0}
    monkeypatch.setattr(grant_store, "_store_factory", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert not session_check.check(user, now=1000).ended
    assert session_check.check(user, now=2500).ended


def test_a_session_that_is_not_a_grant_session_costs_nothing(monkeypatch):
    monkeypatch.setattr(grant_store, "_store_factory", lambda: (_ for _ in ()).throw(AssertionError("read")))
    monkeypatch.setattr(ta, "check_tester_access", lambda email: (_ for _ in ()).throw(AssertionError("asked")))
    assert session_check.check({"uid": "u", "email": PAT, TESTER_STAMP: 1000}, now=1100) == session_check.KEEP
    stamped = {"uid": "u", "email": PAT, session_keys.STAMP_ENDS: 99999999999, session_keys.STAMP_CHECKED: 1000}
    assert session_check.check(stamped, now=1100) == session_check.KEEP        # checked a minute ago


def test_the_access_ended_page_exists_on_the_testing_site_only(unified_client, monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "staging")
    assert unified_client.get("/access-ended").status_code != 200


def test_a_storage_outage_keeps_a_grant_session_for_an_hour_at_most(grants, monkeypatch):
    user = {"uid": "u", "email": PAT, session_keys.STAMP_ENDS: 10**10, session_keys.STAMP_CHECKED: 1000}
    monkeypatch.setattr(grant_store, "_store_factory", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert not session_check.check(user, now=1000 + 3500).ended
    assert session_check.check(user, now=1000 + 3700).ended


# ------------------------------------------------------------------ sessions HubSpot admitted

def _box_session(client, hubspot, minutes_ago):
    hubspot.reply = _response(200, {ta.TESTER_PROPERTY: "true"})
    assert sign_in(client).status_code == 200
    with client.session_transaction() as sess:
        sess["firebase_user"] = {**sess["firebase_user"], TESTER_STAMP: int(time.time()) - minutes_ago * 60}
    hubspot.calls.clear()


def signed_in(client):
    return client.get("/api/auth/status").get_json()["authenticated"]


def test_unticking_the_box_ends_an_open_session(unified_client, signin, grants, hubspot, mirror):
    _box_session(unified_client, hubspot, minutes_ago=16)
    hubspot.reply = _response(200, {ta.TESTER_PROPERTY: "false"})
    assert signed_in(unified_client) is False
    page = unified_client.get("/access-ended").get_data(as_text=True)
    assert "Your access has ended" in page and "Contact NCRC" in page and "/request-access/renew" not in page


def test_a_ticked_box_keeps_the_session_and_is_asked_once(unified_client, signin, grants, hubspot, mirror):
    _box_session(unified_client, hubspot, minutes_ago=16)
    assert signed_in(unified_client) and signed_in(unified_client)
    assert len(hubspot.calls) == 1


def test_a_hubspot_outage_keeps_a_session_for_a_day_and_is_not_asked_every_time(monkeypatch, grants):
    asked = []
    monkeypatch.setattr(ta, "check_tester_access", lambda email: asked.append(email) or
                        ta.AdmissionResult(False, ta.HUBSPOT_UNAVAILABLE, "none"))
    user = {"uid": "u", "email": PAT, TESTER_STAMP: 1000}
    first = session_check.check(user, now=3000)
    assert not first.ended and first.session_user[TESTER_STAMP] == 1000      # the last good answer does not move
    assert session_check.check(first.session_user, now=3100) == session_check.KEEP and len(asked) == 1
    assert session_check.check(first.session_user, now=1000 + 25 * 3600).ended


def test_unticking_the_box_moves_a_person_with_a_grant_onto_the_grant(unified_client, signin, grants, hubspot, mirror):
    _box_session(unified_client, hubspot, minutes_ago=16)
    put_grant(grants, PAT, level="member")
    hubspot.reply = _response(404)
    assert signed_in(unified_client)
    sess = session_of(unified_client)
    assert sess["user_type"] == "member" and sess["firebase_user"][session_keys.STAMP_ENDS] > time.time()


# ------------------------------------------------------------------ deleted accounts

@pytest.mark.parametrize("by_grant", [True, False])
def test_an_old_session_of_a_deleted_account_is_signed_out(unified_client, signin, grants, hubspot, mirror,
                                                           monkeypatch, by_grant):
    """Even when the HubSpot box is still ticked: the account is gone, so its open sessions are too."""
    hubspot.reply = _response(200, {ta.TESTER_PROPERTY: "true"})
    if by_grant:
        put_grant(grants, PAT)
    assert sign_in(unified_client).status_code == 200 and signed_in(unified_client)
    monkeypatch.setattr(session_revocation, "get_firestore_client", lambda: grants)
    session_revocation.mark_deleted(grants, UID)
    session_revocation._cache.clear()                     # another server, which has not seen the deletion
    try:
        assert signed_in(unified_client) is False
        assert set(grants.docs[("deleted_accounts", UID)]) == {session_revocation.FIELD}    # no address kept
    finally:
        session_revocation._cache.clear()
