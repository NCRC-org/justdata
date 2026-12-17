"""Settings for the public access request flow (/request-access).

Every value is read when it is used, never at import, so a redeploy with new env vars
takes effect without a code change. All names are listed in env.example.

  ACCESS_REQUEST_ENABLED       Master switch. Off unless "1", "true" or "yes". The flow is on (enabled()) only
                               when the switch is on AND the settings below and the mail settings are all
                               present. Otherwise nothing links to it and every route stays behind the gate.
  ACCESS_REQUEST_BASE_URL      Address the confirmation link is built from (never the request's Host header).
                               Falls back to SUPPORT_SITE_URL outside production and to PUBLIC_BASE_URL in
                               production.
  TURNSTILE_SITE_KEY,          Cloudflare Turnstile keys. Outside production, Cloudflare's published always-pass
  TURNSTILE_SECRET_KEY         test keys stand in when these are unset. In production, unset or test keys
                               mean the flow is off.
  ACCESS_REQUEST_EMAIL_DAILY   Confirmation emails per address per day. Default 1.
  ACCESS_REQUEST_IP_HOURLY     Requests per network address per hour. Default 5.
  ACCESS_REQUEST_SITE_HOURLY   Confirmation emails for the whole site per hour. Default 100.
  ACCESS_REQUEST_SITE_DAILY    Confirmation emails for the whole site per day. Default 300.
  ACCESS_REQUEST_LOCAL_DEV     Set to 1 for local development only. Honored only when JUSTDATA_ENV is unset and
                               K_SERVICE (Cloud Run) is absent. Without it, the flow is off unless JUSTDATA_ENV
                               is exactly testing, staging or production.
  ACCESS_REQUEST_TEST_RECIPIENTS  Comma-separated sha256 digests of canonical addresses (see canonical_email).
                               Whenever a Cloudflare test key is in use (any environment but explicit local dev), real email goes only to
                               these. Print a digest with scripts/access_request_digest.py.
  ACCESS_OPT_IN_DEFAULT        Whether the updates box starts checked. Default on.

The flow also needs the support settings that already exist: the Graph mail values and
SUPPORT_CHANNEL_EMAIL (main/support/config.py).
"""
import hashlib
import ipaddress
import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

REQUEST_PATH = "/request-access"
FINISH_PREFIX = "/request-access/finish/"
RENEW_PATH = "/request-access/renew"

TOKEN_HOURS = 24
PURGE_DAYS_AFTER_EXPIRY = 7
COMPANY_SEARCHES_PER_TOKEN = 20
COMPANY_SEARCH_MIN_CHARS = 3
COMPANY_RESULTS = 5

DEFAULT_EMAIL_DAILY = 1
DEFAULT_IP_HOURLY = 5
DEFAULT_SITE_HOURLY = 100
DEFAULT_SITE_DAILY = 300
COMPANY_SEARCHES_PER_IP_HOURLY = 60
COMPANY_SEARCHES_SITE_DAILY = 2000
FINISH_SUBMITS_PER_TOKEN = 20

# Retention. The owner has not decided how long confirmed requests are kept; one constant, in months.
CONFIRMED_KEEP_MONTHS = 24
OUTBOX_KEEP_DAYS = 7
TEST_SITE_MESSAGE = "This is a test site. It can only email test addresses."

# The one place the updates wording lives. The owner's choice is "default on"; a legal check is pending.
OPT_IN_WORDING = ("Send me updates from NCRC about JustData and housing and lending research. "
                  "You can unsubscribe from any email.")

# The wording is versioned by its own hash: change the text and every open finish page is refused on submit.
def wording_version() -> str:
    return hashlib.sha256(OPT_IN_WORDING.encode("utf-8")).hexdigest()[:8]


# Cloudflare's published test keys (always pass). Any key that starts like these is a test key.
TURNSTILE_TEST_SITE_KEY = "1x00000000000000000000AA"
TURNSTILE_TEST_SECRET_KEY = "1x0000000000000000000000000000000AA"
_TEST_KEY_PREFIXES = ("1x0000", "2x0000", "3x0000")


def switched_on() -> bool:
    """The raw switch, ACCESS_REQUEST_ENABLED. Use enabled() everywhere else."""
    return os.environ.get("ACCESS_REQUEST_ENABLED", "").strip().lower() in ("1", "true", "yes")


_warned = False


def enabled() -> bool:
    """The one meaning of "on": the switch is on AND every setting the flow needs is present. Homepage links,
    the menu, crawl rules, the gate and the routes all read this, so they cannot disagree. Switched on but
    incomplete logs one warning per process naming what is missing (never values) and returns False.
    Cheap: environment reads and a few pattern checks, no network."""
    global _warned
    if not switched_on():
        return False
    try:
        missing = _missing()
    except Exception:   # noqa: BLE001 - a settings problem never breaks a page
        return False
    if missing and not _warned:
        _warned = True
        logger.warning("access request: ACCESS_REQUEST_ENABLED is on but the flow is off; missing: %s",
                       ", ".join(missing))
    return not missing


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


def site_daily() -> int:
    return _int_setting("ACCESS_REQUEST_SITE_DAILY", DEFAULT_SITE_DAILY)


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


def canonical_email(email: str) -> str:
    """The key an address is counted under: lowercase, "+tag" dropped for every domain, and for Gmail dots
    dropped and googlemail.com read as gmail.com. Mail still goes to the address exactly as typed."""
    email = (email or "").strip().lower()
    local, _, domain = email.rpartition("@")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def recipient_digest(email: str) -> str:
    return hashlib.sha256(canonical_email(email).encode("utf-8")).hexdigest()


def allowed_test_recipients() -> frozenset:
    raw = os.getenv("ACCESS_REQUEST_TEST_RECIPIENTS") or ""
    return frozenset(p.strip().lower() for p in raw.split(",") if p.strip())


def network_key(ip: str) -> str:
    """The address a network limit counts: an IPv6 address by its /64, an IPv4 address as is."""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return ip or "unknown"
    if addr.version == 6:
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def using_test_keys() -> bool:
    site, secret = turnstile_keys()
    return bool(site) and (_is_test_key(site) or _is_test_key(secret))


KNOWN_ENVIRONMENTS = ("testing", "staging", "production")


def environment_is_known() -> bool:
    """JUSTDATA_ENV is exactly testing, staging or production. Anything else (unset, misspelled, wrong case)
    is unknown, and the flow stays off: it fails closed."""
    return os.getenv("JUSTDATA_ENV") in KNOWN_ENVIRONMENTS


def local_dev_mode() -> bool:
    """Explicit local development: ACCESS_REQUEST_LOCAL_DEV is on, JUSTDATA_ENV is unset and K_SERVICE (which
    Cloud Run always sets) is absent. The only way to run the flow without a known environment."""
    on = os.getenv("ACCESS_REQUEST_LOCAL_DEV", "").strip().lower() in ("1", "true", "yes")
    return on and not (os.getenv("JUSTDATA_ENV") or "").strip() and not os.getenv("K_SERVICE")


def staff_pages_on() -> bool:
    """The staff review page works whenever the environment is named, even with the public flow switched off."""
    return environment_is_known() or local_dev_mode()


def deployed_test_mode() -> bool:
    """Cloudflare test keys are in use anywhere except explicit local dev: anyone can pass the robot check, so
    real email goes only to the test recipients (and fake domains to the testing outbox)."""
    return using_test_keys() and not local_dev_mode()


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


def _missing() -> list:
    """Names of the settings the flow still needs (never their values)."""
    from justdata.main.support import config as support_config, notify
    missing = []
    if not (environment_is_known() or local_dev_mode()):
        missing.append("JUSTDATA_ENV (testing, staging or production) or ACCESS_REQUEST_LOCAL_DEV for local use")
    if notify.configured() is not None:
        missing.append("the Graph mail settings")
    if not support_config.channel_email():
        missing.append("SUPPORT_CHANNEL_EMAIL")
    if not all(turnstile_keys()):
        missing.append("TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY")
    if not confirm_base_url():
        missing.append("ACCESS_REQUEST_BASE_URL (or SUPPORT_SITE_URL)")
    return missing


def why_not_ready() -> Optional[str]:
    """None when the flow is on, otherwise what is missing (setting names only)."""
    if not switched_on():
        return "ACCESS_REQUEST_ENABLED is off"
    missing = _missing()
    return ("missing: " + ", ".join(missing)) if missing else None


def ready() -> bool:
    """Same as enabled(), kept so older callers read the same way."""
    return enabled()


def gate_admits(path: str) -> bool:
    """The global staff-only gate lets these paths through, in every environment, when the flow is on:
    exactly /request-access and anything under /request-access/. Never /request-accessX."""
    return enabled() and (path == REQUEST_PATH or path.startswith(REQUEST_PATH + "/"))
