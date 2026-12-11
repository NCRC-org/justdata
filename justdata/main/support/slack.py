"""Slack for support chat: request signing, posting, and which events to forward.

One Web API method is called: chat.postMessage (bot scope chat:write). Staff
replies reach the user labeled "NCRC staff". No Slack profile is looked up, so
the app needs no users:read scope and no reinstall (Jay, 2026-12-10).
"""
import hashlib
import hmac
import logging
import re
import time
from typing import Callable, Optional

import requests

from justdata.main.support import config

logger = logging.getLogger(__name__)

API = "https://slack.com/api/"
HTTP_TIMEOUT = 5          # seconds per Slack call
STAFF_NAME = "NCRC staff"

# Subtypes that are still a person's reply. Everything else (bot_message,
# message_changed, message_deleted, channel_join, ...) is skipped.
HUMAN_SUBTYPES = {"thread_broadcast"}   # "Also send to #channel" on a thread reply

# Tests replace this with a fake: (url, headers, json|data, timeout) -> response-like.
http_post: Callable = requests.post


class SlackError(Exception):
    pass


# ------------------------------------------------------------------ signing

def verify_signature(secret: str, timestamp: Optional[str], body: bytes,
                     signature: Optional[str], now: Optional[float] = None) -> bool:
    """Slack's v0 signing scheme. False for a missing secret or header, a
    timestamp more than five minutes from now, or a signature mismatch."""
    if not secret or not timestamp or not signature:
        return False
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs((now if now is not None else time.time()) - ts) > config.SLACK_MAX_AGE_SECONDS:
        return False
    base = b"v0:" + str(ts).encode() + b":" + body
    expected = "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """The signature Slack would send (used by tests)."""
    base = b"v0:" + timestamp.encode() + b":" + body
    return "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ text

def escape_mrkdwn(text: str) -> str:
    """Escape &, < and > so user text can't make Slack links or mentions
    (<!channel>, <@U...>)."""
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_LINK_RE = re.compile(r"<([^<>|]+)(?:\|([^<>]*))?>")


def slack_to_plain(text: str) -> str:
    """Staff reply text as plain text for the site: links become their label or
    URL, user mentions are dropped, channel names keep their #name."""
    def repl(m):
        target, label = m.group(1), m.group(2)
        if target.startswith("@"):
            return ""
        if target.startswith("#"):
            return f"#{label}" if label else ""
        if target.startswith("!"):
            return ""
        if label and label != target:
            return f"{label} ({target})"
        return target
    out = _LINK_RE.sub(repl, text or "")
    out = out.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return re.sub(r"[ \t]{2,}", " ", out).strip()


# ------------------------------------------------------------------ Web API

def _call(method: str, payload: dict, timeout: float = HTTP_TIMEOUT) -> dict:
    token = config.slack_bot_token()
    if not token:
        raise SlackError("SLACK_BOT_TOKEN is not set")
    resp = http_post(API + method, headers={"Authorization": f"Bearer {token}",
                                            "Content-Type": "application/json; charset=utf-8"},
                     json=payload, timeout=timeout)
    try:
        data = resp.json()
    except Exception as e:
        raise SlackError(f"{method}: unreadable response") from e
    if not data.get("ok"):
        raise SlackError(f"{method}: {data.get('error', 'unknown error')}")
    return data


_NAME_CACHE: dict = {}          # Slack user ID -> (first name or None, expires at)
NAME_CACHE_SECONDS = 3600       # a found name is reused for an hour
NAME_MISS_SECONDS = 300         # a failed lookup (for example scope not granted yet) is not retried for 5 minutes


def user_first_name(user_id) -> Optional[str]:
    """The first name of a Slack user, from users.info (needs the users:read scope), or None.

    None means "use the fallback": the scope is not granted yet, Slack failed, the user is a bot, or the profile has no
    name. It never raises, so a failed lookup can never block a staff reply from reaching the user."""
    uid = (user_id or "").strip()
    if not uid:
        return None
    now = time.time()
    hit = _NAME_CACHE.get(uid)
    if hit and hit[1] > now:
        return hit[0]
    name = None
    try:
        token = config.slack_bot_token()
        if token:
            resp = http_post(API + "users.info", headers={"Authorization": f"Bearer {token}"},
                             data={"user": uid}, timeout=HTTP_TIMEOUT)
            data = resp.json()
            if data.get("ok") and not (data.get("user") or {}).get("is_bot"):
                user = data["user"]
                profile = user.get("profile") or {}
                full = (profile.get("display_name") or profile.get("real_name") or user.get("real_name") or "").strip()
                first = full.split()[0] if full else ""
                name = first[:30] if first and not first.startswith("@") else None
            else:
                logger.info("support chat: users.info for a staff reply failed: %s", data.get("error", "unknown"))
    except Exception:
        logger.info("support chat: users.info for a staff reply failed")
    _NAME_CACHE[uid] = (name, now + (NAME_CACHE_SECONDS if name else NAME_MISS_SECONDS))
    return name


def post_message(text: str, thread_ts: Optional[str] = None) -> str:
    """Post to the support channel. Returns the new message's ts."""
    payload = {"channel": config.slack_channel(), "text": text,
               "unfurl_links": False, "unfurl_media": False}
    if thread_ts:
        payload["thread_ts"] = thread_ts
    return _call("chat.postMessage", payload)["ts"]


def thread_header(*, name: str, organization: str, email: str, user_type: str,
                  page_url: str, env: str, text: str) -> str:
    """The first message of a conversation's thread."""
    lines = [
        f"*New JustData support question* ({escape_mrkdwn(env)})",
        f"*Name:* {escape_mrkdwn(name) or 'not given'}",
        f"*Organization:* {escape_mrkdwn(organization) or 'not given'}",
        f"*Email:* {escape_mrkdwn(email) or 'not given'}",
        f"*User type:* {escape_mrkdwn(user_type) or 'unknown'}",
        f"*Page:* {escape_mrkdwn(page_url) or 'unknown'}",
        "",
        quote(text),
        "",
        "*STAFF:* This is a live chat. Reply in this thread and your reply goes straight to the user's chat window. Start a reply with // to keep it internal.",
    ]
    return "\n".join(lines)


def quote(text: str) -> str:
    return "\n".join("> " + line for line in escape_mrkdwn(text).split("\n"))


# ------------------------------------------------------------------ events

def forwardable_reply(event: dict, channel: str) -> Optional[str]:
    """None when the event is a person's thread reply in the support channel
    that should reach the user; otherwise a short reason it is skipped."""
    if not isinstance(event, dict) or event.get("type") != "message":
        return "not a message"
    if event.get("channel") != channel:
        return "other channel"
    if event.get("bot_id") or event.get("bot_profile") or event.get("app_id"):
        return "bot"
    subtype = event.get("subtype")
    if subtype and subtype not in HUMAN_SUBTYPES:
        return f"subtype {subtype}"
    if not event.get("user"):
        return "no user"
    thread_ts, ts = event.get("thread_ts"), event.get("ts")
    if not thread_ts or not ts or thread_ts == ts:
        return "not a thread reply"
    text = (event.get("text") or "").strip()
    if not text:
        return "empty"
    if text.startswith("//"):
        return "internal note"
    return None
