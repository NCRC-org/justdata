"""Cloudflare Turnstile check, done on the server with a short timeout.
A failure, a timeout or an unreadable answer all refuse the request."""
import logging

import requests

from justdata.main.access_request import config

logger = logging.getLogger(__name__)

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TIMEOUT_SECONDS = 5
MAX_RESPONSE_CHARS = 2048

# Tests replace this with a fake.
http_post = requests.post


def verify(response_token, remote_ip: str = "") -> bool:
    _site, secret = config.turnstile_keys()
    if not secret or not isinstance(response_token, str) or not response_token \
            or len(response_token) > MAX_RESPONSE_CHARS:
        return False
    form = {"secret": secret, "response": response_token}
    if remote_ip and remote_ip != "unknown":
        form["remoteip"] = remote_ip
    try:
        resp = http_post(VERIFY_URL, data=form, timeout=TIMEOUT_SECONDS)
        return resp.json().get("success") is True
    except Exception as e:   # noqa: BLE001 - never raises; a failed check refuses the request
        logger.warning("access request: Turnstile check failed (%s)", type(e).__name__)
        return False
