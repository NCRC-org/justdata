"""Support chat settings, read from the environment at call time.

Every value is read when it is used (not at import), so tests and a redeploy
with new env vars take effect without a code change. The same names are listed
in get_unified_config() (shared/utils/unified_env.py) and env.example.

There are no on/off flags. Each part turns on by itself when its real
credentials are present, and stays off when a value is empty or a placeholder
("unset", "placeholder", "none", ...), so placeholder secrets can be mounted
before the real values exist:
  - /support/slack/events answers once SLACK_SIGNING_SECRET is real (Slack's
    url_verification check needs only that).
  - The chat button and /support/chat need SLACK_BOT_TOKEN (xoxb-...) and
    SLACK_SIGNING_SECRET both real. Otherwise every /support route returns 404.
  - Notice emails go out once GRAPH_TENANT_ID, GRAPH_CLIENT_ID (GUIDs),
    GRAPH_CERT_THUMBPRINT (40 hex) and GRAPH_PRIVATE_KEY (a PEM) are real.
To switch a part off, add an "unset" version of its secret and redeploy.

  SLACK_BOT_TOKEN        Bot token (xoxb-...) for chat.postMessage (scope chat:write).
  SLACK_SIGNING_SECRET   Verifies requests to /support/slack/events.
  SUPPORT_SLACK_CHANNEL  Channel ID. Default C0AAHCK98A0 (#justdata-support).
  SUPPORT_SITE_URL       Optional link used in the notice email. Defaults to
                         the host the request came in on.

  GRAPH_TENANT_ID, GRAPH_CLIENT_ID
                         The existing research-notifications Entra app.
  GRAPH_CERT_THUMBPRINT  SHA-1 thumbprint (hex) of that app's certificate.
  GRAPH_PRIVATE_KEY      PEM contents of the certificate's private key (Secret Manager).
  GRAPH_CLIENT_SECRET    Optional fallback when no certificate is set.
  SUPPORT_MAILBOX        The {id} in POST /users/{id}/sendMail.
                         Default research-notifications@ncrc.org.
  SUPPORT_FROM_ADDRESS   Optional Send-As address (e.g. research@ncrc.org).
"""
import os
import re

DEFAULT_CHANNEL = "C0AAHCK98A0"   # #justdata-support
STAFF_LABEL = "NCRC staff"        # shown when the replying person is not in the list below

# Fallback list, Slack user ID -> first name, used only when the users.info lookup is not available (the users:read
# scope not granted yet, or Slack failing). SUPPORT_STAFF_NAMES ("U123:Name,U456:Name") adds to it or overrides it.
DEFAULT_STAFF_NAMES = {"U7X3KCV1N": "Jay", "U083KJC2TRS": "Michael", "UJMPJK01E": "Jad"}
DEFAULT_MAILBOX = "research-notifications@ncrc.org"

MAX_MESSAGE_CHARS = 2000


def staff_label(slack_user_id, looked_up=None):
    """How a staff reply is labeled in the chat window: "Jay, NCRC staff". The name comes from Slack (looked_up) when that
    worked, else from the list below, else the label is just "NCRC staff"."""
    if looked_up:
        return f"{looked_up}, {STAFF_LABEL}"
    names = dict(DEFAULT_STAFF_NAMES)
    for pair in (os.environ.get("SUPPORT_STAFF_NAMES") or "").split(","):
        uid, _, name = pair.partition(":")
        if uid.strip() and name.strip():
            names[uid.strip()] = name.strip()
    first = names.get((slack_user_id or "").strip())
    return f"{first}, {STAFF_LABEL}" if first else STAFF_LABEL
RATE_LIMIT_MESSAGES = 20          # user messages per user per rolling hour
RATE_LIMIT_WINDOW_SECONDS = 3600
# Notice email to a user about a staff reply (Jay, 2026-12-11: not one for every reply):
PRESENCE_SECONDS = 150            # the page checked in (tab visible) this recently: the user is here, so no email
NOTICE_REPEAT_SECONDS = 86400     # one email per absence; if they never come back, remind at most once a day
CONVERSATION_IDLE_DAYS = 7        # after a week of quiet, the next message starts a new thread
SLACK_MAX_AGE_SECONDS = 300       # reject Slack requests older than five minutes


PLACEHOLDERS = {"", "unset", "placeholder", "none", "null", "changeme", "change-me", "todo", "tbd", "x", "-"}
_GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_THUMB_RE = re.compile(r"^[0-9a-fA-F]{40}$")


def _real(value) -> str:
    """The value stripped, or "" when it is empty or a placeholder."""
    value = (value or "").strip()
    low = value.lower()
    if low in PLACEHOLDERS or low.startswith(("placeholder", "unset", "your-", "<")):
        return ""
    return value


def slack_bot_token() -> str:
    token = _real(os.getenv("SLACK_BOT_TOKEN"))
    return token if token.startswith("xoxb-") else ""


def slack_signing_secret() -> str:
    secret = _real(os.getenv("SLACK_SIGNING_SECRET"))
    return secret if len(secret) >= 16 else ""


def events_enabled() -> bool:
    """The Slack Events endpoint answers (url_verification included)."""
    return bool(slack_signing_secret())


def chat_enabled() -> bool:
    """The chat button and /support/chat are on."""
    return bool(slack_bot_token() and slack_signing_secret())


def slack_channel() -> str:
    return (os.getenv("SUPPORT_SLACK_CHANNEL") or "").strip() or DEFAULT_CHANNEL


def site_url() -> str:
    return (os.getenv("SUPPORT_SITE_URL") or "").strip()


def _pem(value: str) -> str:
    """A PEM from an env var: accepts real newlines or literal \\n escapes."""
    value = (value or "").strip()
    if value and "\\n" in value and "\n" not in value:
        value = value.replace("\\n", "\n")
    return value


def _guid(name: str) -> str:
    value = _real(os.getenv(name))
    return value if _GUID_RE.match(value) else ""


def _thumbprint() -> str:
    value = _real(os.getenv("GRAPH_CERT_THUMBPRINT")).replace(":", "").replace(" ", "")
    return value if _THUMB_RE.match(value) else ""


def _private_key() -> str:
    value = _pem(_real(os.getenv("GRAPH_PRIVATE_KEY")))
    return value if "PRIVATE KEY-----" in value else ""


def graph_settings() -> dict:
    """Graph settings, with empty or placeholder values read as ""."""
    return {
        "tenant_id": _guid("GRAPH_TENANT_ID"),
        "client_id": _guid("GRAPH_CLIENT_ID"),
        "cert_thumbprint": _thumbprint(),
        "private_key": _private_key(),
        "client_secret": _real(os.getenv("GRAPH_CLIENT_SECRET")),
        "mailbox": (os.getenv("SUPPORT_MAILBOX") or "").strip() or DEFAULT_MAILBOX,
        "from_address": (os.getenv("SUPPORT_FROM_ADDRESS") or "").strip(),
    }


def environment() -> str:
    """Label for the Slack header and the Firestore collection suffix."""
    return (os.getenv("JUSTDATA_ENV") or "").strip() or "dev"


# ------------------------------------------------------------------ contact doors
# The feedback form and the public Contact page email #justdata-support (main/support/contact.py).
#
#   SUPPORT_CHANNEL_EMAIL  The channel's Slack email address (a secret: anyone who has it
#                          can post to the channel). The contact routes are off while it
#                          is empty or a placeholder.
#   SUPPORT_FALLBACK_EMAIL One or more addresses, comma separated. Used only when the
#                          send to the channel fails.

CONTACT_RATE_LIMIT_PUBLIC = 5      # messages per IP address per rolling hour, signed out
CONTACT_RATE_LIMIT_SIGNED_IN = 20  # feedback messages per user per rolling hour
CONTACT_RATE_WINDOW_SECONDS = 3600
CONTACT_NAME_MAX = 100
CONTACT_TOPICS = {
    "general": "General inquiry",
    "support": "Technical support",
    "partnership": "Partnership opportunity",
    "data": "Data question",
    "feedback": "Feedback",
    "other": "Other",
}

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


PRIVATE_PATH_PREFIX = "/request-access/finish/"


def strip_private_path(url: str) -> str:
    """The page address with anything after /request-access/finish/ removed. That address holds a token
    that must never reach Slack, a log or a database, whatever a browser sends."""
    i = (url or "").find(PRIVATE_PATH_PREFIX)
    return url[:i + len(PRIVATE_PATH_PREFIX)] if i != -1 else url


def valid_email(value) -> str:
    """The address stripped, or "" when it is not a plain single email address."""
    value = (value or "").strip()
    return value if len(value) <= 254 and _EMAIL_RE.match(value) else ""


def channel_email() -> str:
    return valid_email(_real(os.getenv("SUPPORT_CHANNEL_EMAIL")))


def fallback_emails() -> list:
    parts = (os.getenv("SUPPORT_FALLBACK_EMAIL") or "").split(",")
    return [e for e in (valid_email(_real(p)) for p in parts) if e]
