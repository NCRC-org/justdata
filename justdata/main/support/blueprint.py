"""Support chat routes (Jay, 2026-12-10).

  GET  /support/chat          the signed-in user's current conversation (JSON)
  POST /support/chat          send a message; posts to #justdata-support in Slack
  POST /support/slack/events  Slack Events API; staff thread replies come back here

Each part turns on when its real credentials are present (support/config.py):
/support/slack/events once SLACK_SIGNING_SECRET is real, so Slack's
url_verification check passes as soon as that secret is loaded; the widget and
/support/chat once SLACK_BOT_TOKEN is real too. Until then they return 404. The two /support/chat routes need a signed-in user (401 JSON
otherwise). /support/slack/events has no session: Slack's request signature is
its authentication. /support/ is listed in EXEMPT_PATHS in main/app.py so the
staff-only gate doesn't stop signed-in non-staff users from asking for help.

Cross-site request forgery: POST /support/chat accepts only application/json,
which a cross-site form can't send without a CORS preflight this app never
grants, and the session cookie is SameSite=Lax.
"""
import json
import logging
import threading
from datetime import timedelta

from flask import Blueprint, abort, jsonify, request

from justdata.main.support import config, notify, slack
from justdata.main.support.store import StoreUnavailable, aware, get_store, utcnow
from justdata.shared.core.environment import SITE_URLS

logger = logging.getLogger(__name__)

support_bp = Blueprint("support", __name__, url_prefix="/support")

PAGE_URL_MAX = 500


def run_in_background(fn, *args):
    """Notice emails run after the Slack ack. Tests replace this to run inline.
    justdata-testing runs with --no-cpu-throttling, so the thread keeps CPU."""
    threading.Thread(target=fn, args=args, daemon=True).start()


@support_bp.before_request
def _feature_flag():
    on = config.events_enabled() if request.endpoint == "support.slack_events" else config.chat_enabled()
    if not on:
        abort(404)


def _current_user():
    from justdata.main.auth import get_current_user
    return get_current_user()


def _iso(dt):
    dt = aware(dt)
    return dt.isoformat() if dt else None


def _public_messages(msgs):
    """What the widget shows: sender, name, text, time. Nothing else."""
    return [{"sender": m.get("sender"), "name": m.get("name") or "",
             "text": m.get("text") or "", "at": _iso(m.get("at"))} for m in msgs]


def _store_or_503():
    try:
        return get_store(), None
    except StoreUnavailable:
        logger.warning("support chat: Firestore unavailable")
        return None, (jsonify({"error": "Chat is unavailable right now. Please try again later."}), 503)


@support_bp.route("/chat", methods=["GET"])
def chat_get():
    user = _current_user()
    if not user or not user.get("uid"):
        return jsonify({"error": "Sign in to use chat.", "code": "auth_required"}), 401
    store, err = _store_or_503()
    if err:
        return err
    conv = store.latest_conversation(user["uid"])
    if conv and request.args.get("v") == "1":      # the widget adds ?v=1 only while the tab is visible: the user is here
        store.mark_seen(conv)
    msgs = store.messages(conv["id"]) if conv else []
    return jsonify({
        "messages": _public_messages(msgs),
        "max_length": config.MAX_MESSAGE_CHARS,
    })


def _clean_page_url(raw):
    if not isinstance(raw, str):
        return ""
    raw = raw.strip()[:PAGE_URL_MAX]
    return config.strip_private_path(raw) if raw.startswith(("http://", "https://")) else ""


def _user_profile(store, uid):
    """Organization from the users record, if there is one."""
    try:
        snap = store.db.collection("users").document(uid).get()
        return (snap.to_dict() or {}) if snap.exists else {}
    except Exception as e:
        logger.info("support chat: users record not read (%s)", type(e).__name__)
        return {}


@support_bp.route("/chat", methods=["POST"])
def chat_post():
    user = _current_user()
    if not user or not user.get("uid"):
        return jsonify({"error": "Sign in to use chat.", "code": "auth_required"}), 401
    if not request.is_json:
        return jsonify({"error": "Send JSON."}), 415
    data = request.get_json(silent=True) or {}
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "Type a message first."}), 400
    text = text.strip()
    if len(text) > config.MAX_MESSAGE_CHARS:
        return jsonify({"error": f"Messages can be up to {config.MAX_MESSAGE_CHARS:,} characters."}), 400

    store, err = _store_or_503()
    if err:
        return err
    uid = user["uid"]
    since = utcnow() - timedelta(seconds=config.RATE_LIMIT_WINDOW_SECONDS)
    if store.user_messages_since(uid, since) >= config.RATE_LIMIT_MESSAGES:
        return jsonify({"error": "You've sent a lot of messages this hour. Please wait a bit and try again.",
                        "code": "rate_limited"}), 429

    from justdata.main.auth import get_user_type
    name = (user.get("name") or "").strip() or (user.get("email") or "").split("@")[0]
    conv = store.current_conversation(uid, config.CONVERSATION_IDLE_DAYS)
    try:
        if conv:
            slack.post_message(slack.quote(text), thread_ts=conv["slack_thread_ts"])
            conv_id = conv["id"]
        else:
            profile = _user_profile(store, uid)
            page_url = _clean_page_url(data.get("page_url"))
            user_type = get_user_type()
            organization = (profile.get("organization") or "").strip()
            header = slack.thread_header(
                name=name, organization=organization, email=user.get("email") or "",
                user_type=user_type, page_url=page_url, env=config.environment(), text=text)
            thread_ts = slack.post_message(header)
            conv_id = store.create_conversation({
                "uid": uid, "user_email": user.get("email") or "", "user_name": name,
                "organization": organization, "user_type": user_type, "page_url": page_url,
                "slack_channel": config.slack_channel(), "slack_thread_ts": thread_ts,
                "env": config.environment(),
            })
    except slack.SlackError as e:
        logger.warning("support chat: Slack post failed (%s)", e)
        return jsonify({"error": "Your message didn't go through. Please try again in a minute."}), 502

    store.add_user_message(conv_id, name, text)
    store.touch(conv_id, last_seen_at=utcnow())    # sending a message means the user is here
    return jsonify({"ok": True, "messages": _public_messages(store.messages(conv_id))})


# ------------------------------------------------------------------ Slack

def _site_link(store):
    """The site the conversation is on, which is not always the one Slack sent the reply to."""
    return SITE_URLS.get(store.env) or config.site_url() or request.host_url


@support_bp.route("/slack/events", methods=["POST"])
def slack_events():
    body = request.get_data(cache=True)
    secret = config.slack_signing_secret()
    if not secret:
        logger.warning("support chat: SLACK_SIGNING_SECRET is not set; event refused")
        return jsonify({"error": "not configured"}), 503
    if not slack.verify_signature(secret, request.headers.get("X-Slack-Request-Timestamp"),
                                  body, request.headers.get("X-Slack-Signature")):
        return jsonify({"error": "bad signature"}), 401
    try:
        payload = json.loads(body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return jsonify({"error": "bad body"}), 400

    if payload.get("type") == "url_verification":
        return jsonify({"challenge": payload.get("challenge", "")})
    if payload.get("type") != "event_callback":
        return "", 200

    event = payload.get("event") or {}
    reason = slack.forwardable_reply(event, config.slack_channel())
    if reason:
        logger.debug("support chat: event skipped (%s)", reason)
        return "", 200

    try:
        store = get_store()
    except StoreUnavailable:
        return jsonify({"error": "storage unavailable"}), 503   # Slack retries
    store, conv = store.locate_thread(event["thread_ts"])
    if not conv:
        return "", 200   # a thread the site didn't start

    text = slack.slack_to_plain(event.get("text") or "")
    if not text:
        return "", 200
    stored = store.add_staff_message(conv["id"], event["ts"], config.staff_label(event.get("user"), slack.user_first_name(event.get("user"))), text)
    if stored is None:
        logger.info("support chat: repeated delivery ignored")
        return "", 200

    run_in_background(notify.notify_staff_reply, store, conv, _site_link(store))
    return "", 200
