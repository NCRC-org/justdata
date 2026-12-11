"""The home page hero: the headline, with the lead line beside it (Jay, 2026-12-11)."""
from tests.core.test_support_chat import sign_in
from tests.core.test_support_contact import client, doors  # noqa: F401  (fixtures)

LEAD = "Pick a report, choose a county and years, and get analysis you can cite in a hearing, a newsroom or a negotiation."


def test_hero_has_the_two_line_headline_and_the_lead_in_the_side_column(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    html = client.get("/").get_data(as_text=True)
    hero = html.split('id="home-hero-h"', 1)[1].split("</section>", 1)[0]
    assert "See who lends,<br>where and to whom." in hero
    side = hero.split('id="homeHeroSide"', 1)[1]
    assert LEAD in side                                    # shows whenever the early access note is closed
    assert hero.count(LEAD) == 1
    assert "a research platform from NCRC" not in html


def test_lead_line_is_there_without_early_access(client, doors):
    sign_in(client, user_type="admin")                     # not the testing deploy: staff see the home page
    html = client.get("/").get_data(as_text=True)
    assert LEAD in html and 'id="homeHeroSide"' in html
    assert "eaNote" not in html


def test_county_reports_label_is_kept_for_screen_readers_only(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    html = client.get("/").get_data(as_text=True)
    assert '<p class="home-app-label"><span class="visually-hidden">County reports</span></p>' in html
