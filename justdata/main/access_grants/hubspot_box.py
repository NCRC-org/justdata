"""Unticks JustData Authorized in HubSpot when a person's access ends (Jay, 2026-12-17: ending access must close
both ways in). Used when staff select End now, and once when a grant runs out. Only ever sets the box to false,
only on an early access site, and never for the two named admins. Ticking the box again by hand works as before.
"""
import logging
import os
from urllib.parse import quote

import httpx

from justdata.main.auth.services import tester_access as ta
from justdata.shared.core.environment import is_early_access_site

logger = logging.getLogger(__name__)

UNTICKED, NOT_TICKED, KEPT, FAILED = "unticked", "not_ticked", "kept", "failed"

MESSAGES = {
    UNTICKED: "Access ended, and JustData Authorized is now unchecked in HubSpot.",
    NOT_TICKED: "Access ended. JustData Authorized was not checked in HubSpot.",
    KEPT: "Access ended. HubSpot was not changed.",
    FAILED: "Access ended here, but HubSpot could not be updated. Uncheck JustData Authorized on this contact "
            "in HubSpot, or they can still sign in.",
}


def _patch(url: str, params: dict, headers: dict, body: dict) -> httpx.Response:
    """The only write in this module. Tests replace it."""
    return httpx.patch(url, params=params, headers=headers, json=body, timeout=ta.API_TIMEOUT)


def untick(email: str) -> str:
    """Never raises, and never logs the address."""
    from justdata.main.auth import ADMIN_EMAILS
    email = (email or "").strip()
    if not email or not is_early_access_site() or email.lower() in {e.lower() for e in ADMIN_EMAILS}:
        return KEPT
    token = (os.getenv(ta.TOKEN_ENV) or "").strip()
    if not token:
        return FAILED
    try:
        if not ta._lookup_api(email, token).authorized:
            return NOT_TICKED
        resp = _patch(f"{ta.HUBSPOT_API}/crm/v3/objects/contacts/{quote(email, safe='')}", {"idProperty": "email"},
                      {"Authorization": f"Bearer {token}"}, {"properties": {ta.TESTER_PROPERTY: "false"}})
        resp.raise_for_status()
        return UNTICKED
    except Exception as e:   # noqa: BLE001
        logger.warning("access grants: HubSpot box not unticked (%s)", type(e).__name__)
        return FAILED
