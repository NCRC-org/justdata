"""Email the owner when a DataExplorer report finishes, so they can close the page.

Opt-in, per report: the progress page's "Email me when it's ready" button sets
`notify_pending` on the job record (request_email). When the run ends, done, no
data or failed, deliver() sends one email and clears the flag. Mail goes through
the support chat's Microsoft Graph sender (main/support/notify.py), so the button
shows only where those settings hold real values (justdata-testing today).

The backstop. A run keeps going after the browser closes (deploy-cloudrun.yml,
--no-cpu-throttling), but Cloud Run may shut down an instance that has no open
request, and only an open progress stream restarts a lost run. So each opt-in also
creates one Cloud Tasks follow-up for that job. The task calls
/dataexplorer/internal/follow-report (follow_up), which
  - emails a finished report whose email has not gone out,
  - restarts a lost run and holds the request open while it runs, which keeps the
    instance alive,
  - answers 409 while the run is healthy elsewhere, so the queue calls again later.
It is a task per request, not a scheduled job: a schedule that called the site every
few minutes would keep an instance running, and billed, all day.

Without the queue (REPORT_TASK_QUEUE unset, or the call fails) emails still go out
when the run finishes; only the restart of a lost run is missing. Setup:
scripts/setup-report-email-queue.sh.

Record fields: notify_pending, notify_base_url, notify_attempts, notify_claimed_at,
and notified (True once the email was accepted).
"""
import logging
import os
from datetime import timedelta
from typing import Dict, Optional, Tuple

from justdata.apps.dataexplorer.job_store import ACTIVE, DONE, NO_DATA, TERMINAL

logger = logging.getLogger(__name__)

MAX_SENDS = 3                    # tries per report, the first included
SEND_LOCK_SECONDS = 90           # a try younger than this is still in flight
FIRST_CHECK_SECONDS = 120        # when the follow-up task first calls
HOLD_SECONDS = 1740              # longest a follow-up holds its request; under the 1,800 s task deadline
TASK_DEADLINE = "1800s"          # Cloud Tasks' maximum for an HTTP target
TOKEN_MAX_AGE = 86400
TOKEN_SALT = "dataexplorer-follow-report"
TOKEN_HEADER = "X-Report-Follow-Up"
FOLLOW_PATH = "/dataexplorer/internal/follow-report"
TASKS_URL = "https://cloudtasks.googleapis.com/v2/projects/{project}/locations/{location}/queues/{queue}/tasks"


# ---- asking for the email ----------------------------------------------------

def available() -> bool:
    """Email can be sent from this deploy."""
    from justdata.main.support import notify
    return notify.configured() is None


def can_request(rec: Optional[Dict], uid: Optional[str]) -> bool:
    """Only the owner, and only to the address on the record (never one sent by the page)."""
    return bool(rec and uid and rec.get("owner") == uid and rec.get("owner_email")) and available()


def request_email(svc, job_id: str, on: bool, base_url: str) -> Optional[Dict]:
    """Turn the email on or off. Only a run still going can be changed, in the same
    transaction that reads its status, so a run finishing at that moment either sees
    the request or the request is refused. Returns the record as it stands."""
    def decide(rec):
        if rec.get("status") not in ACTIVE:
            return None
        if not on:
            return {"notify_pending": False}
        return {"notify_pending": True, "notified": False, "notify_attempts": 0,
                "notify_claimed_at": None, "notify_base_url": base_url.rstrip("/")}
    return svc.store.transact(job_id, decide)


# ---- the message -------------------------------------------------------------

def _line(text) -> str:
    return " ".join(str(text or "").split())


def message(rec: Dict) -> Tuple[str, str]:
    """(subject, plain text body)."""
    from justdata.main.account.content import ap_date
    from justdata.main.account.history import dataexplorer_detail, dataexplorer_geography
    base, kind, status = rec.get("notify_base_url") or "", rec.get("report_type"), rec.get("status")
    what = _line(dataexplorer_geography(kind, rec.get("request")))
    detail = _line(dataexplorer_detail(kind, rec.get("request")))
    about = f"{'Lender' if kind == 'lender' else 'Area'} Report: {what}" + (f"\n{detail}" if detail else "")
    if status == DONE:
        until = ap_date((rec.get("result") or {}).get("expires_at"))
        subject = "Your JustData report is ready"
        body = (f"Your DataExplorer report is ready.\n\n{about}\n\n"
                f"Open the report:\n{base}/dataexplorer/report/{rec['job_id']}\n\n"
                "If you are signed out, sign in to JustData first, then open the link. "
                f"The report is also listed on your account page:\n{base}/account"
                + (f"\n\nIt is available until {until}." if until else ""))
    elif status == NO_DATA:
        from justdata.apps.dataexplorer.job_service import no_data_message
        subject = "Your JustData report found no data"
        body = (f"Your DataExplorer report finished and found no data.\n\n{about}\n\n"
                f"{_line((rec.get('error') or {}).get('message')) or no_data_message(kind)}\n\n"
                f"Change your choices and run it again:\n{base}/dataexplorer/")
    else:
        subject = "Your JustData report could not be completed"
        body = (f"Your DataExplorer report could not be completed.\n\n{about}\n\n"
                f"{_line((rec.get('error') or {}).get('message')) or 'We could not complete this report.'}\n\n"
                f"Run it again:\n{base}/dataexplorer/")
    return subject, (f"Hello,\n\n{body}\n\n"
                     "You asked for this email on the report page. Replies are not monitored.\n\n"
                     "National Community Reinvestment Coalition")


# ---- sending -----------------------------------------------------------------

def deliver(svc, job_id: str) -> bool:
    """Send the email for a finished report if one is owed. At most one caller sends at
    a time. Returns True when nothing more is owed. Never raises."""
    try:
        return _deliver(svc, job_id)
    except Exception as e:                    # noqa: BLE001 - an email never affects a report
        logger.warning("DataExplorer report email for %s failed: %s", job_id, type(e).__name__)
        return False


def _deliver(svc, job_id: str) -> bool:
    from justdata.main.support import notify
    outcome = ["none"]

    def decide(rec):
        outcome[0] = "none"                   # reset on every attempt of the transaction
        if not rec.get("notify_pending") or rec.get("status") not in TERMINAL:
            return None
        now, claimed = svc.now(), rec.get("notify_claimed_at")
        if claimed and (now - claimed).total_seconds() < SEND_LOCK_SECONDS:
            outcome[0] = "busy"
            return None
        tries = int(rec.get("notify_attempts") or 0)
        if tries >= MAX_SENDS:
            outcome[0] = "gave_up"
            return {"notify_pending": False}
        outcome[0] = "send"
        return {"notify_claimed_at": now, "notify_attempts": tries + 1}

    rec = svc.store.transact(job_id, decide)
    if rec is None:
        return True                           # deleted with the account
    if outcome[0] == "gave_up":
        logger.error("[ERROR] DataExplorer report email for %s given up after %s tries", job_id, MAX_SENDS)
        return True
    if outcome[0] != "send":
        return not rec.get("notify_pending")
    subject, body = message(rec)
    if not notify.send_message([rec.get("owner_email")], subject, body, content_type="Text", source="report email"):
        return False
    svc.store.update(job_id, {"notify_pending": False, "notified": True})
    logger.info("DataExplorer report email sent for %s", job_id)
    return True


# ---- the follow-up task ------------------------------------------------------

def _serializer(secret):
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(secret, salt=TOKEN_SALT)


def sign(secret, job_id: str) -> str:
    return _serializer(secret).dumps(job_id)


def verified_job_id(secret, token: Optional[str]) -> Optional[str]:
    """The job id a task's header was signed for, or None."""
    from itsdangerous import BadData
    try:
        return _serializer(secret).loads(token or "", max_age=TOKEN_MAX_AGE)
    except BadData:
        return None


def _post_task(url: str, body: Dict):
    # The service's own runtime account, not one of the app's BigQuery key accounts.
    from google.auth import compute_engine
    from google.auth.transport.requests import AuthorizedSession
    return AuthorizedSession(compute_engine.Credentials()).post(url, json=body, timeout=10)


def schedule_follow_up(secret, job_id: str, host_url: str, now) -> bool:
    """Create the job's Cloud Tasks follow-up. Never raises; a failure is logged and the
    email still goes out if the run finishes on its own."""
    queue = (os.getenv("REPORT_TASK_QUEUE") or "").strip()
    if not queue:
        return False
    url = TASKS_URL.format(project=os.getenv("GCP_PROJECT_ID", "justdata-ncrc"),
                           location=os.getenv("REPORT_TASK_LOCATION", "us-east1"), queue=queue)
    at = (now + timedelta(seconds=FIRST_CHECK_SECONDS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    task = {"task": {"scheduleTime": at, "dispatchDeadline": TASK_DEADLINE, "httpRequest": {
        "httpMethod": "POST", "url": host_url.rstrip("/") + FOLLOW_PATH,
        "headers": {TOKEN_HEADER: sign(secret, job_id)}}}}
    try:
        resp = _post_task(url, task)
        if resp.status_code == 200:
            return True
        logger.warning("DataExplorer follow-up task for %s refused: HTTP %s", job_id, resp.status_code)
    except Exception as e:                    # noqa: BLE001
        logger.warning("DataExplorer follow-up task for %s failed: %s", job_id, type(e).__name__)
    return False


def follow_up(svc, job_id: str, claim_and_start) -> bool:
    """One call from the task. True when there is nothing left to do (the task ends),
    False to be called again. `claim_and_start(rec) -> thread or None` takes a queued or
    lost run for this instance."""
    rec = svc.store.get(job_id)
    if rec is None or not rec.get("notify_pending"):
        return True
    if svc.needs_claim(rec):
        worker = claim_and_start(rec)
        if worker is not None:
            worker.join(HOLD_SECONDS)         # this open request keeps the instance alive
    rec = svc.store.get(job_id)
    if rec is None or not rec.get("notify_pending"):
        return True
    return deliver(svc, job_id) if rec.get("status") in TERMINAL else False
