"""Landing page at "/" (spec 02)."""

import time
import re
from pathlib import Path

import pytest

PARTIALS = sorted((Path(__file__).resolve().parents[2]
                   / "justdata/shared/web/templates/partials").glob("home_*.html"))
RESTRICTED_MARKER = 'alt="NCRC - National Community Reinvestment Coalition"'


@pytest.fixture
def platform_app():
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    return app


def _home(app, user_type, signed_in=True):
    client = app.test_client()
    with client.session_transaction() as s:
        s["user_type"] = user_type
        if signed_in:
            s["firebase_user"] = {"tester_checked_at": int(time.time()), "uid": "t", "email": "t@example.org", "email_verified": True}
    resp = client.get("/")
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


@pytest.mark.parametrize("user_type,signed_in,expected,absent", [
    # Signed out, the hero offers only Create an account; Sign in is in the
    # header and on the app cards (Jay, 2026-12-03).
    ("public_anonymous", False, ["Create an account"], ["Sign in", "Open the apps", "Request member access"]),
    ("public_registered", True, ["Request member access"], ["Open the apps", "Create an account"]),
    # Viewers who can open apps get their way in on the app cards, not the hero.
    ("member", True, [], ["Open the apps", "Create an account", "Request member access", "Sign in"]),
    ("non_member_org", True, [], ["Open the apps", "Create an account", "Request member access", "Sign in"]),
])
def test_testing_landing_cta_matches_viewer(platform_app, monkeypatch, user_type, signed_in, expected, absent):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    html = _home(platform_app, user_type, signed_in)
    assert RESTRICTED_MARKER not in html
    # The shell header carries its own sign-in and member-request controls,
    # so check the hero's calls to action only.
    hero = re.search(r'<section class="[^"]*home-hero.*?</section>', html, re.S).group(0)
    for text in expected:
        assert text in hero, text
    for text in absent:
        assert text not in hero, text


def test_landing_renders_no_unverified_claims(platform_app, monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    html = _home(platform_app, "public_anonymous", signed_in=False)
    for dropped in ("100%", "no licensed", "merger applications", "#methodology"):
        assert dropped not in html


def _section(html, section_id):
    start = html.index(f'id="{section_id}"')
    return html[start:html.index("</section>", start)]


@pytest.mark.parametrize("user_type,signed_in,button", [
    ("public_anonymous", False, "Sign in to start a report"),
    ("public_registered", True, "Request access to run reports"),
    ("member", True, "Start a LendSight report"),
])
def test_landing_app_cards_are_the_three_reports_and_the_premium_card(platform_app, monkeypatch, user_type, signed_in, button):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    html = _home(platform_app, user_type, signed_in)
    cards = _section(html, "apps")
    assert re.findall(r'data-card="([a-z]+)"', cards) == ["lendsight", "bizsight", "branchsight", "dataexplorer"]
    assert button in cards
    assert 'id="roster"' not in html and "MergerMeter" not in html
    for gone in ('id="platformStats"', 'class="home-q"', "Go to the launcher", "All apps →"):
        assert gone not in html
    assert ("DataExplorer covers a metro area or a lender across every market it serves." in cards) == (user_type == "member")


@pytest.mark.parametrize("user_type,groups", [
    ("staff", ["Staff tools"]),
    ("senior_executive", ["Staff tools"]),
    ("admin", ["Staff tools", "Admin tools"]),
])
def test_landing_staff_band_shows_only_the_groups_the_viewer_can_open(platform_app, monkeypatch, user_type, groups):
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    html = _home(platform_app, user_type)
    band = _section(html, "roster")
    assert "More tools for NCRC staff" in band
    assert re.findall(r'class="home-roster-group-label">([^<]+)<', band) == groups
    assert 'data-card="mergermeter"' in band and 'data-card="branchmapper"' in band
    assert ('data-card="analytics"' in band) == (user_type in ("admin", "senior_executive"))
    # The report apps stay on the cards above, not in the staff band.
    assert 'data-card="lendsight"' not in band


def test_landing_has_no_icons_and_small_partials():
    for path in PARTIALS:
        text = path.read_text()
        assert "data-lucide" not in text, path.name
        assert not re.search(r"\bfa-", text), path.name
        assert len(text.splitlines()) < 150, path.name


def test_landing_is_the_short_page_jay_chose(platform_app, monkeypatch):
    """Hero, report cards, a three-label audience row, the citation and the funding ask (Jay, 2026-12-13)."""
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    html = _home(platform_app, "public_anonymous", signed_in=False)
    who = html[html.index('aria-labelledby="home-who-h"'):]
    who = who[:who.index("</section>")]
    assert "Built for" in who
    assert re.findall(r"<h3>([^<]+)</h3>", who) == ["Researchers and advocates", "Journalists and regulators",
                                                    "Industry representatives"]
    cited = _section(html, "cited")
    citation = re.search(r'id="homeCitation"[^>]*>([^<]+)<', cited).group(1)
    assert re.fullmatch(r"National Community Reinvestment Coalition\. JustData\. Washington, DC: NCRC, \d{4}\. "
                        r"https://justdata\.org\. Accessed \S+ \d{1,2}, \d{4}\.", citation)
    assert not any(app in citation for app in ("LendSight", "BizSight", "BranchSight", "DataExplorer"))
    assert "data-copy-citation" in cited and "home_cite.js" in html
    assert "Help us expand JustData" in cited and 'href="https://ncrc.org/contact/"' in cited
    assert "How to cite" in re.search(r'<section class="[^"]*home-hero.*?</section>', html, re.S).group(0)
    for gone in ("What&#39;s inside", "What's inside", "Public data, public power", "How it works"):
        assert gone not in html


def test_citation_names_justdata_with_an_ap_style_eastern_date():
    from datetime import datetime, timezone
    from justdata.main.landing_content import citation_text
    assert citation_text(datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)) == (
        "National Community Reinvestment Coalition. JustData. Washington, DC: NCRC, 2026. "
        "https://justdata.org. Accessed Dec. 13, 2026.")
    assert citation_text(datetime(2026, 9, 5, 15, 0, tzinfo=timezone.utc)).endswith("Accessed Sept. 5, 2026.")
    assert citation_text(datetime(2026, 3, 20, 15, 0, tzinfo=timezone.utc)).endswith("Accessed March 20, 2026.")
    # 3 am UTC on the 1st is still the evening of the 28th in New York
    assert citation_text(datetime(2027, 3, 1, 3, 0, tzinfo=timezone.utc)).endswith("Accessed Feb. 28, 2027.")
