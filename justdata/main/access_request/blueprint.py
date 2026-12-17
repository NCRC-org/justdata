"""The public access request flow.

  GET  /request-access                       the form, server-rendered
  POST /request-access                       JSON only: same-origin, honeypot, Turnstile, limits. Always "Check your email".
  GET  /request-access/finish/<token>        the private page the emailed link opens. Opening it changes nothing.
  POST /request-access/finish/<token>/companies   company name search for a valid pending token
  POST /request-access/finish/<token>        confirm: validate, re-read the company, confirm in a transaction, post to Slack

Every route answers only when config.enabled(). The finish routes send Cache-Control: no-store,
Referrer-Policy: no-referrer and noindex, and the finish page loads no analytics, because its address
holds a token. Nothing logged here holds an email address or a token: records are named by the first
8 characters of the token's hash.
"""
import logging
import secrets
from urllib.parse import urlparse

from flask import Blueprint, abort, jsonify, make_response, render_template, request

from justdata.main.access_request import config, mailer, slack_post, store as store_mod, turnstile
from justdata.main.support import config as support_config, contact

logger = logging.getLogger(__name__)

access_request_bp = Blueprint("access_request", __name__)

NAME_MAX = 100
JOB_TITLE_MAX = 120
ORG_NAME_MAX = 150
PURPOSE_MAX = 600
COMPANY_ID_MAX = 64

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
SERVER_TROUBLE = "Something went wrong on our end. Please try again in a few minutes."


def _matching():
    """The matching module, or None when it cannot be loaded."""
    try:
        from justdata.main.access_request import matching
        return matching
    except Exception as e:   # noqa: BLE001
        logger.warning("access request: matching unavailable (%s)", type(e).__name__)
        return None


def _call(name, default, *args):
    """Call a matching function. It returns `default` when matching cannot be used or raises."""
    mod = _matching()
    if mod is None:
        return default
    try:
        return getattr(mod, name)(*args)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request: matching.%s failed (%s)", name, type(e).__name__)
        return default


def _company_dict(c) -> dict:
    return {"id": str(getattr(c, "id", "") or ""), "name": str(getattr(c, "name", "") or ""),
            "city": str(getattr(c, "city", "") or ""), "state": str(getattr(c, "state", "") or "")}


# ------------------------------------------------------------------ gate and headers

@access_request_bp.before_request
def _only_when_ready():
    if not config.enabled():
        abort(404)


@access_request_bp.after_request
def _private_headers(resp):
    if request.path.startswith(config.FINISH_PREFIX):
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    elif request.method == "POST":
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------------------------------------------------ helpers

def _same_origin() -> bool:
    """The Origin (or, without one, the Referer) names this site. A request with neither is refused."""
    source = request.headers.get("Origin") or request.headers.get("Referer") or ""
    if not source:
        return False
    try:
        return urlparse(source).netloc == request.host
    except ValueError:
        return False


def _json():
    """(data, error response). JSON only, from this site."""
    if not request.is_json:
        return None, (jsonify({"ok": False, "error": "Send JSON."}), 415)
    if not _same_origin():
        return None, (jsonify({"ok": False, "error": "This request did not come from the JustData site."}), 403)
    data = request.get_json(silent=True)
    return (data if isinstance(data, dict) else {}), None


def _store():
    try:
        return store_mod.get_store()
    except Exception as e:   # noqa: BLE001
        logger.warning("access request: storage unavailable (%s)", type(e).__name__)
        return None


def _bad(message: str, field: str = "", status: int = 400):
    return jsonify({"ok": False, "error": message, "field": field}), status


def _private(**context):
    """Context for a page whose address holds a token: no chat, feedback form, tours or early access note.
    base_app.html reads private_page; the two overrides cover the header partial's own checks."""
    return {"private_page": True, "early_access_enabled": lambda: False, "support_chat_enabled": False, **context}


def _plain_unavailable():
    return render_template("request_access_unavailable.html", **_private(
        app_name="Request access", app_description="This access link is no longer valid.")), 404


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
    data, err = _json()
    if err:
        return err
    # A filled honeypot gets the normal answer and nothing else happens.
    if contact.clean_line(data.get("website"), 200):
        return jsonify(CHECK_EMAIL)
    name = contact.clean_line(data.get("name"), NAME_MAX)
    email = support_config.valid_email(contact.clean_line(data.get("email"), 254)).lower()
    group = data.get("group") if data.get("group") in GROUPS else ""
    purpose = contact.clean_line(data.get("purpose"), PURPOSE_MAX)
    if not name:
        return _bad("Enter your name.", "name")
    if not email:
        return _bad("Enter a full email address, like name@example.org.", "email")
    ip = contact._client_ip()
    if not turnstile.verify(data.get("turnstile"), ip):
        return _bad("We could not run the robot check. Reload the page and try again.", "turnstile")

    store = _store()
    if store is None:
        return _bad(SERVER_TROUBLE, "", 503)
    try:
        hour = store_mod.window_key(3600)
        if not store.take("ip", ip, hour, config.ip_hourly()):
            return _bad("Too many requests from your network. Please try again later.", "", 429)
        if not store.take("site", "all", hour, config.site_hourly()):
            return _bad("We are getting a lot of requests right now. Please try again later.", "", 429)
        day = store_mod.window_key(86400)
        if not store.take("email", email, day, config.email_daily()):
            return jsonify(CHECK_EMAIL)   # the same answer; no email goes out
    except Exception as e:   # noqa: BLE001 - counters unreadable: refuse to send
        logger.warning("access request: limits unreadable (%s)", type(e).__name__)
        return _bad(SERVER_TROUBLE, "", 503)

    token = secrets.token_urlsafe(32)
    token_hash = store_mod.hash_token(token)
    rid = store_mod.short_id(token_hash)
    personal = bool(_call("is_personal_email", False, email))
    try:
        store.create_pending(token_hash, {
            "name": name, "email": email, "group": group, "purpose": purpose, "personal_email": personal})
    except Exception as e:   # noqa: BLE001
        logger.warning("access request %s: could not save (%s)", rid, type(e).__name__)
        _release_email(store, email, day)
        return _bad(SERVER_TROUBLE, "", 503)
    if not mailer.send_confirmation(email, token, rid):
        _release_email(store, email, day)   # the person can try again
    try:
        store.purge_expired()
    except Exception as e:   # noqa: BLE001 - cleanup is best effort
        logger.info("access request: cleanup skipped (%s)", type(e).__name__)
    return jsonify(CHECK_EMAIL)


def _release_email(store, email, day):
    try:
        store.release("email", email, day)
    except Exception as e:   # noqa: BLE001
        logger.info("access request: could not release a count (%s)", type(e).__name__)


# ------------------------------------------------------------------ the private finish page

def _pending(token: str):
    """(store, token hash, record), the record None unless the link is unknown-free, pending and unexpired.
    The store is None when storage is down."""
    store = _store()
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
    personal = bool(rec.get("personal_email"))
    suggestions = [] if personal else [_company_dict(c) for c in
                                      (_call("suggest_by_email", [], rec.get("email"), config.COMPANY_RESULTS) or [])
                                      ][:config.COMPANY_RESULTS]
    return render_template(
        "request_access_finish.html",
        **_private(),
        app_name="Finish your request",
        app_description="Finish your JustData access request.",
        name=rec.get("name") or "", email=rec.get("email") or "", personal=personal,
        suggestions=suggestions, opt_in_checked=config.opt_in_default(), opt_in_wording=config.OPT_IN_WORDING,
        name_max=NAME_MAX, job_title_max=JOB_TITLE_MAX, org_max=ORG_NAME_MAX,
        search_min=config.COMPANY_SEARCH_MIN_CHARS,
    )


@access_request_bp.route(config.FINISH_PREFIX + "<token>/companies", methods=["POST"])
def company_search(token):
    data, err = _json()
    if err:
        return err
    store, token_hash, rec = _pending(token)
    if store is None:
        return _bad(SERVER_TROUBLE, "", 503)
    if rec is None:
        return jsonify(UNAVAILABLE), 410
    query = contact.clean_line(data.get("q"), 100)
    if len(query) < config.COMPANY_SEARCH_MIN_CHARS:
        return jsonify({"ok": True, "companies": []})
    try:
        if not store.take("company_search", token_hash, "all", config.COMPANY_SEARCHES_PER_TOKEN, keep_days=8):
            return _bad("You have used all your searches. Type your organization's name instead.", "", 429)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request %s: search count unreadable (%s)", store_mod.short_id(token_hash),
                       type(e).__name__)
        return _bad(SERVER_TROUBLE, "", 503)
    found = _call("suggest_by_name", [], query, config.COMPANY_RESULTS) or []
    return jsonify({"ok": True, "companies": [_company_dict(c) for c in found][:config.COMPANY_RESULTS]})


@access_request_bp.route(config.FINISH_PREFIX + "<token>", methods=["POST"])
def finish_submit(token):
    data, err = _json()
    if err:
        return err
    store, token_hash, rec = _pending(token)
    if store is None:
        return _bad(SERVER_TROUBLE, "", 503)
    if rec is None:
        return jsonify(UNAVAILABLE), 410
    rid = store_mod.short_id(token_hash)

    name = contact.clean_line(data.get("name"), NAME_MAX)
    job_title = contact.clean_line(data.get("job_title"), JOB_TITLE_MAX)
    if not name:
        return _bad("Enter your name.", "name")
    org_in = data.get("organization") if isinstance(data.get("organization"), dict) else {}
    if org_in.get("kind") == "matched":
        company_id = contact.clean_line(org_in.get("company_id"), COMPANY_ID_MAX)
        company = _call("get_company", None, company_id) if company_id else None
        if company is None:
            return _bad("Choose an organization from the list, or type its name.", "organization")
        c = _company_dict(company)   # only what matching returns; nothing the browser sent is used
        organization = {"kind": "matched", "company_id": c["id"], "name": c["name"],
                        "city": c["city"], "state": c["state"]}
    else:
        typed = contact.clean_line(org_in.get("name"), ORG_NAME_MAX)
        if not typed:
            return _bad("Choose your organization or type its name.", "organization")
        organization = {"kind": "new", "company_id": "", "name": typed, "city": "", "state": ""}

    now = store_mod.utcnow()
    opt_in = {"value": data.get("opt_in") is True, "default_checked": config.opt_in_default(),
              "wording": config.OPT_IN_WORDING, "at": now}
    try:
        outcome, confirmed = store.confirm(token_hash, {
            "name": name, "job_title": job_title, "organization": organization, "opt_in": opt_in}, now)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request %s: confirm failed (%s)", rid, type(e).__name__)
        return _bad(SERVER_TROUBLE, "", 503)
    if outcome != "ok":
        return jsonify(UNAVAILABLE), 410

    facts = _call("staff_facts", {}, confirmed.get("email"), organization["company_id"] or None) or {}
    subject, body = slack_post.build(confirmed, facts, GROUPS)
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
    else:
        logger.error("access request %s: confirmed but NOT posted to Slack; slack_posted_at left empty", rid)
    logger.info("access request %s: confirmed", rid)
    return jsonify({"ok": True})
