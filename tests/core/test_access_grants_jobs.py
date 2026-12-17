"""The daily job (reminders, ended grants, purge), its protected route, the account page line and account
deletion. Mail, Firestore and BigQuery are faked."""
import re
from datetime import timedelta

import pytest

from justdata.main.access_grants import hubspot_box, reminders, rules, store as gs
from justdata.main.access_request import mailer, store as astore
from justdata.main.support import notify
from tests.core.grant_helpers import put_grant, read_grant
from tests.core.test_access_request import (  # noqa: F401  (fixtures and helpers)
    ORIGIN, client, doors, flow, optimistic, race, set_production_keys)
from tests.core.test_access_review import no_real_hubspot  # noqa: F401
from tests.core.test_support_chat import sign_in

PAT = "pat@example.org"
JOB = "/internal/access-grants/daily"


def reminder_mails(env):
    return [s["message"] for s in env.graph.sends if s["message"]["subject"].startswith("Your JustData access")]


def sent_to(env):
    return [m["toRecipients"][0]["emailAddress"]["address"] for m in reminder_mails(env)]


@pytest.fixture
def jobs(flow):
    flow.patch.setenv("JUSTDATA_ENV", "testing")
    flow.patch.delenv("ACCESS_REQUEST_LOCAL_DEV", raising=False)
    set_production_keys(flow)        # real Turnstile keys: not a deployed test site, so any address may be emailed
    return flow


def grant_in(env, days_ahead, email=PAT, **over):
    return put_grant(env.db, email, env="testing", ends_in_days=days_ahead, **over)


# ------------------------------------------------------------------ reminders

@pytest.mark.parametrize("days_ahead,expect", [(30, 0), (15, 0), (14, 1), (8, 1), (3, 1), (0, 1)])
def test_a_reminder_goes_out_at_14_and_3_days_and_on_the_day(jobs, days_ahead, expect):
    grant_in(jobs, days_ahead)
    assert reminders.run()["reminders_sent"] == expect and len(reminder_mails(jobs)) == expect


def test_each_reminder_is_sent_once_however_often_the_job_runs(jobs):
    g = grant_in(jobs, 14)
    for _ in range(3):
        reminders.run()
    assert len(reminder_mails(jobs)) == 1
    # three days out, then the day itself: one more each, and none after
    for ahead in (3, 0):
        put = read_grant(jobs.db, PAT, "testing")
        put["ends_at"] = rules.end_of_day(rules.eastern_date(rules.now_utc()) + timedelta(days=ahead))
        reminders.run()
        reminders.run()
    assert len(reminder_mails(jobs)) == 3
    assert set(read_grant(jobs.db, PAT, "testing")["reminders"]) == {"14", "3", "0"} and g


def test_a_late_job_sends_only_the_most_urgent_reminder_due(jobs):
    grant_in(jobs, 2)                                     # both the 14 day and the 3 day reminders are due
    reminders.run()
    reminders.run()
    assert len(reminder_mails(jobs)) == 1
    assert set(read_grant(jobs.db, PAT, "testing")["reminders"]) == {"14", "3"}


def test_the_reminder_text_and_link(jobs):
    grant_in(jobs, 3)
    reminders.run()
    mail = reminder_mails(jobs)[0]
    body = mail["body"]["content"]
    assert mail["subject"].startswith("Your JustData access ends on ")
    assert "Hello Pat," in body and "https://flow.example.org/request-access/renew" in body
    assert "Nothing renews on its own." in body and "pat@example.org" not in body
    assert "—" not in body and "–" not in body


def test_the_day_it_ends_the_subject_says_today(jobs):
    grant_in(jobs, 0)
    reminders.run()
    assert reminder_mails(jobs)[0]["subject"] == "Your JustData access ends today"


def test_a_failed_send_gives_the_reminder_back_so_the_next_run_tries_again(jobs, monkeypatch):
    grant_in(jobs, 3)
    real = reminders.mailer.deliver
    monkeypatch.setattr(reminders.mailer, "deliver", lambda *a: notify.FAILED)
    assert reminders.run()["reminders_failed"] == 1
    assert read_grant(jobs.db, PAT, "testing")["reminders"] == {}
    monkeypatch.setattr(reminders.mailer, "deliver", real)
    assert reminders.run()["reminders_sent"] == 1


def test_a_send_that_may_have_gone_out_is_not_sent_again(jobs, monkeypatch):
    grant_in(jobs, 3)
    monkeypatch.setattr(reminders.mailer, "deliver", lambda *a: notify.UNKNOWN)
    reminders.run()
    reminders.run()
    assert set(read_grant(jobs.db, PAT, "testing")["reminders"]) == {"14", "3"}


def test_two_jobs_at_once_send_one_reminder(optimistic_jobs):
    env = optimistic_jobs
    grant_in(env, 3)
    race(4, lambda i: reminders.run())
    assert len(reminder_mails(env)) == 1


@pytest.fixture
def optimistic_jobs(optimistic):
    optimistic.patch.setenv("JUSTDATA_ENV", "testing")
    optimistic.patch.delenv("ACCESS_REQUEST_LOCAL_DEV", raising=False)
    set_production_keys(optimistic)
    return optimistic


def test_no_reminder_for_an_ended_or_revoked_grant_and_the_job_marks_ended_ones(jobs):
    unticked = []
    jobs.patch.setattr(hubspot_box, "untick", lambda email: unticked.append(email) or hubspot_box.UNTICKED)
    grant_in(jobs, -2)
    grant_in(jobs, 5, email="rev@example.org", status="revoked")
    counts = reminders.run()
    assert counts["reminders_sent"] == 0 and counts["marked_ended"] == 1
    assert read_grant(jobs.db, PAT, "testing")["status"] == "ended"
    assert read_grant(jobs.db, "rev@example.org", "testing")["status"] == "revoked"
    reminders.run()
    assert unticked == [PAT]                              # once, however often the job runs


def test_the_job_reports_a_box_hubspot_would_not_let_go_of_and_retries_it(jobs, caplog):
    answer = [hubspot_box.FAILED]
    jobs.patch.setattr(hubspot_box, "untick", lambda email: answer[0])
    grant_in(jobs, -2)
    assert reminders.run()["hubspot_failed"] == 1 and "still have the HubSpot box ticked" in caplog.text
    assert PAT not in caplog.text
    answer[0] = hubspot_box.UNTICKED
    assert reminders.run()["hubspot_failed"] == 0
    assert read_grant(jobs.db, PAT, "testing")["box_pending"] is False


def test_an_extended_grant_is_reminded_again_for_its_new_end_date(jobs):
    grant_in(jobs, 3)
    reminders.run()
    jobs.db.docs[("access_grants_testing", gs.grant_key(PAT))].update(reminders={}, ends_at=rules.end_of_day(
        rules.eastern_date(rules.now_utc()) + timedelta(days=3)))
    reminders.run()
    assert len(reminder_mails(jobs)) == 2


def test_other_environments_grants_are_not_reminded(jobs):
    put_grant(jobs.db, PAT, env="production", ends_in_days=3)
    put_grant(jobs.db, PAT, env="staging", ends_in_days=3)
    assert reminders.run()["reminders_sent"] == 0 and reminder_mails(jobs) == []


def test_on_a_deployed_test_site_only_fake_domains_and_listed_digests_are_emailed(jobs):
    """Cloudflare test keys are in use, so the confirmation email's recipient rule applies to reminders too."""
    jobs.patch.delenv("TURNSTILE_SITE_KEY")          # Cloudflare's test keys stand in
    jobs.patch.delenv("TURNSTILE_SECRET_KEY")
    grant_in(jobs, 3, email="real.person@gmail.com")
    grant_in(jobs, 3, email="fake@person.example")
    counts = reminders.run()
    assert counts["skipped_test_site"] == 1 and counts["reminders_sent"] == 1
    assert reminder_mails(jobs) == []                     # the fake address went to the outbox, not to Graph
    outbox = jobs.db.rows("access_request_outbox")
    assert len(outbox) == 1 and outbox[0]["to"] == "fake@person.example"
    assert read_grant(jobs.db, "real.person@gmail.com", "testing")["reminders"] == {}      # nothing marked as sent
    jobs.patch.setenv("ACCESS_REQUEST_TEST_RECIPIENTS", mailer.config.recipient_digest("real.person@gmail.com"))
    assert reminders.run()["reminders_sent"] == 1 and sent_to(jobs) == ["real.person@gmail.com"]


def test_the_job_purges_old_requests_too(jobs):
    token = "t" * 20
    jobs.db.docs[("access_requests_testing", astore.hash_token(token))] = {
        "status": "pending", "purge_after": astore.utcnow() - timedelta(days=1), "email": "x@example.org"}
    assert reminders.run()["purged"] == 1 and jobs.db.count("access_requests") == 0


# ------------------------------------------------------------------ the protected route

def post_job(env, token=None, **kw):
    headers = {"X-Access-Job-Token": token} if token is not None else {}
    return env.client.post(JOB, headers=headers, **kw)


def test_the_route_is_off_without_a_token_setting(jobs):
    jobs.patch.delenv("ACCESS_JOB_TOKEN", raising=False)
    assert post_job(jobs, "anything").status_code == 404


def test_the_route_needs_the_exact_token(jobs):
    jobs.patch.setenv("ACCESS_JOB_TOKEN", "s3cret-job-token")
    assert post_job(jobs).status_code == 401
    assert post_job(jobs, "wrong").status_code == 401
    assert jobs.client.get(JOB, headers={"X-Access-Job-Token": "s3cret-job-token"}).status_code == 405


def test_the_route_runs_the_job_and_returns_counts_only(jobs):
    jobs.patch.setenv("ACCESS_JOB_TOKEN", "s3cret-job-token")
    grant_in(jobs, 3)
    r = post_job(jobs, "s3cret-job-token")
    assert r.status_code == 200
    assert r.get_json() == {"reminders_sent": 1, "reminders_failed": 0, "skipped_test_site": 0, "marked_ended": 0,
                            "hubspot_failed": 0, "purged": 0}
    assert "pat" not in r.get_data(as_text=True).lower()


def test_the_route_is_not_behind_a_session_but_the_staff_pages_still_are(jobs):
    jobs.patch.setenv("ACCESS_JOB_TOKEN", "s3cret-job-token")
    assert post_job(jobs, "s3cret-job-token").status_code == 200      # no sign-in
    assert jobs.client.post("/admin/access-grants/extend", json={}, headers=ORIGIN).status_code != 200


# ------------------------------------------------------------------ your account

def test_your_account_says_when_access_runs_until_and_links_to_renewal(unified_client, monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    sign_in(unified_client, user_type="tester")
    with unified_client.session_transaction() as sess:
        sess["firebase_user"] = {**sess["firebase_user"], "grant_ends": int(rules.end_of_day(
            rules.eastern_date(rules.now_utc()) + timedelta(days=40)).timestamp()),
                                 "grant_checked": int(rules.now_utc().timestamp())}
    html = unified_client.get("/account").get_data(as_text=True)
    assert re.search(r"Your access runs until [A-Z][a-z]+\.? \d{1,2}, \d{4}\.", html)
    sign_in(unified_client, user_type="tester")
    assert "Your access runs until" not in unified_client.get("/account").get_data(as_text=True)


# ------------------------------------------------------------------ account deletion

def test_deleting_an_account_removes_its_grants_and_renewal_requests_everywhere_and_says_so(flow):
    from justdata.main.auth.services import account_deletion as ad

    class FakeAuth:
        deleted = []

        def get_user(self, uid):
            return type("U", (), {"email": PAT})()

        def delete_user(self, uid):
            self.deleted.append(uid)
    for env in ("testing", "staging", "production", "dev"):
        put_grant(flow.db, PAT, env=env)
        flow.db.docs[(f"access_requests_{env}", f"r-{env}")] = {"email": PAT, "kind": "renewal", "status": "confirmed"}
    flow.db.docs[("access_grants_testing", "other")] = {"email": "someone.else@example.org"}
    flow.db.docs[("users", "u1")] = {"email": PAT, "userType": "tester"}
    result = ad.delete_account("u1", "self", email=PAT, bigquery_client=object(), db=flow.db,
                               firebase_auth=FakeAuth(), bigquery_steps=lambda c, u, e=None: [])
    assert result.ok
    for env in ("testing", "staging", "production", "dev"):
        assert result.counts[f"access_grants_{env}"] == 1 and result.counts[f"access_requests_{env}"] == 1
    assert flow.db.count("access_grants") == 1 and ("access_grants_testing", "other") in flow.db.docs
    assert flow.db.count("access_requests") == 0
