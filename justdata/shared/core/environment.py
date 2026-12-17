"""Which JustData site this is, and the choices that follow from it.

JUSTDATA_ENV is set for each Cloud Run service by the deploy workflow: testing
(justdata-testing), staging (justdata-test) or production (justdata.org). Ask
here instead of comparing the name in a module, so a new site is set up once.
"""
import os

# BigQuery dataset (justdata-ncrc) for saved reports, usage rows and refused
# sign-ins. Each site has its own, so early access users never write to the tables
# justdata.org reads. Account deletion clears every dataset listed here.
CACHE_DATASETS = {"testing": "cache_testing", "staging": "cache_staging", "production": "cache"}

# Where the two early access sites are, for a link from one to the other.
SITE_URLS = {"testing": "https://justdata-testing-854699313651.us-east1.run.app/",
             "staging": "https://justdata-test-854699313651.us-east1.run.app/"}

# Sites that can admit early access users. Production is left out on purpose: no
# setting turns this on for justdata.org (Jay, 2026-12-17).
_EARLY_ACCESS_SITES = ("testing", "staging")


def site_name() -> str:
    """testing, staging or production; '' for a local run. Read at call time."""
    return (os.getenv("JUSTDATA_ENV") or "").strip()


def cache_dataset() -> str:
    """This site's dataset. An unnamed site uses the live one, as it always has."""
    return CACHE_DATASETS.get(site_name(), "cache")


def access_grants_admit() -> bool:
    """Whether an access grant (an approved access request) can admit someone without the HubSpot box.
    Always on testing. On staging only while the request form is on there; until then the box is the only
    way in (Jay, 2026-12-17)."""
    site = site_name()
    if site == "testing":
        return True
    return site == "staging" and (os.getenv("ACCESS_REQUEST_ENABLED") or "").strip().lower() in ("1", "true", "yes")


def is_early_access_site() -> bool:
    """Every sign-in is checked against the early access list, and people on it can
    open the early access apps. Always on for testing. On staging it needs
    EARLY_ACCESS_SITE=true; without it staging stays staff only."""
    site = site_name()
    if site not in _EARLY_ACCESS_SITES:
        return False
    return site == "testing" or (os.getenv("EARLY_ACCESS_SITE") or "").strip().lower() == "true"
