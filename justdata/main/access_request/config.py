"""Settings for the public access request flow (/request-access)."""
import os

REQUEST_PATH = "/request-access"


def enabled() -> bool:
    """The request flow is on. Off by default: nothing links to it until it is built and set up."""
    return os.environ.get("ACCESS_REQUEST_ENABLED", "").strip().lower() in ("1", "true", "yes")


def public_base_url() -> str:
    """The public address of the site, with no trailing slash."""
    return os.environ.get("PUBLIC_BASE_URL", "https://justdata.org").strip().rstrip("/")
