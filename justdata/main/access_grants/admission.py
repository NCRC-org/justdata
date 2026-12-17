"""Sign-in admission on the testing site: gather the facts, ask rules.decide, then do what the decision needs
(record a HubSpot result, log a refusal, work out the role). The login route calls admit() and nothing else, so
the rule itself is written once, in rules.decide.

A grant admits without any HubSpot call. HubSpot is asked only when no active grant (or recent HubSpot
authorization) admits the person, which keeps today's behavior for staff, testers and members.
"""
import logging
from dataclasses import dataclass
from datetime import date
from typing import Optional

from justdata.main.access_grants import hubspot_box, rules, store as grant_store
from justdata.main.auth.services import tester_access as ta
from justdata.shared.core.environment import access_grants_admit

logger = logging.getLogger(__name__)

PAGE_UNAVAILABLE, PAGE_NOT_LISTED, PAGE_ENDED = "unavailable", "not_listed", "ended"


@dataclass(frozen=True)
class Admission:
    admitted: bool
    user_type: str
    page: str = ""                          # when refused: unavailable, not_listed or ended
    reason: str = ""
    source: str = ""
    grant_ends: Optional[int] = None        # epoch seconds, when a grant admitted the person
    ended_on: Optional[date] = None         # when refused because a grant ended


def read_grant(email: str):
    """(grant or None, state). The state is "unreadable" when storage cannot be read: the caller fails closed.
    Where grants do not admit anyone (environment.access_grants_admit), nobody has one."""
    if not access_grants_admit():
        return None, rules.NONE
    try:
        grant = grant_store.get_store().get(email)
    except Exception as e:   # noqa: BLE001
        logger.warning("access grants: grant not read at sign-in (%s)", type(e).__name__)
        return None, rules.UNREADABLE
    return grant, rules.view(grant, rules.now_utc()).state


OVER = (rules.ENDED, rules.REVOKED)


def close_box(email: str) -> str:
    """Untick the HubSpot box of a grant that is over, and remember it is done. When HubSpot cannot be updated the
    grant keeps box_pending: the next sign-in, session check or daily job tries again and /admin/users says so."""
    result = hubspot_box.untick(email)
    if result != hubspot_box.FAILED:
        grant_store.get_store().box_done(email)
    return result


def close_if_over(email: str, grant: Optional[dict], state: str) -> bool:
    """Close the HubSpot way in for a grant that is over. Once per grant, so a box ticked by hand later works.
    False only when a box that should be unticked is still ticked. Never raises."""
    if state not in OVER or not ((grant or {}).get("status") == rules.ACTIVE or (grant or {}).get("box_pending")):
        return True
    try:
        return not grant_store.get_store().claim_over(email) or close_box(email) != hubspot_box.FAILED
    except Exception as e:   # noqa: BLE001
        logger.warning("access grants: ended grant not closed (%s)", type(e).__name__)
        return False


def check_box(email: str, grant: Optional[dict], state: str) -> ta.AdmissionResult:
    """The HubSpot check, after closing the box of a grant that is over. For such a person only HubSpot's own answer
    counts (the nightly copy used when HubSpot is down may show the box as it was before access ended), and a box
    that should be unticked and is not admits nobody."""
    if not close_if_over(email, grant, state):
        return ta.AdmissionResult(False, ta.HUBSPOT_UNAVAILABLE, "none")
    result = ta.check_tester_access(email)
    if state in OVER and result.authorized and result.source != "hubspot_api":
        return ta.AdmissionResult(False, ta.HUBSPOT_UNAVAILABLE, result.source)
    return result


def _refusal_page(reason: str) -> str:
    if reason in ta.UNAVAILABLE_REASONS or reason == rules.REFUSE_GRANT_UNREADABLE:
        return PAGE_UNAVAILABLE
    return PAGE_ENDED if reason in ("grant_ended", "grant_revoked") else PAGE_NOT_LISTED


def hubspot_role(user_type: str) -> str:
    """What a HubSpot-admitted public account becomes. Every other role keeps its type, because the users
    collection is shared with production."""
    return "tester" if user_type in ("public_anonymous", "public_registered") else user_type


def admit(uid: str, email: str, email_verified: bool, user_doc: dict, user_type: str,
          admin_fallback: bool = False) -> Admission:
    grant, state = read_grant(email)
    # After access ended, a HubSpot answer from a few minutes ago may predate the unticking: ask again.
    recent = ta.recent_authorization(user_doc) and state not in OVER
    hubspot = check_box(email, grant, state) if rules.hubspot_needed(state, email_verified, recent) else None
    decision = rules.decide(rules.Facts(
        email_verified=bool(email_verified), grant=state, recent_hubspot_ok=recent,
        hubspot=hubspot.reason if hubspot else None, admin_fallback=admin_fallback))

    if hubspot is not None and not hubspot.authorized:
        ta.record_result(uid, hubspot)

    if not decision.admitted:
        ta.log_refusal(uid, ta.AdmissionResult(False, decision.reason, hubspot.source if hubspot else "grant"))
        ended = rules.view(grant, rules.now_utc()).ends_at
        return Admission(False, user_type, _refusal_page(decision.reason), decision.reason,
                         ended_on=rules.eastern_date(ended) if ended and state != rules.NONE else None)

    if decision.source == rules.SOURCE_GRANT:
        view = rules.view(grant, rules.now_utc())
        return Admission(True, rules.level_for_session(user_type, grant["level"]), source=decision.source,
                         grant_ends=int(view.ends_at.timestamp()))
    if decision.source == rules.SOURCE_FALLBACK:
        print(f"[tester_access] admitted uid={uid} reason={ta.ADMIN_FALLBACK} "
              f"check={decision.reason} source={hubspot.source}")
        return Admission(True, user_type, source=decision.source)

    new_type = hubspot_role(user_type)
    changed = new_type if new_type != user_type else None
    if decision.source == rules.SOURCE_HUBSPOT:
        ta.record_result(uid, hubspot, changed)
    elif changed:   # recent authorization: its timestamp is never moved forward
        ta.record_result(uid, None, changed)
    return Admission(True, new_type, source=decision.source)
