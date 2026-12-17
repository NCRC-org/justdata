"""Keeps a signed-in session honest while a grant runs.

A session opened by a grant carries the grant's end (grant_ends, epoch seconds) and the time it was last checked
(grant_checked) inside the signed cookie. Most requests only compare two numbers. When the end has passed, or the
check is five minutes old, the grant is read again: an extension or a level change is picked up, and a grant
that ended or was revoked ends the session unless HubSpot still authorizes the person.

If storage cannot be read mid-session the session continues until the end date it carries, the way a
revoked-session check does: an outage must not sign everyone out. At sign-in the same failure refuses.
"""
import logging
import time
from dataclasses import dataclass
from datetime import date
from typing import Optional

from justdata.main.access_grants import admission, rules
from justdata.main.access_grants.session_keys import ENDED_KEY, STAMP_CHECKED, STAMP_ENDS
from justdata.main.auth.services import tester_access as ta
from justdata.main.auth.services.firebase_client import get_user_doc

logger = logging.getLogger(__name__)

RECHECK_SECONDS = 300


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


def check(session_user: dict, now: Optional[int] = None) -> Verdict:
    ends = (session_user or {}).get(STAMP_ENDS)
    if not ends:
        return KEEP                       # not a grant session: staff, HubSpot testers, members
    now = int(time.time()) if now is None else now
    if now < ends and now - int(session_user.get(STAMP_CHECKED) or 0) < RECHECK_SECONDS:
        return KEEP

    email = session_user.get("email") or ""
    grant, state = admission.read_grant(email)
    if state == rules.UNREADABLE:
        return KEEP if now < ends else Verdict(ended=True)

    if state == rules.ACTIVE:
        view = rules.view(grant, rules.now_utc())
        stamped = {**session_user, STAMP_ENDS: int(view.ends_at.timestamp()), STAMP_CHECKED: now}
        return Verdict(session_user=stamped,
                       user_type=rules.level_for_session(_account_type(session_user.get("uid")), grant["level"]))

    # The grant is over. A person HubSpot still authorizes keeps the session without the grant stamp.
    if ta.check_tester_access(email).authorized:
        unstamped = {k: v for k, v in session_user.items() if k not in (STAMP_ENDS, STAMP_CHECKED)}
        return Verdict(session_user=unstamped, user_type=admission.hubspot_role(_account_type(session_user.get("uid"))))
    ends_at = rules.view(grant, rules.now_utc()).ends_at
    return Verdict(ended=True, ended_on=rules.eastern_date(ends_at) if ends_at else None)
