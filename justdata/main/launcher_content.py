"""Copy for the /apps launcher (spec 03): card descriptions, "Analysis years"
labels and the header line per access level.

Descriptions were checked against each app's README and code and approved by
Jad on 2026-10-07 (spec 03 audit). Do not add a claim an app cannot back up;
a card that overstates what an app does is a false positive.

Analysis years are what each app runs today, not what the platform holds
(that is the landing page's "What's inside"). Omit an app rather than guess.
"""

from justdata.shared.core.hmda_years import EARLIEST_HMDA_YEAR, LATEST_HMDA_YEAR
from justdata.shared.core.sod_years import sod_analysis_years
from justdata.apps.bizsight.config import BizSightConfig

APP_DESCRIPTIONS = {
    "lendsight": (
        "County- and tract-level reports on originated home loans by borrower "
        "income, race and ethnicity, and neighborhood income and minority share. "
        "Includes top lenders, market concentration and PDF, Excel and PowerPoint exports."
    ),
    "bizsight": (
        "County-level small business lending under the Community Reinvestment Act, "
        "by lender and by tract income. Shows how much credit reaches low- and "
        "moderate-income areas, with PDF, Excel and PowerPoint exports."
    ),
    "branchsight": (
        "Branch counts by bank and county over time, with each network's presence "
        "in low- and moderate-income and majority-minority tracts. Includes "
        "deposit-based market concentration and PDF, Excel and PowerPoint exports."
    ),
    "branchmapper": (
        "Interactive map of a bank's branches over census tract income and "
        "demographics, with branch changes from FDIC history."
    ),
    "mergermeter": (
        "Compares an acquiring and a target bank's mortgage lending, small business "
        "lending and branch networks across their assessment areas. Produces an "
        "Excel workbook for setting community benefit goals."
    ),
    "dataexplorer": (
        "Reports on mortgage lending in a metro area, or by one lender across every "
        "market it serves, drawn from HMDA with FDIC and Census background."
    ),
    "dotlender": "HMDA dot-density lending map with PDF canvas export.",
    "analytics": "Usage, performance and query volume across the platform.",
    "admin": "Manage users, access tiers and platform configuration.",
}

ANALYSIS_YEARS = {
    # Fixed in apps/lendsight/core.py although 2025 HMDA is loaded.
    # Workflow ticket 13229533844; update this label when it is fixed.
    "lendsight": "HMDA 2020 to 2024",
    # BizSight's window, from apps/bizsight/config.py SB_YEARS.
    "bizsight": f"CRA {BizSightConfig.SB_YEARS[0]} to {BizSightConfig.SB_YEARS[-1]}",
    # BranchSight's window, from shared/core/sod_years.py.
    "branchsight": f"FDIC SOD {sod_analysis_years()[0]} to {sod_analysis_years()[-1]}",
    # HMDA years are selectable (shared/core/hmda_years.py). Small business
    # years left off until verified.
    "mergermeter": f"HMDA {EARLIEST_HMDA_YEAR} to {LATEST_HMDA_YEAR}",
}

# Header line under "Apps", by the viewer's access level.
HEADER_LINES = {
    "staff": "You have staff access.",
    "tester": "Your account opens every tool below.",
    "free": ("You are signed in with free access. Tools marked Members open once "
             "your organization's membership is confirmed."),
}
