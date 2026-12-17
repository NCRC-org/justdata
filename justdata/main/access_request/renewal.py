"""Renewal requests. A person whose access ran out (or is about to) asks NCRC to renew it through the same
email confirmation as a new request, then answers three questions. The request lands on the staff review page
marked Renewal, with the grant's history and the number of reports run.

Nothing here tells a visitor whether an address has a grant: the first step sends the same "Check your email"
answer for every address, and the questions are shown only on the private page the emailed link opens.
"""
import logging
from typing import Optional, Tuple

from justdata.main.access_grants import rules, store as grant_store, usage
from justdata.main.access_request.web import clean_text
from justdata.main.account.content import ap_date

logger = logging.getLogger(__name__)

USED_FOR_MAX = 600
NEEDS_NEXT_MAX = 600
NOW_AT_MAX = 150
KIND = "renewal"


def load_grant(email: str) -> Tuple[Optional[dict], bool]:
    """(grant or None, storage trouble)."""
    try:
        return grant_store.get_store().get(email), False
    except Exception as e:   # noqa: BLE001
        logger.warning("access request: grant not read for a renewal (%s)", type(e).__name__)
        return None, True


def finish_context(grant: dict, now) -> dict:
    """What the questions page shows about the grant on file: the organization and the end date."""
    ends = rules.view(grant, now).ends_at
    return {"organization": grant.get("organization") or "", "ends_on": ap_date(ends) if ends else "",
            "ended": rules.view(grant, now).state != rules.ACTIVE}


def parse_answers(data: dict):
    """(answers, (message, field)). The three answers, each one clean line."""
    still_there = data.get("still_there")
    if still_there not in (True, False):
        return None, ("Say whether you still work there.", "still_there")
    used_for = clean_text(data.get("used_for"), USED_FOR_MAX)
    needs_next = clean_text(data.get("needs_next"), NEEDS_NEXT_MAX)
    if not used_for:
        return None, ("Tell us what you have used JustData for.", "used_for")
    if not needs_next:
        return None, ("Tell us what you need next.", "needs_next")
    return {"still_there": still_there, "now_at": "" if still_there else clean_text(data.get("now_at"), NOW_AT_MAX),
            "used_for": used_for, "needs_next": needs_next}, None


def confirm_fields(rec: dict, grant: dict, answers: dict) -> dict:
    """The fields stored when the person confirms: what is on file plus the answers and the counts staff see."""
    renewals = sum(1 for h in grant.get("history") or [] if h.get("action") in ("renewed",))
    return {
        "name": grant.get("name") or rec.get("name") or "",
        "organization": {"kind": "on_file", "company_id": "", "name": grant.get("organization") or "",
                         "city": "", "state": ""},
        "renewal": {**answers, "reports_run": usage.reports_run(rec.get("email")), "renewals": renewals,
                    "level": grant.get("level"), "ends_at": grant.get("ends_at"),
                    "ended_early": grant.get("status") == rules.REVOKED},
    }
