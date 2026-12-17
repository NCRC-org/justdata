"""Staff changes to one person's grant, from /admin/users: Extend, End now and Change level.

POST /admin/access-grants/<action>   JSON from this site, admin only. action is extend, end or level. The
address travels in the body, not the path, so it never lands in a request log. Each change carries what the page
showed (the end date or the level), and a change made by someone else in the meantime is refused with 409.
End now also unticks JustData Authorized in HubSpot (hubspot_box.py).
Every change is stored in the grant's history with who made it and when.
"""
import logging

from flask import Blueprint, abort, jsonify

from justdata.main.access_grants import admission, hubspot_box, present, rules, store as grant_store
from justdata.main.access_request import config
from justdata.main.access_request.web import SERVER_TROUBLE, bad, clean_text, json_request
from justdata.main.auth import VALID_USER_TYPES, admin_required, get_current_user, login_required
from justdata.main.support import config as support_config

logger = logging.getLogger(__name__)

grants_admin_bp = Blueprint("access_grants_admin", __name__)

CHANGED_MESSAGE = "Someone else changed this access. Reload the page to see the current state."


@grants_admin_bp.before_request
def _known_environment_only():
    if not config.staff_pages_on():
        abort(404)


def _staff() -> dict:
    user = get_current_user() or {}
    return {"uid": user.get("uid"), "email": user.get("email")}


def _expect(data: dict, key: str):
    value = data.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


@grants_admin_bp.route("/admin/access-grants/<action>", methods=["POST"])
@login_required
@admin_required
def change(action):
    data, err = json_request()
    if err:
        return err
    if action not in ("extend", "end", "level"):
        return bad("Unknown action.", "", 404)
    email = support_config.valid_email(clean_text(data.get("email"), 254)).lower()
    if not email:
        return bad("Enter a full email address.", "email")
    now, staff = rules.now_utc(), _staff()
    try:
        store = grant_store.get_store()
        if action == "extend":
            days = data.get("days")
            if isinstance(days, bool) or days not in rules.LENGTH_CHOICES:
                return bad("Choose how long to extend access.", "days")
            outcome, grant = store.extend(email, days, staff, _expect(data, "expect_ends_at"), now)
        elif action == "end":
            outcome, grant = store.end_now(email, staff, _expect(data, "expect_ends_at"), now)
        else:
            level = data.get("level")
            if level not in rules.grantable_levels(VALID_USER_TYPES):
                return bad("Choose a level.", "level")
            outcome, grant = store.change_level(email, level, staff, data.get("expect_level"), now)
    except Exception as e:   # noqa: BLE001
        logger.warning("access grants: %s failed (%s)", action, type(e).__name__)
        return bad(SERVER_TROUBLE, "", 503)
    if outcome == grant_store.MISSING:
        return bad("There is no access grant for that address.", "", 404)
    if outcome == grant_store.CHANGED:
        return jsonify({"ok": False, "code": "changed", "error": CHANGED_MESSAGE}), 409
    logger.info("access grants: %s", action)
    out = {"ok": True, "grant": present.summary(grant, now)}
    if action == "end":   # both ways in close together
        try:
            result = admission.close_box(email)
        except Exception as e:   # noqa: BLE001 - access has ended; only the note that HubSpot is done was not saved
            logger.warning("access grants: HubSpot step not recorded (%s)", type(e).__name__)
            result = hubspot_box.FAILED
        out.update(hubspot=hubspot_box.MESSAGES[result], hubspot_failed=result == hubspot_box.FAILED)
    return jsonify(out)
