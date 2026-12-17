"""Keeps a signed-in session on the testing site honest after sign-in.

A session opened by a grant carries the grant's end (grant_ends, epoch seconds) and the time it was last checked
(grant_checked) inside the signed cookie. Most requests only compare two numbers. When the end has passed, or the
check is five minutes old, the grant is read again: an extension or a level change is picked up, and a grant
that ended or was revoked ends the session, and unticks the HubSpot box (admission.check_box).

If storage cannot be read mid-session the session continues for up to an hour after the last good check, and
never past the end date it carries: a short outage must not sign everyone out. At sign-in the same failure refuses.

A session HubSpot admitted is asked about again every 15 minutes. If the box is no longer ticked and there is no
active grant, the session ends. If HubSpot cannot answer, the session continues for up to a day after the last
good answer.
"""
import logging
import time
from dataclasses import dataclass
from datetime import date
from typing import Optional

from justdata.main.access_grants import admission, rules
from justdata.main.access_grants.session_keys import ENDED_KEY, STAMP_CHECKED, STAMP_ENDS, STAMP_TRIED
from justdata.main.auth.access_overlay import TESTER_STAMP
from justdata.main.auth.services import tester_access as ta
from justdata.main.auth.services.firebase_client import get_user_doc

logger = logging.getLogger(__name__)

RECHECK_SECONDS = 300
GRANT_OUTAGE_SECONDS = 3600            # how long a grant session outlives storage that cannot be read
HUBSPOT_RECHECK_SECONDS = 900
HUBSPOT_OUTAGE_SECONDS = 24 * 3600


@dataclass(frozen=True)
class Verdict:
    ended: bool = False
    session_user: Optional[dict] = None    # replacement for the session's user, when the stamp changed
    user_type: Optional[str] = None        # replacement role, when it changed
    ended_on: Optional[date] = None


KEEP = Verdict()


def remember_ended(session, day: Optional[date]) -> None:
    """Keep the date for the "your access ended" page. The page shows it only to this browser."""
    session[ENDED_KEY] = day.isoformat() if day else ""


def _account_type(uid: str) -> str:
    try:
        return (get_user_doc(uid) or {}).get("userType") or "public_registered"
    except Exception as e:   # noqa: BLE001
        logger.warning("access grants: account type not read (%s)", type(e).__name__)
        return "public_registered"


def _on_grant(session_user: dict, grant: dict, now: int) -> Verdict:
    """Carry on as a grant session: the grant's end date, and its level."""
    view = rules.view(grant, rules.now_utc())
    stamped = {**session_user, STAMP_ENDS: int(view.ends_at.timestamp()), STAMP_CHECKED: now}
    stamped.pop(STAMP_TRIED, None)
    return Verdict(session_user=stamped,
                   user_type=rules.level_for_session(_account_type(session_user.get("uid")), grant["level"]))


def _ended(grant: Optional[dict]) -> Verdict:
    ends_at = rules.view(grant, rules.now_utc()).ends_at
    return Verdict(ended=True, ended_on=rules.eastern_date(ends_at) if ends_at else None)


def _seconds(session_user: dict, key: str) -> int:
    return int(session_user.get(key) or 0)


def _check_hubspot_session(session_user: dict, now: int) -> Verdict:
    good = _seconds(session_user, TESTER_STAMP)
    if now - max(good, _seconds(session_user, STAMP_TRIED)) < HUBSPOT_RECHECK_SECONDS:
        return KEEP
    email = session_user.get("email") or ""
    grant, state = admission.read_grant(email)
    result = admission.check_box(email, grant, state)
    if state in admission.OVER and not result.authorized:
        return _ended(grant)            # no benefit of the doubt for someone whose access has ended
    if result.authorized:
        fresh = {k: v for k, v in session_user.items() if k != STAMP_TRIED}
        return Verdict(session_user={**fresh, TESTER_STAMP: now})
    if result.reason in ta.UNAVAILABLE_REASONS and now - good < HUBSPOT_OUTAGE_SECONDS:
        return Verdict(session_user={**session_user, STAMP_TRIED: now})
    if state == rules.ACTIVE and session_user.get("email_verified"):
        return _on_grant(session_user, grant, now)
    return _ended(grant)


def check(session_user: dict, now: Optional[int] = None) -> Verdict:
    session_user = session_user or {}
    now = int(time.time()) if now is None else now
    ends = session_user.get(STAMP_ENDS)
    if not ends:
        return _check_hubspot_session(session_user, now)
    checked = _seconds(session_user, STAMP_CHECKED)
    if now < ends and now - checked < RECHECK_SECONDS:
        return KEEP

    email = session_user.get("email") or ""
    grant, state = admission.read_grant(email)
    if state == rules.UNREADABLE:
        return KEEP if now < ends and now - checked < GRANT_OUTAGE_SECONDS else Verdict(ended=True)
    if state == rules.ACTIVE:
        return _on_grant(session_user, grant, now)

    # The grant is over, which unticks the HubSpot box too. Only a box ticked again since then keeps the session.
    if admission.check_box(email, grant, state).authorized:
        plain = {k: v for k, v in session_user.items() if k not in (STAMP_ENDS, STAMP_CHECKED)}
        return Verdict(session_user={**plain, TESTER_STAMP: now},
                       user_type=admission.hubspot_role(_account_type(session_user.get("uid"))))
    return _ended(grant)
