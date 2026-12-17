"""Notice email when NCRC staff reply in a support conversation.

Microsoft Graph app-only (client credentials), sending through a shared mailbox:
POST /users/{SUPPORT_MAILBOX}/sendMail. It reuses NCRC's existing
research-notifications Entra app, which is scoped by RBAC to the shared mailbox
research-notifications@ncrc.org (Send-As on research@ncrc.org). Same auth flow
as ncrc-vm-services email_service/research_mail.py: a client assertion JWT
signed with the app's private key, the certificate thumbprint in the header
(x5t), against /{tenant}/oauth2/v2.0/token with scope
https://graph.microsoft.com/.default. The JWT is signed with google-auth (already
a dependency), so msal isn't added. A client secret works as a fallback when no
certificate is set.

The email says staff replied and links back to the site. It never includes the
reply text. Off until the Graph settings hold real values (config.py); empty or
placeholder values log a line naming the missing settings and send nothing. At most one
notice per absence: none while the user is on the page, one until they look again (SupportStore.claim_notice).

Separate from, and never shares code with, the codebot VM's MS365 refresh-token flow.
"""
import base64
import logging
import threading
import time
import uuid
from typing import Callable, Optional

import requests

from justdata.main.support import config

logger = logging.getLogger(__name__)

TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
SEND_URL = "https://graph.microsoft.com/v1.0/users/{mailbox}/sendMail"
SCOPE = "https://graph.microsoft.com/.default"
HTTP_TIMEOUT = 10

SUBJECT = "NCRC staff replied to your JustData question"

# Tests replace this with a fake.
http_post: Callable = requests.post

_token = {"value": None, "expires": 0.0}
_token_lock = threading.Lock()


def clear_token_cache() -> None:
    with _token_lock:
        _token["value"], _token["expires"] = None, 0.0


def configured() -> Optional[str]:
    """None when email can be sent, otherwise why not (for the log line).
    Names of missing settings are logged, never their values."""
    s = config.graph_settings()
    missing = [name for name, key in (("GRAPH_TENANT_ID", "tenant_id"), ("GRAPH_CLIENT_ID", "client_id"))
               if not s[key]]
    has_cert = s["cert_thumbprint"] and s["private_key"]
    if not has_cert and not s["client_secret"]:
        missing.append("GRAPH_CERT_THUMBPRINT and GRAPH_PRIVATE_KEY (or GRAPH_CLIENT_SECRET)")
    if missing:
        return "missing Graph setting(s): " + ", ".join(missing)
    return None


def _x5t(thumbprint_hex: str) -> str:
    """The certificate's SHA-1 thumbprint (hex, as Entra shows it) as base64url."""
    raw = bytes.fromhex(thumbprint_hex.replace(":", "").replace(" ", ""))
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def client_assertion(tenant_id: str, client_id: str, thumbprint: str, private_key_pem: str,
                     now: Optional[float] = None) -> str:
    """Signed JWT for the certificate client-credentials grant (RS256, x5t header)."""
    from google.auth import crypt, jwt
    now = int(now if now is not None else time.time())
    signer = crypt.RSASigner.from_string(private_key_pem)
    payload = {
        "aud": TOKEN_URL.format(tenant=tenant_id),
        "iss": client_id, "sub": client_id,
        "jti": str(uuid.uuid4()),
        "nbf": now, "iat": now, "exp": now + 600,
    }
    token = jwt.encode(signer, payload, header={"alg": "RS256", "x5t": _x5t(thumbprint)}, key_id=None)
    return token.decode("ascii") if isinstance(token, bytes) else token


def _token_request(s: dict) -> dict:
    form = {"client_id": s["client_id"], "scope": SCOPE, "grant_type": "client_credentials"}
    if s["cert_thumbprint"] and s["private_key"]:
        form["client_assertion_type"] = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
        form["client_assertion"] = client_assertion(
            s["tenant_id"], s["client_id"], s["cert_thumbprint"], s["private_key"])
    else:
        form["client_secret"] = s["client_secret"]
    return form


def _access_token(s: dict) -> str:
    with _token_lock:
        if _token["value"] and time.time() < _token["expires"] - 60:
            return _token["value"]
    resp = http_post(TOKEN_URL.format(tenant=s["tenant_id"]), data=_token_request(s),
                     timeout=HTTP_TIMEOUT)
    data = resp.json()
    token = data.get("access_token")
    if not token:
        raise RuntimeError(f"Graph token request failed: {data.get('error', resp.status_code)}")
    with _token_lock:
        _token["value"] = token
        _token["expires"] = time.time() + int(data.get("expires_in", 3600))
    return token


def body_text(site_link: str) -> str:
    return (
        "Hello,\n\n"
        "NCRC staff replied to the question you sent through the JustData chat.\n\n"
        f"To read the reply, sign in to JustData and open the chat window:\n{site_link}\n\n"
        "This is an automated notice. Replies to this email are not monitored.\n\n"
        "National Community Reinvestment Coalition"
    )


def _message(to_address: str, site_link: str, from_address: str = "") -> dict:
    message = {
        "subject": SUBJECT,
        "body": {"contentType": "Text", "content": body_text(site_link)},
        "toRecipients": [{"emailAddress": {"address": to_address}}],
    }
    if from_address:   # Send-As, e.g. research@ncrc.org through research-notifications@
        message["from"] = {"emailAddress": {"address": from_address}}
    return message


def send_notice(to_address: str, site_link: str) -> bool:
    """Send the notice. True when Graph accepted it. Never raises."""
    why_not = configured()
    if why_not:
        logger.info("support chat: notice email skipped (%s)", why_not)
        return False
    if not to_address:
        logger.info("support chat: notice email skipped (no address on the conversation)")
        return False
    s = config.graph_settings()
    try:
        token = _access_token(s)
        resp = http_post(SEND_URL.format(mailbox=s["mailbox"]), headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        }, json={"message": _message(to_address, site_link, s.get("from_address")),
                 "saveToSentItems": False}, timeout=HTTP_TIMEOUT)
        if resp.status_code != 202:
            logger.warning("support chat: Graph sendMail returned %s", resp.status_code)
            return False
        logger.info("support chat: notice email sent")
        return True
    except Exception as e:
        logger.warning("support chat: notice email failed (%s)", type(e).__name__)
        return False


def notify_staff_reply(store, conv: dict, site_link: str) -> bool:
    """Notice for one conversation, only when the user is away and has not already been emailed. True if one went out."""
    why_not = configured()
    if why_not:
        logger.info("support chat: notice email skipped (%s)", why_not)
        return False
    ok, reason = store.claim_notice(conv["id"], config.PRESENCE_SECONDS, config.NOTICE_REPEAT_SECONDS)
    if not ok:
        logger.info("support chat: notice email skipped (%s)", reason)
        return False
    return send_notice(conv.get("user_email") or "", site_link)


SENT, FAILED, UNKNOWN = "sent", "failed", "unknown"


def _failed_before_sending(exc: Exception) -> bool:
    """True when a request exception means the message was never written to Graph: the connection could not
    be made. A read timeout or a dropped connection after the request went out is NOT this case."""
    import requests as _requests
    if isinstance(exc, _requests.exceptions.ConnectTimeout):
        return True
    if isinstance(exc, _requests.exceptions.ConnectionError):
        text = f"{type(exc).__name__} {exc} {repr(exc)}"
        return any(m in text for m in ("NewConnectionError", "Failed to establish", "NameResolution",
                                       "Name or service", "getaddrinfo", "Max retries exceeded"))
    return False


def send_message(to_addresses, subject: str, body: str, content_type: str = "HTML",
                 source: str = "support contact") -> bool:
    """Send one email to the given addresses through the same Graph app as the notice.
    True when Graph accepted it. Never raises. Used by the contact doors
    (main/support/contact.py), which email the support channel's Slack address, and by
    DataExplorer's "report is ready" email (apps/dataexplorer/report_email.py), as plain
    text. `source` labels the log lines. See send_message_result for callers that must tell
    "did not send" from "may have sent"."""
    return send_message_result(to_addresses, subject, body, content_type, source) == SENT


def send_message_result(to_addresses, subject: str, body: str, content_type: str = "HTML",
                        source: str = "support contact") -> str:
    """Like send_message, but returns one of:
      "sent"    Graph accepted the message (HTTP 202).
      "failed"  definitely not sent: not configured, no token, the connection could not be made, or Graph
                refused it (4xx, 429, 503).
      "unknown" the request may have reached Graph: a read timeout or dropped connection after it was
                written, or another 5xx. The message may have been sent.
    Never raises."""
    why_not = configured()
    if why_not:
        logger.info("%s: email skipped (%s)", source, why_not)
        return FAILED
    to_addresses = [a for a in (to_addresses or []) if a]
    if not to_addresses:
        return FAILED
    s = config.graph_settings()
    message = {
        "subject": subject,
        "body": {"contentType": content_type, "content": body},
        "toRecipients": [{"emailAddress": {"address": a}} for a in to_addresses],
    }
    if s.get("from_address"):
        message["from"] = {"emailAddress": {"address": s["from_address"]}}
    try:
        token = _access_token(s)
    except Exception as e:
        logger.warning("%s: email failed before sending (%s)", source, type(e).__name__)
        return FAILED
    try:
        resp = http_post(SEND_URL.format(mailbox=s["mailbox"]), headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        }, json={"message": message, "saveToSentItems": False}, timeout=HTTP_TIMEOUT)
        if resp.status_code == 202:
            return SENT
        logger.warning("%s: Graph sendMail returned %s", source, resp.status_code)
        if resp.status_code < 500 or resp.status_code == 503:
            return FAILED
        return UNKNOWN
    except Exception as e:
        before = _failed_before_sending(e)
        logger.warning("%s: email %s (%s)", source, "failed before sending" if before else "result unknown",
                       type(e).__name__)
        return FAILED if before else UNKNOWN
