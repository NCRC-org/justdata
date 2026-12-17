"""Two routes outside the staff pages.

GET  /access-ended                      The page a person sees when their access has ended. Testing site only.
POST /internal/access-grants/daily      The daily job (reminders, ended grants, purge), for Cloud Scheduler.

The job route has no session. It answers only when ACCESS_JOB_TOKEN is set, and only to a request whose
X-Access-Job-Token header equals it (compared in constant time), the way the DataExplorer follow-up route answers
only to its signed header. It returns counts, never an address or a name.
"""
import hmac
import logging
import os
from datetime import date

from flask import Blueprint, abort, jsonify, render_template, request, session

from justdata.main.access_grants import reminders
from justdata.main.access_grants.session_keys import ENDED_KEY
from justdata.main.access_request import config
from justdata.main.account.content import ap_day
from justdata.main.auth.access_overlay import is_early_access_site

logger = logging.getLogger(__name__)

grants_bp = Blueprint("access_grants", __name__)

JOB_PATH = "/internal/access-grants/daily"
TOKEN_HEADER = "X-Access-Job-Token"


def _job_token() -> str:
    return (os.getenv("ACCESS_JOB_TOKEN") or "").strip()


@grants_bp.route("/access-ended", methods=["GET"])
def access_ended():
    if not is_early_access_site():
        abort(404)
    try:
        ended_on = ap_day(date.fromisoformat(session.get(ENDED_KEY) or ""))
    except ValueError:
        ended_on = ""
    resp = render_template("access_ended.html", app_name="Access ended", ended_on=ended_on,
                           renew_url=config.RENEW_PATH if ended_on and config.enabled() else "",
                           app_description="Your JustData access has ended.")
    return resp, 200, {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"}


@grants_bp.route(JOB_PATH, methods=["POST"])
def daily_job():
    token = _job_token()
    if not token or not config.staff_pages_on():
        abort(404)
    if not hmac.compare_digest(request.headers.get(TOKEN_HEADER, "").encode("utf-8"), token.encode("utf-8")):
        return jsonify({"error": "not allowed"}), 401
    return jsonify(reminders.run())
