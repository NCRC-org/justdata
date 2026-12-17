"""The levels staff can grant, with a plain description of what each opens. The text is built from the access
overlay and the feature permissions, so it cannot drift from what the site does."""
from typing import List

from justdata.main.access_grants import rules
from justdata.main.access_request.web import clean_text
from justdata.main.account.content import ROLE_TITLES, plain_list
from justdata.main.auth import FEATURE_PERMISSIONS, VALID_USER_TYPES
from justdata.main.auth.access_overlay import TESTER_APPS

APP_NAMES = {"lendsight": "LendSight", "bizsight": "BizSight", "branchsight": "BranchSight",
             "dataexplorer": "DataExplorer"}


def _geography(perms: dict) -> str:
    limit, n = perms.get("geographic_limit"), perms.get("max_counties")
    if limit == "unlimited" or n is None:
        return "Any number of counties."
    many = "one county" if n == 1 else f"up to {n} counties"
    return f"The county reports take {many} at a time. DataExplorer takes a whole metro or more."


def describe(level: str) -> str:
    perms = FEATURE_PERMISSIONS[level]
    formats = [rules.EXPORT_NAMES.get(f, f) for f in perms.get("export_formats", [])]
    exports = f"Exports to {plain_list(formats)}." if formats else "No exports."
    apps = plain_list([APP_NAMES[a] for a in TESTER_APPS])
    return f"Opens {apps} during early access. {_geography(perms)} {exports}"


def options() -> List[dict]:
    """[{key, label, description}] for every level that can be granted."""
    return [{"key": t, "label": ROLE_TITLES.get(t, t), "description": describe(t)}
            for t in rules.grantable_levels(VALID_USER_TYPES)]


def parse_form(data: dict):
    """(form, (message, field)) for the approve form: level, length in days and the reason."""
    level = data.get("level")
    if level not in rules.grantable_levels(VALID_USER_TYPES):
        return None, ("Choose a level.", "level")
    days = data.get("days")
    if isinstance(days, bool) or days not in rules.LENGTH_CHOICES:
        return None, ("Choose how long access lasts.", "days")
    raw = data.get("reason")
    if isinstance(raw, str) and len(raw.strip()) > rules.REASON_MAX:
        return None, (f"Keep the reason to {rules.REASON_MAX} characters or fewer.", "reason")
    reason = clean_text(raw, rules.REASON_MAX)
    if not reason:
        return None, ("Say why this person is getting access.", "reason")
    return {"level": level, "days": days, "reason": reason}, None
