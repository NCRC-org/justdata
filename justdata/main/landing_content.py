"""Facts shown on the public landing page ("/"): the "What's inside" data
inventory.

Every value here was checked against the code and BigQuery on 2026-10-07
(spec 02 audit, L5 Projects/JustData Frontend Specs/02-landing-page). Do not
add a row or a figure that has not been verified the same way; if a value
cannot be confirmed, leave it out. HMDA and SOD years are read from
shared/core/hmda_years.py and shared/core/sod_years.py so they move with the
platform's own settings.
"""

from justdata.shared.core.hmda_years import EARLIEST_HMDA_YEAR, LATEST_HMDA_YEAR
from justdata.shared.core.sod_years import SOD_EARLIEST_YEAR, SOD_LATEST_YEAR
from justdata.apps.bizsight.config import BizSightConfig

# FDIC Summary of Deposits as BranchSight queries it: branchsight.sod_legacy
# (earlier years) plus branchsight.sod (the latest year). DataExplorer reads
# only branchsight.sod; see Workflow ticket 13229492694.
SOD_FIRST_YEAR, SOD_LAST_YEAR = SOD_EARLIEST_YEAR, SOD_LATEST_YEAR

# CRA small business years BizSight's analysis runs: its config window
# (apps/bizsight/config.py SB_YEARS). Ticket 13229487819.
CRA_SB_FIRST_YEAR, CRA_SB_LAST_YEAR = BizSightConfig.SB_YEARS[0], BizSightConfig.SB_YEARS[-1]


def _span(first, last):
    return f"{first} to {last}"


DATA_INVENTORY = (
    {"name": "HMDA mortgage records", "vintage": _span(EARLIEST_HMDA_YEAR, LATEST_HMDA_YEAR)},
    {"name": "FDIC Summary of Deposits", "vintage": _span(SOD_FIRST_YEAR, SOD_LAST_YEAR)},
    {"name": "CRA small business lending", "vintage": _span(CRA_SB_FIRST_YEAR, CRA_SB_LAST_YEAR)},
    # No year: the apps use different ACS vintages today. Ticket 13229522646.
    {"name": "Census ACS tract demographics", "vintage": "5-year estimates"},
)

NUMBER_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def count_words(n):
    """NCRC style: spell out one to nine, figures for 10 and up."""
    return NUMBER_WORDS[n] if 0 <= n < 10 else str(n)


_AP_MONTHS = ("Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec.")


def citation_text(now=None) -> str:
    """The citation for JustData as a whole (Jay, 2026-12-13), not for one app:
    "National Community Reinvestment Coalition. JustData. Washington, DC: NCRC, 2026.
    https://justdata.org. Accessed Dec. 13, 2026." The date is today's, Eastern time, in AP style."""
    from datetime import datetime, timezone
    now = now or datetime.now(timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        today = now.astimezone(ZoneInfo("America/New_York"))
    except Exception:
        from datetime import timedelta
        today = now.astimezone(timezone(timedelta(hours=-5)))
    return (f"National Community Reinvestment Coalition. JustData. Washington, DC: NCRC, {today.year}. "
            f"https://justdata.org. Accessed {_AP_MONTHS[today.month - 1]} {today.day}, {today.year}.")


# ---------------------------------------------------------------------------
# Search and assistant readability (2026-12-17). The homepage, its meta tags
# and its JSON-LD all read from the values below, so people and machines get
# the same text. Add nothing here that is not already a verified fact above or
# in shared/web/registry.py.
# ---------------------------------------------------------------------------

PAGE_TITLE = "JustData: Mortgage Lending, Small Business Lending and Bank Branch Data | NCRC"

SITE_SUMMARY = (
    "JustData turns federal mortgage, small business and branch records "
    "into analysis that holds up in a hearing, a newsroom or a negotiation."
)

META_DESCRIPTION = (
    "JustData from the National Community Reinvestment Coalition shows who lends, where and to whom. "
    "Reports cover mortgage lending, small business lending and bank branches. "
    "Available to NCRC members and select partners, and on request to journalists, "
    "regulators and financial industry professionals."
)

# The one statement of who can use JustData. The request page reuses it.
ACCESS_STATEMENT = (
    "JustData is available to NCRC members and select partners. "
    "Access is also available on request to journalists, regulators and financial industry professionals. "
    "Reports require an account."
)

PUBLISHER = {"name": "National Community Reinvestment Coalition", "short": "NCRC", "url": "https://ncrc.org"}

# How each tool's registry purpose reads after its name. Wording only; the facts
# (purpose, sources, question) come from the nav registry.
_TOOL_VERBS = {"lendsight": "shows", "bizsight": "shows", "branchsight": "shows", "dataexplorer": "lets you"}


def _join(items):
    """AP style list, no Oxford comma."""
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def public_tools():
    """The report tools the homepage lists, read from the nav registry
    (non-staff groups, tools with a landing question)."""
    from justdata.shared.web.registry import NAV_GROUPS
    tools = []
    for group in NAV_GROUPS:
        if group.label and not group.staff_only:
            for item in group.items:
                if item.question:
                    purpose = item.purpose.rstrip(".")
                    verb = _TOOL_VERBS.get(item.key, "shows")
                    purpose = purpose[0].lower() + purpose[1:]
                    tools.append({
                        "key": item.key,
                        "name": item.name,
                        "url": item.url,
                        "premium": item.premium,
                        "sentence": f"{item.name} {verb} {purpose}.",
                        "sources": f"It uses {_join(item.sources)} data.",
                        "question": item.question,
                    })
    return tuple(tools)


def data_sentence() -> str:
    """The data the platform holds, with the years in DATA_INVENTORY."""
    parts = [f"{row['name']}, {row['vintage']}" if row["vintage"][:1].isdigit() else f"{row['name']} ({row['vintage']})"
             for row in DATA_INVENTORY]
    return "Data in JustData: " + "; ".join(parts) + "."


def _safe_json(data) -> str:
    """JSON that is safe inside a script tag: no raw <, > or & and no line separators."""
    import json
    return (json.dumps(data, ensure_ascii=False, indent=2)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def json_ld(base_url: str, request_url: str = "") -> str:
    """Schema.org JSON-LD for the homepage, from the same data as the visible text.
    request_url is the access request address, passed only when that flow is on."""
    base = base_url.rstrip("/")
    publisher = {"@type": "Organization", "name": PUBLISHER["name"], "alternateName": PUBLISHER["short"],
                 "url": PUBLISHER["url"]}
    page = {"@type": "WebPage", "@id": f"{base}/#webpage", "url": f"{base}/", "name": PAGE_TITLE,
            "description": f"{META_DESCRIPTION} {ACCESS_STATEMENT}", "isPartOf": {"@id": f"{base}/#website"}}
    if request_url:
        page["significantLink"] = request_url
    graph = [
        publisher,
        {"@type": "WebSite", "@id": f"{base}/#website", "name": "JustData", "url": f"{base}/",
         "description": SITE_SUMMARY, "publisher": publisher},
        page,
    ]
    for tool in public_tools():
        graph.append({
            "@type": "SoftwareApplication", "name": tool["name"], "url": f"{base}{tool['url']}",
            "description": f"{tool['sentence']} {tool['sources']} Example question: {tool['question']}",
            "publisher": publisher,
        })
    return _safe_json({"@context": "https://schema.org", "@graph": graph})
