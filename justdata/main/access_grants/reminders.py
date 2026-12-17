"""The daily job: remind people whose access is ending, mark grants that have run out, and purge old access
request records. Cloud Scheduler calls it through the internal route in blueprint.py.

A reminder goes out once per threshold (14 days, 3 days, the day it ends). It is marked as sent before the
email goes out and given back only if the send definitely failed, so a retry cannot send it twice. If the job
runs late, only the most urgent reminder that is due is sent. The test-site recipient rule and the testing
outbox apply to these emails exactly as they do to the confirmation email.
"""
import logging
from justdata.main.access_grants import admission, rules, store as grant_store
from justdata.main.access_request import config, mailer, store as request_store
from justdata.main.account.content import ap_date
from justdata.main.support import notify

logger = logging.getLogger(__name__)


def message(grant: dict, days_left: int, renew_url: str):
    """(subject, plain text body) for a reminder."""
    first = (grant.get("name") or "").split(" ")[0].rstrip(",;.") or "there"
    date = ap_date(grant.get("ends_at"))
    if days_left > 0:
        subject = f"Your JustData access ends on {date}"
        line = f"Your access to JustData ends on {date}."
    else:
        subject = "Your JustData access ends today"
        line = f"Your access to JustData ends today, {date}."
    body = (f"Hello {first},\n\n{line}\n\n"
            f"To keep or get it back, ask NCRC to renew it:\n{renew_url}\n\n"
            "Nothing renews on its own. If you no longer need JustData, you do not need to do anything. "
            "Replies to this email are not monitored.\n\n"
            "National Community Reinvestment Coalition")
    return subject, body


def run() -> dict:
    """Run the job once. Returns counts only: no address or name leaves this function."""
    now = rules.now_utc()
    grants = grant_store.get_store()
    renew_url = f"{config.confirm_base_url()}{config.RENEW_PATH}"
    counts = {"reminders_sent": 0, "reminders_failed": 0, "skipped_test_site": 0, "marked_ended": 0,
              "hubspot_failed": 0, "purged": 0}

    for grant in grants.list_active():
        email = grant.get("email") or ""
        view = rules.view(grant, now)
        due = rules.reminders_due(grant, now)
        if due and not mailer.may_send_to(email):
            counts["skipped_test_site"] += 1
        elif due:
            day = min(due)
            covered = tuple(d for d in due if d != day)
            if grants.claim_reminder(email, day, now, also=covered):
                subject, body = message(grant, view.days_left, renew_url)
                if mailer.deliver(email, subject, body, renew_url, grant_store.grant_key(email)[:8]) == notify.FAILED:
                    grants.release_reminder(email, (day,) + covered)
                    counts["reminders_failed"] += 1
                else:
                    counts["reminders_sent"] += 1
        if view.state == rules.ENDED:
            counts["marked_ended"] += 1
            admission.close_if_over(email, grant, view.state)

    # Boxes HubSpot would not let go of, from this run or an earlier one: try once more, then report them.
    for grant in grants.list_box_pending():
        email = grant.get("email") or ""
        if not admission.close_if_over(email, grant, rules.view(grant, now).state):
            counts["hubspot_failed"] += 1
    if counts["hubspot_failed"]:
        logger.error("access grants: %d ended grants still have the HubSpot box ticked", counts["hubspot_failed"])

    counts["purged"] = request_store.get_store().purge_expired(now)
    logger.info("access grants: daily job %s", counts)
    return counts
