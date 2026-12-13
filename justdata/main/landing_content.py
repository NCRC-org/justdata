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
