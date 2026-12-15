"""NCRC report links used in narratives, prompts and report templates.

The one place these URLs live (Workflow 13277128272). When NCRC publishes a new
edition of a report, update its entry here: URL, title and last_checked.
tests/shared/test_ncrc_reports.py requests every URL and fails on anything but
a direct 200, so a moved or dead link fails CI.
"""

import html
import re
import threading
import time
from typing import NamedTuple, Optional


class NcrcReport(NamedTuple):
    key: str
    title: str
    url: str
    last_checked: str  # YYYY-MM-DD the URL last returned 200


NCRC_REPORTS = (
    NcrcReport("racial_wealth_gap", "The Racial Wealth Gap 1992 to 2022",
               "https://ncrc.org/the-racial-wealth-gap-1992-to-2022/", "2026-10-13"),
    NcrcReport("mortgage_market_series", "Mortgage Market Report Series",
               "https://ncrc.org/mortgage-market-report-series/", "2026-10-13"),
    NcrcReport("mortgage_market_part_1", "Part 1: Introduction to Mortgage Market Trends",
               "https://ncrc.org/mortgage-market-report-series-part-1-introduction-to-mortgage-market-trends/",
               "2026-10-13"),
    NcrcReport("mortgage_market_part_2", "Part 2: Lending Trends by Borrower and Neighborhood Characteristics",
               "https://ncrc.org/mortgage-market-report-series-part-2-lending-trends-by-borrower-and-neighborhood-characteristics/",
               "2026-10-13"),
    NcrcReport("mortgage_market_part_3", "Part 3: Native American and Hawaiian Lending",
               "https://ncrc.org/mortgage-market-report-series-part-3-native-american-and-hawaiian-lending/",
               "2026-10-13"),
    NcrcReport("mortgage_market_part_4", "Part 4: Mortgage Lending Across American Cities",
               "https://ncrc.org/mortgage-market-report-series-part-4-mortgage-lending-across-american-cities/",
               "2026-10-13"),
    NcrcReport("mortgage_market_part_5", "Part 5: Top 50 Home Purchase Lenders Analysis for 2024",
               "https://ncrc.org/mortgage-market-report-series-part-5-top-50-home-purchase-lenders-analysis-for-2024/",
               "2026-10-13"),
    NcrcReport("race_ethnicity_method", "NCRC's HMDA 2018 methodology: How to calculate race and ethnicity",
               "https://ncrc.org/ncrcs-hmda-2018-methodology-how-to-calculate-race-and-ethnicity/",
               "2026-12-15"),
    NcrcReport("loan_price_method", "NCRC's HMDA 2018 methodology: How to calculate loan price",
               "https://ncrc.org/ncrcs-hmda-2018-methodology-how-to-calculate-loan-price/",
               "2026-12-15"),
    NcrcReport("bank_branch_trends_search", "Bank Branch Trends, all quarters",
               "https://ncrc.org/?s=bank+branch+trends", "2026-12-15"),
    NcrcReport("mortgage_market_series_search", "Mortgage Market Series, all parts",
               "https://ncrc.org/?s=mortgage+market+series", "2026-12-15"),
    NcrcReport("cra", "Community Reinvestment Act", "https://ncrc.org/cra/", "2026-10-13"),
)

_BY_KEY = {r.key: r for r in NCRC_REPORTS}


def ncrc_report(key: str) -> NcrcReport:
    """The entry for key; a KeyError names a link that is not in the list."""
    return _BY_KEY[key]


def ncrc_report_url(key: str) -> str:
    return _BY_KEY[key].url


# ---- the newest post in a recurring NCRC series -------------------------------------
# NCRC publishes the branch trends each quarter and the mortgage market series in
# parts. Reports show the newest post, found on ncrc.org's public WordPress API, so
# nobody edits a link each quarter. If ncrc.org does not answer, the report links
# the search page for the series instead (the *_search entries above).

_API = "https://ncrc.org/wp-json/wp/v2/posts"
_SERIES = {
    # key: (search words, pattern the post title must match, search-page entry)
    "bank_branch_trends": ("bank branch trends", re.compile(r"bank branch trends", re.I),
                           "bank_branch_trends_search"),
    "mortgage_market_series": ("mortgage market series", re.compile(r"mortgage market (?:report )?series", re.I),
                               "mortgage_market_series_search"),
}
_FOUND_FOR = 6 * 3600       # seconds a found post is kept
_MISSED_FOR = 15 * 60       # seconds before trying again after a failure
_cache = {}
_lock = threading.Lock()


def _fetch_latest(key: str) -> Optional[dict]:
    import requests
    words, pattern, _ = _SERIES[key]
    resp = requests.get(_API, params={"search": words, "per_page": 20, "orderby": "date", "order": "desc",
                                      "_fields": "date,title,link"}, timeout=3,
                        headers={"User-Agent": "NCRC JustData link lookup"})
    resp.raise_for_status()
    for post in resp.json():
        title = html.unescape(((post.get("title") or {}).get("rendered") or "")).strip()
        if title and post.get("link") and pattern.search(title):
            return {"title": title, "url": post["link"], "date": (post.get("date") or "")[:10]}
    return None


def latest_publication(key: str) -> dict:
    """The newest ncrc.org post in a series: {"title", "url", "date", "search_url"}.
    title and url are empty when ncrc.org did not answer or has no match; search_url
    always works."""
    search_url = ncrc_report_url(_SERIES[key][2])
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] > now:
            return {**hit[1], "search_url": search_url}
    try:
        post = _fetch_latest(key)
    except Exception:  # a dead lookup must never break a report page
        post = None
    found = post or {"title": "", "url": "", "date": ""}
    with _lock:
        _cache[key] = (now + (_FOUND_FOR if post else _MISSED_FOR), found)
    return {**found, "search_url": search_url}
