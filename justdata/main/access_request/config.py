"""Settings for the public access request flow (/request-access).

Every value is read when it is used, never at import, so a redeploy with new env vars
takes effect without a code change. All names are listed in env.example.

  ACCESS_REQUEST_ENABLED       Master switch. Off unless "1", "true" or "yes". When off, nothing links to
                               the flow and every route stays behind the existing gate.
  ACCESS_REQUEST_BASE_URL      Address the confirmation link is built from (never the request's Host header).
                               Falls back to SUPPORT_SITE_URL outside production and to PUBLIC_BASE_URL in
                               production.
  TURNSTILE_SITE_KEY,          Cloudflare Turnstile keys. Outside production, Cloudflare's published always-pass
  TURNSTILE_SECRET_KEY         test keys stand in when these are unset. In production, unset or test keys
                               mean the flow is off.
  ACCESS_REQUEST_EMAIL_DAILY   Confirmation emails per address per day. Default 1.
  ACCESS_REQUEST_IP_HOURLY     Requests per network address per hour. Default 5.
  ACCESS_REQUEST_SITE_HOURLY   Requests for the whole site per hour. Default 100.
  ACCESS_OPT_IN_DEFAULT        Whether the updates box starts checked. Default on.

The flow also needs the support settings that already exist: the Graph mail values and
SUPPORT_CHANNEL_EMAIL (main/support/config.py).
"""
import os
from typing import Optional

REQUEST_PATH = "/request-access"
FINISH_PREFIX = "/request-access/finish/"

TOKEN_HOURS = 24
PURGE_DAYS_AFTER_EXPIRY = 7
COMPANY_SEARCHES_PER_TOKEN = 20
COMPANY_SEARCH_MIN_CHARS = 3
COMPANY_RESULTS = 5

DEFAULT_EMAIL_DAILY = 1
DEFAULT_IP_HOURLY = 5
DEFAULT_SITE_HOURLY = 100

# The one place the updates wording lives. The owner's choice is "default on"; a legal check is pending.
OPT_IN_WORDING = ("Send me updates from NCRC about JustData and housing and lending research. "
                  "You can unsubscribe from any email.")

# Cloudflare's published test keys (always pass). Any key that starts like these is a test key.
TURNSTILE_TEST_SITE_KEY = "1x00000000000000000000AA"
TURNSTILE_TEST_SECRET_KEY = "1x0000000000000000000000000000000AA"
_TEST_KEY_PREFIXES = ("1x0000", "2x0000", "3x0000")


def enabled() -> bool:
    """The request flow is on. Off by default: nothing links to it until it is built and set up."""
    return os.environ.get("ACCESS_REQUEST_ENABLED", "").strip().lower() in ("1", "true", "yes")


def public_base_url() -> str:
    """The public address of the site, with no trailing slash."""
    return os.environ.get("PUBLIC_BASE_URL", "https://justdata.org").strip().rstrip("/")


def environment() -> str:
    return (os.getenv("JUSTDATA_ENV") or "").strip() or "dev"


def is_production() -> bool:
    return os.getenv("JUSTDATA_ENV") == "production"


def is_testing() -> bool:
    return os.getenv("JUSTDATA_ENV") == "testing"


def _int_setting(name: str, default: int) -> int:
    try:
        value = int((os.getenv(name) or "").strip())
    except ValueError:
        return default
    return value if value > 0 else default


def email_daily() -> int:
    return _int_setting("ACCESS_REQUEST_EMAIL_DAILY", DEFAULT_EMAIL_DAILY)


def ip_hourly() -> int:
    return _int_setting("ACCESS_REQUEST_IP_HOURLY", DEFAULT_IP_HOURLY)


def site_hourly() -> int:
    return _int_setting("ACCESS_REQUEST_SITE_HOURLY", DEFAULT_SITE_HOURLY)


def opt_in_default() -> bool:
    raw = (os.getenv("ACCESS_OPT_IN_DEFAULT") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _real(value) -> str:
    from justdata.main.support import config as support_config
    return support_config._real(value)


def _is_test_key(key: str) -> bool:
    return key.startswith(_TEST_KEY_PREFIXES)


def turnstile_keys() -> tuple:
    """(site key, secret key), or ("", "") when Turnstile cannot be used.
    Outside production, unset keys fall back to Cloudflare's always-pass test keys. In production, unset
    keys or Cloudflare's test keys give ("", "")."""
    site, secret = _real(os.getenv("TURNSTILE_SITE_KEY")), _real(os.getenv("TURNSTILE_SECRET_KEY"))
    if is_production():
        if not site or not secret or _is_test_key(site) or _is_test_key(secret):
            return "", ""
        return site, secret
    return site or TURNSTILE_TEST_SITE_KEY, secret or TURNSTILE_TEST_SECRET_KEY


def confirm_base_url() -> str:
    """Where the confirmation link points, with no trailing slash, or "" when none is configured.
    Production: ACCESS_REQUEST_BASE_URL, else PUBLIC_BASE_URL (https only). Everywhere else:
    ACCESS_REQUEST_BASE_URL, else SUPPORT_SITE_URL. There is no default off production, because a
    link to the production site would not hold the token."""
    explicit = (os.getenv("ACCESS_REQUEST_BASE_URL") or "").strip()
    if is_production():
        value = explicit or public_base_url()
    else:
        value = explicit or (os.getenv("SUPPORT_SITE_URL") or "").strip()
    value = value.rstrip("/")
    allowed = ("https://",) if is_production() else ("https://", "http://")
    return value if value.lower().startswith(allowed) and len(value) > len(allowed[0]) else ""


def why_not_ready() -> Optional[str]:
    """None when the flow can run, otherwise the names of what is missing (never values)."""
    from justdata.main.support import config as support_config, notify
    if not enabled():
        return "ACCESS_REQUEST_ENABLED is off"
    missing = []
    if notify.configured() is not None:
        missing.append("the Graph mail settings")
    if not support_config.channel_email():
        missing.append("SUPPORT_CHANNEL_EMAIL")
    if not all(turnstile_keys()):
        missing.append("TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY")
    if not confirm_base_url():
        missing.append("ACCESS_REQUEST_BASE_URL (or SUPPORT_SITE_URL)")
    return ("missing: " + ", ".join(missing)) if missing else None


def ready() -> bool:
    """Enabled and every piece it needs is set. The routes answer only when this is true."""
    try:
        return why_not_ready() is None
    except Exception:   # noqa: BLE001 - a settings problem never breaks a page
        return False


def gate_admits(path: str) -> bool:
    """The global staff-only gate lets these paths through, in every environment, when the flow is on:
    exactly /request-access and anything under /request-access/. Never /request-accessX."""
    return enabled() and (path == REQUEST_PATH or path.startswith(REQUEST_PATH + "/"))
