"""A grant as the staff pages and the account page show it: plain words and dates, nothing the page cannot escape."""
from typing import Optional

from justdata.main.access_grants import rules
from justdata.main.account.content import ROLE_TITLES, ap_date
from justdata.main.support.contact import sent_at

STATE_LABELS = {rules.ACTIVE: "Active", rules.ENDED: "Ended", rules.REVOKED: "Ended early by staff"}
ACTION_LABELS = {"granted": "Access granted", "renewed": "Access renewed", "extended": "Extended",
                 "level_changed": "Level changed", "ended_early": "Ended early"}


def _history(grant: dict) -> list:
    out = []
    for h in reversed(grant.get("history") or []):
        who = (h.get("by") or {}).get("email") or ""
        level = ROLE_TITLES.get(h.get("level"), h.get("level") or "")
        text = ACTION_LABELS.get(h.get("action"), "Changed")
        if level and h.get("action") != "ended_early":
            text += f", {level}"
        ends = ap_date(h.get("ends_at"))
        if ends and h.get("action") != "level_changed":
            text += f", until {ends}"
        out.append({"when": sent_at(rules.aware(h.get("at"))) if rules.aware(h.get("at")) else "", "who": who,
                    "text": text})
    return out


def summary(grant: Optional[dict], now=None) -> Optional[dict]:
    """None when there is no grant."""
    if not grant:
        return None
    v = rules.view(grant, now or rules.now_utc())
    return {
        "state": v.state, "state_label": STATE_LABELS.get(v.state, v.state),
        # Access is over and HubSpot could not be updated, so staff should uncheck the box there.
        "box_pending": bool(grant.get("box_pending")) and not v.active,
        "active": v.active, "days_left": v.days_left,
        "level": grant.get("level"), "level_label": ROLE_TITLES.get(grant.get("level"), grant.get("level") or ""),
        "ends": ap_date(v.ends_at) or "", "ends_epoch": int(v.ends_at.timestamp()) if v.ends_at else None,
        "reason": grant.get("reason") or "", "organization": grant.get("organization") or "",
        "granted_by": (grant.get("granted_by") or {}).get("email") or "", "history": _history(grant),
    }


def source_label(grant_state: Optional[str], tester_access: Optional[dict]) -> str:
    """Where a person's access comes from: an active grant, the HubSpot check, both, or neither."""
    by_grant = grant_state == rules.ACTIVE
    by_hubspot = bool((tester_access or {}).get("authorized"))
    return {(True, True): "Access grant and HubSpot", (True, False): "Access grant",
            (False, True): "HubSpot"}.get((by_grant, by_hubspot), "")
