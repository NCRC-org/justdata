"""The newest post in an NCRC series, with a search link when ncrc.org does not answer."""

import pytest

from justdata.shared import ncrc_reports as nr


@pytest.fixture(autouse=True)
def _fresh_cache():
    nr._cache.clear()
    yield
    nr._cache.clear()


def test_newest_matching_post_wins(monkeypatch):
    posts = [
        {"date": "2026-12-01T00:00:00", "title": {"rendered": "Something else"}, "link": "https://ncrc.org/x/"},
        {"date": "2026-10-26T00:00:00", "title": {"rendered": "Bank Branch Trends for 2026 (3rd quarter): A &#8211; B"},
         "link": "https://ncrc.org/q3/"},
        {"date": "2026-07-27T00:00:00", "title": {"rendered": "Bank branch trends for 2026 (2nd quarter)"},
         "link": "https://ncrc.org/q2/"},
    ]

    class Resp:
        def raise_for_status(self): pass
        def json(self): return posts

    monkeypatch.setattr("requests.get", lambda *a, **k: Resp())
    got = nr.latest_publication("bank_branch_trends")
    assert got["url"] == "https://ncrc.org/q3/"
    assert got["title"] == "Bank Branch Trends for 2026 (3rd quarter): A – B"
    assert got["date"] == "2026-10-26"
    assert got["search_url"] == nr.ncrc_report_url("bank_branch_trends_search")


def test_failure_gives_the_search_link_only_and_retries_later(monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("down")

    monkeypatch.setattr("requests.get", boom)
    got = nr.latest_publication("mortgage_market_series")
    assert got["url"] == "" and got["title"] == ""
    assert got["search_url"] == nr.ncrc_report_url("mortgage_market_series_search")
    expires, _ = nr._cache["mortgage_market_series"]
    assert expires - nr.time.time() <= nr._MISSED_FOR


def test_a_found_post_is_cached(monkeypatch):
    calls = []

    class Resp:
        def raise_for_status(self): pass
        def json(self):
            return [{"date": "2026-12-09T00:00:00", "title": {"rendered": "2026 NCRC Mortgage Market Series — Part 4"},
                     "link": "https://ncrc.org/p4/"}]

    monkeypatch.setattr("requests.get", lambda *a, **k: calls.append(1) or Resp())
    nr.latest_publication("mortgage_market_series")
    nr.latest_publication("mortgage_market_series")
    assert len(calls) == 1
