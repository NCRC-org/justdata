"""The public access request flow.

  GET  /request-access                       the form, server-rendered
  POST /request-access                       JSON only: same-origin, honeypot, Turnstile, limits. Always "Check your email".
  GET  /request-access/finish/<token>        the private page the emailed link opens. Opening it changes nothing.
  POST /request-access/finish/<token>/companies   company name search for a valid pending token
  POST /request-access/finish/<token>        confirm: validate, re-read the company, confirm in a transaction, post to Slack

Every route answers only when config.enabled(): the switch is on and every setting the flow needs is present.
The finish routes send Cache-Control: no-store, Referrer-Policy: no-referrer and noindex, and the finish page
loads no analytics and none of the shared tools (chat, feedback, tours, early access note). Every flow route
sends Content-Security-Policy: frame-ancestors 'none'.

Tokens and logs. The token stays in the URL path (the owner's decision: a fragment can be lost by mail
gateways, and only staff with project access read the logs, who can already read the records). So the finish
address, token included, DOES appear in Cloud Run's request logs. What this code does about it: none of its
own log lines holds a token, an email address or a name (records are named by the first 8 characters of the
token's hash), and page_url values sent to the chat or the feedback form are cut at /request-access/finish/
(support/config.strip_private_path).

Posting to Slack is at least once, not exactly once. The post is an email to the channel, so a crash between
the send and the posted marker can post twice (every post carries a short reference, the first 8 characters of
the record id, so staff can spot a repeat), and a record whose post keeps failing is kept confirmed with
slack_posted_at empty. Later POSTs retry such records, oldest first, up to 3 retries each, under a claim that
makes two instances unlikely to post the same record at once. Retries stop after 3, and with no traffic they
do not run, so staff watch the "Not posted to Slack" list on /admin/access-request-outbox.

Work done inside a visitor's request is bounded: Firestore calls carry a 5 second timeout, BigQuery reads 15,
and purge and retry run after the main work, in a helper thread the request waits for at most 3 seconds.
Purge runs at most once every 10 minutes per instance.
"""
import logging
import secrets
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

from flask import Blueprint, abort, jsonify, render_template, request

from justdata.main.access_request import config, mailer, renewal, slack_post, store as store_mod, turnstile
from justdata.main.access_request.web import (
    SERVER_TROUBLE, bad, call_matching, clean_text, json_request, open_store, staff_facts)
from justdata.main.support import config as support_config, contact, notify

logger = logging.getLogger(__name__)

access_request_bp = Blueprint("access_request", __name__)

NAME_MAX = 100
JOB_TITLE_MAX = 120
ORG_NAME_MAX = 150
PURPOSE_MAX = 600
COMPANY_ID_MAX = 64
RETRIES_PER_REQUEST = 3          # unposted records retried on one POST
CLEANUP_WAIT_SECONDS = 3         # the most a visitor's request waits for purge and retry
PURGE_EVERY_SECONDS = 600        # purge runs at most this often per instance

# "I am": the key is stored, the label is shown to staff.
GROUPS = {
    "member_staff": "Staff at an NCRC member organization",
    "partner": "Staff at an NCRC partner organization",
    "journalist": "Journalist",
    "regulator": "Regulator or government staff",
    "industry": "Financial industry professional",
    "researcher": "Researcher or academic",
    "community": "Community organization or advocate",
    "other": "Other",
}

CHECK_EMAIL = {"ok": True}
UNAVAILABLE = {"ok": False, "code": "unavailable",
               "error": "This link has expired or was already used. You can request access again."}
MAYBE_NOT_SENT = ("We may not have been able to send the email. If it does not arrive in a few minutes, "
                  "try again tomorrow.")
_cleanup_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="access-cleanup")
_last_purge = None               # time.monotonic() of the last purge started in this process


def _company_dict(c) -> dict:
    return {"id": str(getattr(c, "id", "") or ""), "name": str(getattr(c, "name", "") or ""),
            "city": str(getattr(c, "city", "") or ""), "state": str(getattr(c, "state", "") or "")}


def _group(value) -> str:
    return value if isinstance(value, str) and value in GROUPS else ""


# ------------------------------------------------------------------ gate and headers

@access_request_bp.before_request
def _only_when_ready():
    if not config.enabled():
        abort(404)


@access_request_bp.after_request
def _private_headers(resp):
    resp.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    if request.path.startswith(config.FINISH_PREFIX):
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    elif request.method == "POST":
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------------------------------------------------ helpers

def _private(**context):
    """Context for a page whose address holds a token: no chat, feedback form, tours or early access note.
    base_app.html reads private_page; the two overrides cover the header partial's own checks."""
    return {"private_page": True, "early_access_enabled": lambda: False, "support_chat_enabled": False, **context}


def _plain_unavailable():
    return render_template("request_access_unavailable.html", **_private(
        app_name="Request access", app_description="This access link is no longer valid.")), 404


def _cleanup_job(store):
    """Purge (at most every 10 minutes per instance), then retry unposted confirmed requests. Runs in a helper
    thread; every step is best effort."""
    global _last_purge
    now = time.monotonic()
    if _last_purge is None or now - _last_purge >= PURGE_EVERY_SECONDS:
        _last_purge = now
        try:
            store.purge_expired()
        except Exception as e:   # noqa: BLE001
            logger.info("access request: cleanup skipped (%s)", type(e).__name__)
    try:
        for token_hash, _rec in store.unposted()[:RETRIES_PER_REQUEST]:
            rec = store.claim_post(token_hash)
            if rec is not None:
                _post_to_slack(store, token_hash, rec, retry=True)
    except Exception as e:   # noqa: BLE001
        logger.info("access request: retry skipped (%s)", type(e).__name__)


def _cleanup_and_retry(store):
    """After the main work of a POST: start purge and retry and wait at most CLEANUP_WAIT_SECONDS for them.
    A slow or failing cleanup never fails the visitor's request; it keeps running in its helper thread."""
    future = _cleanup_pool.submit(_cleanup_job, store)
    try:
        future.result(timeout=CLEANUP_WAIT_SECONDS)
    except FutureTimeout:
        logger.info("access request: cleanup still running; not waiting")
    except Exception as e:   # noqa: BLE001
        logger.info("access request: cleanup failed (%s)", type(e).__name__)


def _post_to_slack(store, token_hash: str, rec: dict, retry: bool = False) -> bool:
    """Post one confirmed request to the channel and record it. False (logged, record kept) on failure."""
    rid = store_mod.short_id(token_hash)
    org = rec.get("organization") or {}
    company_id = org.get("company_id") or None
    facts = staff_facts(rec.get("email"), company_id)
    match = call_matching("email_matches_company", None, rec.get("email"), company_id) if company_id else None
    base = config.confirm_base_url()
    review_url = f"{base}/admin/access-requests#r-{rid}" if base else ""
    if rec.get("kind") == renewal.KIND:
        subject, body = slack_post.build_renewal(rec, ref=rid, review_url=review_url)
    else:
        subject, body = slack_post.build(rec, facts, GROUPS, domain_match=match, ref=rid, review_url=review_url)
    posted = False
    try:
        posted = contact.deliver(subject, body)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request %s: Slack post raised (%s)", rid, type(e).__name__)
    if posted:
        try:
            store.mark_slack_posted(token_hash)
        except Exception as e:   # noqa: BLE001
            logger.warning("access request %s: could not record the post (%s)", rid, type(e).__name__)
        if retry:
            logger.info("access request %s: posted on retry", rid)
    else:
        logger.error("access request %s: confirmed but NOT posted to Slack; slack_posted_at left empty", rid)
    return posted


# ------------------------------------------------------------------ the public page

@access_request_bp.route(config.REQUEST_PATH, methods=["GET"])
def form_page():
    from justdata.main import landing_content as lc
    site_key, _secret = config.turnstile_keys()
    return render_template(
        "request_access.html",
        app_name="Request access",
        app_description=("Request access to JustData, NCRC's platform for mortgage lending, small business "
                         "lending and bank branch data. Open to NCRC members and select partners, and on "
                         "request to journalists, regulators and financial industry professionals."),
        canonical_url=config.public_base_url() + config.REQUEST_PATH,
        access_statement=lc.ACCESS_STATEMENT,
        groups=GROUPS,
        turnstile_site_key=site_key,
        name_max=NAME_MAX, purpose_max=PURPOSE_MAX,
    )


@access_request_bp.route(config.REQUEST_PATH, methods=["POST"])
def submit():
    data, err = json_request()
    if err:
        return err
    # A filled honeypot gets the normal answer and nothing else happens.
    if clean_text(data.get("website"), 200):
        return jsonify(CHECK_EMAIL)
    name = clean_text(data.get("name"), NAME_MAX)
    email = support_config.valid_email(clean_text(data.get("email"), 254)).lower()
    if not name:
        return bad("Enter your name.", "name")
    if not email:
        return bad("Enter a full email address, like name@example.org.", "email")
    personal = bool(call_matching("is_personal_email", False, email))
    return _send_confirmation(data, email, {
        "name": name, "email": email, "group": _group(data.get("group")),
        "purpose": clean_text(data.get("purpose"), PURPOSE_MAX), "personal_email": personal})


@access_request_bp.route(config.RENEW_PATH, methods=["GET"])
def renew_page():
    site_key, _secret = config.turnstile_keys()
    return render_template(
        "request_access_renew.html", app_name="Renew access",
        app_description="Ask NCRC to renew your access to JustData.", turnstile_site_key=site_key)


@access_request_bp.route(config.RENEW_PATH, methods=["POST"])
def renew_submit():
    """The same confirmation flow as a new request, started from an email address alone. The answer is the same
    for every address: nothing here says whether the address has a grant."""
    data, err = json_request()
    if err:
        return err
    if clean_text(data.get("website"), 200):
        return jsonify(CHECK_EMAIL)
    email = support_config.valid_email(clean_text(data.get("email"), 254)).lower()
    if not email:
        return bad("Enter a full email address, like name@example.org.", "email")
    return _send_confirmation(data, email, {"name": "", "email": email, "kind": renewal.KIND}, renewal=True)


def _send_confirmation(data: dict, email: str, record: dict, renewal: bool = False):
    """Everything after the fields are valid: the test-site rule, the robot check, the limits, the pending
    record and the confirmation email. Always the same "Check your email" unless something failed."""
    if not mailer.may_send_to(email):
        return bad(config.TEST_SITE_MESSAGE, "email", 403)
    ip = contact.client_ip()
    if not turnstile.verify(data.get("turnstile"), ip):
        return bad("We could not run the robot check. Reload the page and try again.", "turnstile")

    store = open_store()
    if store is None:
        return bad(SERVER_TROUBLE, "", 503)
    # The network count is an ATTEMPT count: it is taken once the robot check passes and is never given back,
    # whatever happens to the email. The email and site counts below are SEND counts: they are given back
    # only when the email definitely did not go out.
    taken = []   # (kind, value, window) send counts taken so far
    try:
        hour, day = store_mod.window_key(3600), store_mod.window_key(86400)
        ip_key, email_key = config.network_key(ip), config.canonical_email(email)
        if not store.take("ip", ip_key, hour, config.ip_hourly()):
            return bad("Too many requests from your network. Please try again later.", "", 429)
        if not store.take("email", email_key, day, config.email_daily()):
            return jsonify(CHECK_EMAIL)   # the same answer; no email goes out
        taken.append(("email", email_key, day))
        # The site counts come last, only for an email that will really go out.
        if not store.take("site_hour", "all", hour, config.site_hourly()):
            _give_back(store, taken)
            return bad("We are getting a lot of requests right now. Please try again later.", "", 429)
        taken.append(("site_hour", "all", hour))
        if not store.take("site_day", "all", day, config.site_daily()):
            _give_back(store, taken)
            return bad("We are getting a lot of requests today. Please try again tomorrow.", "", 429)
        taken.append(("site_day", "all", day))
    except Exception as e:   # noqa: BLE001 - counters unreadable: refuse to send
        logger.warning("access request: limits unreadable (%s)", type(e).__name__)
        return bad(SERVER_TROUBLE, "", 503)

    token = secrets.token_urlsafe(32)
    token_hash = store_mod.hash_token(token)
    rid = store_mod.short_id(token_hash)
    try:
        store.create_pending(token_hash, record)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request %s: could not save (%s)", rid, type(e).__name__)
        _give_back(store, taken)
        return bad(SERVER_TROUBLE, "", 503)
    result = mailer.send_confirmation(email, token, rid, renewal=renewal)
    if result == notify.FAILED:
        _give_back(store, taken)   # definitely not sent: the person can try again
        return bad(SERVER_TROUBLE, "", 503)
    if result == notify.UNKNOWN:
        # It may have been sent. Keep the counts so a retry cannot send a second email.
        return bad(MAYBE_NOT_SENT, "", 503)
    _cleanup_and_retry(store)
    return jsonify(CHECK_EMAIL)


def _give_back(store, taken):
    for kind, value, window in taken:
        try:
            store.release(kind, value, window)
        except Exception as e:   # noqa: BLE001
            logger.info("access request: could not release a count (%s)", type(e).__name__)


# ------------------------------------------------------------------ the private finish page

def _pending(token: str):
    """(store, token hash, record), the record None unless the link is pending and unexpired.
    The store is None when storage is down."""
    store = open_store()
    if store is None:
        return None, "", None
    token_hash = store_mod.hash_token(token)
    try:
        return store, token_hash, store.usable(token_hash)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request %s: read failed (%s)", store_mod.short_id(token_hash), type(e).__name__)
        return None, token_hash, None


@access_request_bp.route(config.FINISH_PREFIX + "<token>", methods=["GET"])
def finish_page(token):
    store, _h, rec = _pending(token)
    if store is None:
        return render_template("request_access_unavailable.html", **_private(
            app_name="Request access", trouble=True, app_description="Request access to JustData.")), 503
    if rec is None:
        return _plain_unavailable()
    if rec.get("kind") == renewal.KIND:
        return _renewal_finish_page(rec)
    personal = bool(rec.get("personal_email"))
    suggestions = [] if personal else [_company_dict(c) for c in
                                      (call_matching("suggest_by_email", [], rec.get("email"), config.COMPANY_RESULTS) or [])
                                      ][:config.COMPANY_RESULTS]
    return render_template(
        "request_access_finish.html",
        **_private(),
        app_name="Finish your request",
        app_description="Finish your JustData access request.",
        name=rec.get("name") or "", email=rec.get("email") or "", personal=personal,
        group=rec.get("group") or "", groups=GROUPS, purpose=rec.get("purpose") or "",
        suggestions=suggestions, opt_in_checked=config.opt_in_default(), opt_in_wording=config.OPT_IN_WORDING,
        wording_version=config.wording_version(), purpose_max=PURPOSE_MAX,
        name_max=NAME_MAX, job_title_max=JOB_TITLE_MAX, org_max=ORG_NAME_MAX,
        search_min=config.COMPANY_SEARCH_MIN_CHARS,
    )


def _renewal_finish_page(rec: dict):
    """The three renewal questions, for a confirmed address. Only this person, who opened the emailed link, is
    told whether a grant is on file."""
    grant, trouble = renewal.load_grant(rec.get("email"))
    if trouble:
        return render_template("request_access_unavailable.html", **_private(
            app_name="Renew access", trouble=True, app_description="Renew your JustData access.")), 503
    return render_template(
        "request_access_renew_finish.html", **_private(), app_name="Renew your access",
        app_description="Ask NCRC to renew your JustData access.", email=rec.get("email") or "",
        on_file=renewal.finish_context(grant, store_mod.utcnow()) if grant else None,
        text_max=renewal.USED_FOR_MAX, now_at_max=renewal.NOW_AT_MAX)


def _renewal_finish_submit(store, token_hash: str, rec: dict, data: dict):
    rid = store_mod.short_id(token_hash)
    grant, trouble = renewal.load_grant(rec.get("email"))
    if trouble:
        return bad(SERVER_TROUBLE, "", 503)
    if grant is None:
        return bad("There is no access on file to renew. Request access instead.", "")
    answers, problem = renewal.parse_answers(data)
    if problem:
        return bad(*problem)
    now = store_mod.utcnow()
    try:
        outcome, confirmed = store.confirm(token_hash, renewal.confirm_fields(rec, grant, answers), now)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request %s: confirm failed (%s)", rid, type(e).__name__)
        return bad(SERVER_TROUBLE, "", 503)
    if outcome != "ok":
        return jsonify(UNAVAILABLE), 410
    _post_to_slack(store, token_hash, confirmed)
    logger.info("access request %s: renewal confirmed", rid)
    _cleanup_and_retry(store)
    return jsonify({"ok": True})


@access_request_bp.route(config.FINISH_PREFIX + "<token>/companies", methods=["POST"])
def company_search(token):
    data, err = json_request()
    if err:
        return err
    store, token_hash, rec = _pending(token)
    if store is None:
        return bad(SERVER_TROUBLE, "", 503)
    if rec is None:
        return jsonify(UNAVAILABLE), 410
    query = clean_text(data.get("q"), 100)
    if len(query) < config.COMPANY_SEARCH_MIN_CHARS:
        return jsonify({"ok": True, "companies": []})
    try:
        if not store.take("company_search", token_hash, "all", config.COMPANY_SEARCHES_PER_TOKEN, keep_days=8):
            return bad("You have used all your searches. Type your organization's name instead.", "", 429)
        if not store.take("search_ip", config.network_key(contact.client_ip()), store_mod.window_key(3600),
                          config.COMPANY_SEARCHES_PER_IP_HOURLY):
            return bad("Too many searches from your network. Type your organization's name instead.", "", 429)
        if not store.take("search_site", "all", store_mod.window_key(86400), config.COMPANY_SEARCHES_SITE_DAILY):
            return bad("Search is busy today. Type your organization's name instead.", "", 429)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request %s: search count unreadable (%s)", store_mod.short_id(token_hash),
                       type(e).__name__)
        return bad(SERVER_TROUBLE, "", 503)
    found = call_matching("suggest_by_name", [], query, config.COMPANY_RESULTS) or []
    return jsonify({"ok": True, "companies": [_company_dict(c) for c in found][:config.COMPANY_RESULTS]})


@access_request_bp.route(config.FINISH_PREFIX + "<token>", methods=["POST"])
def finish_submit(token):
    data, err = json_request()
    if err:
        return err
    store, token_hash, rec = _pending(token)
    if store is None:
        return bad(SERVER_TROUBLE, "", 503)
    if rec is None:
        return jsonify(UNAVAILABLE), 410
    rid = store_mod.short_id(token_hash)
    try:
        if not store.take("finish_submit", token_hash, "all", config.FINISH_SUBMITS_PER_TOKEN, keep_days=8):
            return bad("Too many tries with this link. Request access again.", "", 429)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request %s: submit count unreadable (%s)", rid, type(e).__name__)
        return bad(SERVER_TROUBLE, "", 503)

    if rec.get("kind") == renewal.KIND:
        return _renewal_finish_submit(store, token_hash, rec, data)
    if data.get("wording_version") != config.wording_version():
        return bad("This page is out of date. Reload it and try again.", "wording", 409)
    name = clean_text(data.get("name"), NAME_MAX)
    job_title = clean_text(data.get("job_title"), JOB_TITLE_MAX)
    group = _group(data.get("group"))
    purpose = clean_text(data.get("purpose"), PURPOSE_MAX)
    if not name:
        return bad("Enter your name.", "name")
    org_in = data.get("organization") if isinstance(data.get("organization"), dict) else {}
    if org_in.get("kind") == "matched":
        company_id = clean_text(org_in.get("company_id"), COMPANY_ID_MAX)
        company = call_matching("get_company", None, company_id) if company_id else None
        if company is None:
            return bad("Choose an organization from the list, or type its name.", "organization")
        c = _company_dict(company)   # only what matching returns; nothing the browser sent is used
        organization = {"kind": "matched", "company_id": c["id"], "name": c["name"],
                        "city": c["city"], "state": c["state"]}
    else:
        typed = clean_text(org_in.get("name"), ORG_NAME_MAX)
        if not typed:
            return bad("Choose your organization or type its name.", "organization")
        organization = {"kind": "new", "company_id": "", "name": typed, "city": "", "state": ""}

    now = store_mod.utcnow()
    opt_in = {"value": data.get("opt_in") is True, "default_checked": config.opt_in_default(),
              "wording": config.OPT_IN_WORDING, "wording_version": config.wording_version(), "at": now}
    try:
        outcome, confirmed = store.confirm(token_hash, {
            "name": name, "job_title": job_title, "group": group, "purpose": purpose,
            "organization": organization, "opt_in": opt_in}, now)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request %s: confirm failed (%s)", rid, type(e).__name__)
        return bad(SERVER_TROUBLE, "", 503)
    if outcome != "ok":
        return jsonify(UNAVAILABLE), 410

    _post_to_slack(store, token_hash, confirmed)
    logger.info("access request %s: confirmed", rid)
    _cleanup_and_retry(store)
    return jsonify({"ok": True})
