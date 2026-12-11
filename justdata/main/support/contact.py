"""Contact doors that funnel into #justdata-support (Jay, 2026-12-11).

  POST /support/contact   anyone, signed in or not: the public Contact page form
  POST /support/feedback  signed-in users: the Send feedback form

Each one emails the support channel's Slack address through the same Microsoft
Graph app as the chat notice (notify.send_message), so a message lands in the
channel as a labeled email post: "JustData feedback from <name>" or
"JustData contact from <name>". Slack does not send a reply in the thread back to
the user, so each post opens with a staff note saying so and ends with a
"Reply to <name>" link. That link opens a draft addressed to the user with the
channel address in Bcc (hidden from the user) and "Re:" plus the same subject, so
a staff member's reply email is logged in the channel too.

If the send to the channel fails, the message goes to SUPPORT_FALLBACK_EMAIL
instead, marked as not posted to Slack. Both routes are off (404) until
SUPPORT_CHANNEL_EMAIL and the Graph settings are real (support/config.py), and
until then the Contact page keeps its mailto form.

Spam: each route accepts only application/json (a cross-site form cannot send it),
caps message length, validates the email address, rejects submissions that fill
the hidden "website" field, and limits messages per signed-in user or, signed out,
per IP address. Emails cannot ping the channel.
"""
import html
import logging
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from flask import Blueprint, abort, jsonify, request

from justdata.main.support import config, notify

logger = logging.getLogger(__name__)

contact_bp = Blueprint("support_contact", __name__, url_prefix="/support")

PAGE_URL_MAX = 500
REF_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")

STAFF_NOTE = ('STAFF: This arrived by email. Replying in this Slack thread will NOT reach the user. '
              'To answer, use "{reply}" below. Your reply will be logged here.')


def contact_enabled() -> bool:
    """The contact doors are on: the channel's email address and Graph are both set up."""
    return bool(config.channel_email()) and notify.configured() is None


@contact_bp.before_request
def _feature_flag():
    if not contact_enabled():
        abort(404)


# ------------------------------------------------------------------ rate limit

class _Limiter:
    """Messages per key in a rolling window, kept in this instance's memory."""

    def __init__(self):
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_seconds: int) -> bool:
        now = time.time()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - window_seconds:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True

    def clear(self):
        with self._lock:
            self._hits.clear()


limiter = _Limiter()


def _client_ip() -> str:
    """The client address Cloud Run's front end appended (the last X-Forwarded-For entry)."""
    forwarded = [p.strip() for p in (request.headers.get("X-Forwarded-For") or "").split(",") if p.strip()]
    return forwarded[-1] if forwarded else (request.remote_addr or "unknown")


# ------------------------------------------------------------------ message

def clean_line(value, limit: int) -> str:
    """One line of plain text: control characters and runs of spaces collapsed."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", _CONTROL_RE.sub(" ", value)).strip()[:limit]


def _clean_page_url(raw) -> str:
    raw = clean_line(raw, PAGE_URL_MAX)
    return raw if raw.startswith(("http://", "https://")) else ""


def _sent_at(now=None) -> str:
    """Eastern time like "2026-12-11, 9:30 am ET" (fixed UTC-5 when no time zone data)."""
    now = now or datetime.now(timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        local = now.astimezone(ZoneInfo("America/New_York"))
    except Exception:
        local = now.astimezone(timezone(timedelta(hours=-5)))
    hour = local.hour % 12 or 12
    return f"{local:%Y-%m-%d}, {hour}:{local.minute:02d} {'am' if local.hour < 12 else 'pm'} ET"


def build_email(kind: str, *, name: str, email: str, message: str, organization: str = "",
                page: str = "", topic: str = "", reference: str = "", now=None):
    """(subject, html body) for one contact message. kind is "feedback" or "contact".
    Everything the user typed is escaped, and the reply link is built only from an
    address that passed valid_email."""
    label = "feedback" if kind == "feedback" else "contact"
    who = name or ("a signed-in user" if kind == "feedback" else "a visitor")
    subject = f"JustData {label} from {who}"
    reply_label = f"Reply to {name.split(' ')[0]}" if name else "Reply to the user"
    esc = html.escape

    lines = []
    if organization:
        lines.append(("Organization", organization))
    lines.append(("Reply to", email))
    if topic:
        lines.append(("Topic", topic))
    if reference:
        lines.append(("Reference", reference))
    if page:
        lines.append(("Page", page))
    lines.append(("Sent", _sent_at(now)))

    parts = [f"<p><strong>{esc(STAFF_NOTE.format(reply=reply_label))}</strong></p>"]
    parts.append("<p>" + "<br>".join(f"{esc(k)}: {esc(v)}" for k, v in lines) + "</p>")
    parts.append("<p>" + esc(message).replace("\r\n", "\n").replace("\n", "<br>") + "</p>")
    channel = config.channel_email()
    if email and channel:
        href = (f"mailto:{email}?bcc={quote(channel, safe='@')}"
                f"&subject={quote('Re: ' + subject, safe='')}")
        parts.append(f'<p><a href="{esc(href, quote=True)}">{esc(reply_label)}</a></p>')
    return subject, "".join(parts)


def deliver(subject: str, body: str) -> bool:
    """Email the channel, or the fallback addresses when that fails. False if both fail."""
    if notify.send_message([config.channel_email()], subject, body):
        return True
    fallback = config.fallback_emails()
    if fallback:
        logger.warning("support contact: channel email failed; sending to the fallback address")
        note = "<p><strong>This was NOT posted to Slack. The send to the channel failed.</strong></p>"
        return notify.send_message(fallback, "NOT POSTED TO SLACK: " + subject, note + body)
    return False


def _json_body():
    if not request.is_json:
        return None, (jsonify({"error": "Send JSON."}), 415)
    data = request.get_json(silent=True)
    return (data if isinstance(data, dict) else {}), None


def _message_text(data):
    text = data.get("message")
    if not isinstance(text, str) or not text.strip():
        return None, (jsonify({"error": "Type a message first."}), 400)
    text = text.strip()
    if len(text) > config.MAX_MESSAGE_CHARS:
        return None, (jsonify({"error": f"Messages can be up to {config.MAX_MESSAGE_CHARS:,} characters."}), 400)
    return text, None


def _send_or_502(subject, body):
    if deliver(subject, body):
        return jsonify({"ok": True})
    return jsonify({"error": "Your message didn't go through. Please try again in a minute."}), 502


# ------------------------------------------------------------------ routes

@contact_bp.route("/contact", methods=["POST"])
def contact_post():
    data, err = _json_body()
    if err:
        return err
    if clean_line(data.get("website"), 200):
        return jsonify({"ok": True})   # the hidden field is for bots; say nothing
    text, err = _message_text(data)
    if err:
        return err
    name = clean_line(data.get("name"), config.CONTACT_NAME_MAX)
    email = config.valid_email(data.get("email"))
    if not name:
        return jsonify({"error": "Enter your name."}), 400
    if not email:
        return jsonify({"error": "Enter a valid email address so we can reply."}), 400
    if not limiter.allow("ip:" + _client_ip(), config.CONTACT_RATE_LIMIT_PUBLIC,
                         config.CONTACT_RATE_WINDOW_SECONDS):
        return jsonify({"error": "You've sent several messages this hour. Please wait a bit and try again.",
                        "code": "rate_limited"}), 429
    topic = config.CONTACT_TOPICS.get(clean_line(data.get("topic"), 40), "")
    ref = clean_line(data.get("ref"), 64)
    subject, body = build_email("contact", name=name, email=email, message=text, topic=topic,
                                reference=ref if REF_RE.fullmatch(ref or "") else "")
    return _send_or_502(subject, body)


@contact_bp.route("/feedback", methods=["POST"])
def feedback_post():
    from justdata.main.auth import get_current_user
    user = get_current_user()
    if not user or not user.get("uid"):
        return jsonify({"error": "Sign in to send feedback.", "code": "auth_required"}), 401
    data, err = _json_body()
    if err:
        return err
    if clean_line(data.get("website"), 200):
        return jsonify({"ok": True})
    text, err = _message_text(data)
    if err:
        return err
    if not limiter.allow("uid:" + user["uid"], config.CONTACT_RATE_LIMIT_SIGNED_IN,
                         config.CONTACT_RATE_WINDOW_SECONDS):
        return jsonify({"error": "You've sent a lot of messages this hour. Please wait a bit and try again.",
                        "code": "rate_limited"}), 429
    email = config.valid_email(user.get("email"))
    name = clean_line(user.get("name"), config.CONTACT_NAME_MAX)
    organization = ""
    try:
        from justdata.main.support.store import get_store
        snap = get_store().db.collection("users").document(user["uid"]).get()
        organization = clean_line(((snap.to_dict() or {}) if snap.exists else {}).get("organization"), 120)
    except Exception as e:
        logger.info("support contact: organization not read (%s)", type(e).__name__)
    subject, body = build_email("feedback", name=name, email=email, message=text,
                                organization=organization, page=_clean_page_url(data.get("page_url")))
    return _send_or_502(subject, body)
