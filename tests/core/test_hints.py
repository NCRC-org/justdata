"""Question-mark hints beside the AI mark, the market concentration score and the DataExplorer asterisk."""
import re
from pathlib import Path

import pytest

from tests.core.test_support_chat import sign_in
from tests.core.test_support_contact import client, doors  # noqa: F401  (fixtures)

REPO = Path(__file__).resolve().parents[2]
STATIC = REPO / "justdata" / "shared" / "web" / "static"
FAQ = REPO / "justdata" / "shared" / "web" / "templates" / "partials" / "early_access_faq.html"

AI_HINT = "Code writes most of this text from the data. AI arranged the sentences or wrote the short explanation."
HHI_HINT = "Below 1,500 is low, 1,500 to 2,500 is moderate and above 2,500 is high."


@pytest.mark.parametrize("path", ["/lendsight/", "/bizsight/", "/branchsight/"])
def test_county_reports_carry_the_hints_on_the_testing_deploy(client, doors, path):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    sign_in(client, user_type="tester")
    html = client.get(path).get_data(as_text=True)
    assert AI_HINT in html and HHI_HINT in html
    assert "js/hints.js" in html
    assert 'aria-label="What does this mean?"' in html


@pytest.mark.parametrize("path", ["/lendsight/", "/bizsight/", "/branchsight/"])
def test_no_hints_outside_the_testing_deploy(client, doors, path):
    sign_in(client, user_type="admin")
    html = client.get(path).get_data(as_text=True)
    assert "jd-hint" not in html and "hints.js" not in html


def test_dataexplorer_lender_report_has_the_asterisk_hint_next_to_its_legend():
    html = (REPO / "justdata/apps/dataexplorer/templates/lender_report.html").read_text(encoding="utf-8")
    legend = html.split('class="de-legend"', 1)[1].split("</p>", 1)[0]
    assert "partials/app_hint.html" in legend and "An asterisk marks a share that is lower than peers" in legend


def test_concentration_hint_matches_every_methods_section():
    for app in ("lendsight", "bizsight", "branchsight"):
        methods = (REPO / f"justdata/apps/{app}/templates/partials/{app}_methods.html").read_text(encoding="utf-8")
        assert "HHI &lt; 1,500: Low concentration" in methods and "HHI 1,500-2,500: Moderate" in methods and "HHI &gt; 2,500: High" in methods


def test_assets_are_served_and_small(client, doors):
    assert client.get("/static/js/hints.js").status_code == 200
    assert len((STATIC / "js" / "hints.js").read_text(encoding="utf-8").splitlines()) < 500


def test_faq_leads_with_the_ai_section_and_leaves_out_cost_and_storage():
    text = FAQ.read_text(encoding="utf-8")
    body = text.split("#}", 1)[1]
    headings = re.findall(r"<h3>(.*?)</h3>", body)
    assert headings[0] == "AI in these reports"
    for q in ("What is AI doing in these reports?", "What is AI not doing?", "How can I tell AI text from the rest?"):
        assert q in body
    lowered = body.lower()
    for left_out in ("cost", "price", "free", "90 days", "how long are reports", "stored"):
        assert left_out not in lowered, left_out
    assert "—" not in body and "–" not in body       # no dashes in the wording


def test_touch_screens_get_large_targets_and_phones_get_16px_text_boxes():
    css = (STATIC / "css" / "early-access.css").read_text(encoding="utf-8") + (STATIC / "css" / "tour.css").read_text(encoding="utf-8")
    assert "@media (pointer: coarse)" in css
    assert re.search(r"\.jd-hint \{ min-width: 44px; min-height: 44px", css)
    assert re.search(r"\.ea-dialog textarea[^}]*font-size: 16px", css)
    assert "env(safe-area-inset-bottom" in css                 # offer card clears a phone's home bar
