"""Methods by topic in BizSight, BranchSight and both DataExplorer reports (Jay, 2026-12-11; LendSight has its own test).

Each methods section has a heading per topic, with Sources, Definitions and Calculations under it, a contents list, and a
"Methods:" link under each table that jumps to the right heading. Every report counts all persons of all ages
as the population (Jay, 2026-12-11)."""
import re
from pathlib import Path

import pytest

APPS = Path(__file__).resolve().parents[2] / "justdata" / "apps"

# (name, methods partial, report template, expected number of links under tables and charts)
CASES = [
    ("bizsight", "bizsight/templates/partials/bizsight_methods.html", "bizsight/templates/partials/bizsight_report_template.html", 7),
    ("branchsight", "branchsight/templates/partials/branchsight_methods.html", "branchsight/templates/partials/branchsight_report_template.html", 5),
    ("dataexplorer-area", "dataexplorer/templates/partials/_de_area_methods.html", "dataexplorer/templates/area_report.html", 6),
    ("dataexplorer-lender", "dataexplorer/templates/partials/_lender_report_methodology.html", "dataexplorer/templates/lender_report.html", 3),
]
# Short topics that are a plain paragraph or list, with no Sources, Definitions or Calculations split.
PLAIN = {"methods-small-numbers", "methods-report-text", "methods-abbreviations"}


def read(rel):
    return (APPS / rel).read_text(encoding="utf-8")


def ids(html):
    return set(re.findall(r'\bid="([^"]+)"', html))


@pytest.mark.parametrize("name,methods_rel,report_rel,n_links", CASES, ids=[c[0] for c in CASES])
def test_topics_have_headings_and_labeled_parts(name, methods_rel, report_rel, n_links):
    methods = read(methods_rel)
    topics = re.findall(r'<section class="app-methods-topic" id="([^"]+)">(.*?)</section>', methods, re.S)
    assert len(topics) >= 5, name
    for topic_id, body in topics:
        assert re.search(r"<h4>[^<]+</h4>", body), f"{name}: {topic_id} has no heading"
        if topic_id not in PLAIN:
            assert re.search(r"<h5>(Sources|Definitions|Calculations|Notes)</h5>", body), f"{name}: {topic_id} has no labeled part"


@pytest.mark.parametrize("name,methods_rel,report_rel,n_links", CASES, ids=[c[0] for c in CASES])
def test_contents_list_covers_every_topic(name, methods_rel, report_rel, n_links):
    methods = read(methods_rel)
    toc = re.search(r'<nav class="app-methods-toc".*?</nav>', methods, re.S).group(0)
    topic_ids = re.findall(r'<section class="app-methods-topic" id="([^"]+)"', methods)
    in_toc = re.findall(r'href="#([^"]+)"', toc)
    assert sorted(in_toc) == sorted(topic_ids), (name, set(topic_ids) ^ set(in_toc))


@pytest.mark.parametrize("name,methods_rel,report_rel,n_links", CASES, ids=[c[0] for c in CASES])
def test_every_link_under_a_table_lands_on_a_heading(name, methods_rel, report_rel, n_links):
    report, methods_ids = read(report_rel), ids(read(methods_rel))
    assert len(re.findall(r'class="app-methods-link"', report)) == n_links, name
    links = re.findall(r'<a href="#(methods-[^"]+)"', report)
    assert links and all(l in methods_ids for l in links), (name, [l for l in links if l not in methods_ids])


def test_population_wording_matches_what_each_app_counts():
    area = " ".join(re.sub(r"<[^>]+>", "", read("dataexplorer/templates/partials/_de_area_methods.html")).split())
    assert "The population figures in this report count all persons of all ages who live in the area." in area
    assert "adult" not in area.lower()
    lend = " ".join(re.sub(r"<[^>]+>", "", read("lendsight/templates/partials/lendsight_methods.html")).split())
    assert "The population figures in this report count all persons of all ages who live in the area." in lend
    assert "adult" not in lend.lower()
    # The area report's own table title agrees with its methods.
    page = read("dataexplorer/templates/area_report.html")
    assert "Table 1: Population by race and ethnicity" in page and "Share of the population" in page
    assert "adult" not in page.lower()


def test_shared_styles_exist_for_the_contents_list_and_links():
    css = (APPS.parent / "shared" / "web" / "static" / "css" / "app.css").read_text(encoding="utf-8")
    for cls in (".app-methods-toc", ".app-methods-topic", ".app-methods-link", ".app-methods-body h6", "scroll-margin-top"):
        assert cls in css, cls
