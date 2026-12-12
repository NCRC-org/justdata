"""LendSight methods are organized by topic, and every table links to its topic (Jay, 2026-12-11).

Jay could not find where a figure came from (for example, whether the census population is all adults or all persons)
without reading through the whole methods text. The methods now have a heading per topic with Sources, Definitions and
Calculations under it, a contents list, and a "Methods:" link under each table that jumps to the right place."""
import html
import re
from pathlib import Path

PARTIALS = Path(__file__).resolve().parents[3] / "justdata" / "apps" / "lendsight" / "templates" / "partials"
METHODS = (PARTIALS / "lendsight_methods.html").read_text(encoding="utf-8")
REPORT = (PARTIALS / "lendsight_report_template.html").read_text(encoding="utf-8")


def flat(s):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def ids(html):
    return set(re.findall(r'\bid="([^"]+)"', html))


TOPICS = {
    "methods-loan-data": "Mortgage loan data (HMDA)",
    "methods-population": "Population data (Census)",
    "methods-income": "Income data (area median income and HUD)",
    "methods-neighborhoods": "Neighborhood data (census tracts)",
    "methods-race-ethnicity": "Race and ethnicity",
    "methods-lenders": "Lenders and market concentration",
    "methods-comparisons": "Comparisons and change over time",
    "methods-geography": "Geography notes (Connecticut)",
}


def test_each_topic_has_a_heading_and_labeled_parts():
    for topic_id, title in TOPICS.items():
        section = re.search(rf'<section class="app-methods-topic" id="{topic_id}">(.*?)</section>', METHODS, re.S)
        assert section, topic_id
        body = section.group(1)
        assert f"<h4>{title}</h4>" in body, topic_id
        parts = re.findall(r"<h5>(Sources|Definitions|Calculations)</h5>", body)
        assert parts, f"{topic_id} has no Sources, Definitions or Calculations heading"
    assert "<h5>Sources</h5>" in re.search(r'id="methods-population">(.*?)</section>', METHODS, re.S).group(1)


def test_contents_list_links_every_topic():
    toc = re.search(r'<nav class="app-methods-toc".*?</nav>', METHODS, re.S).group(0)
    for topic_id in list(TOPICS) + ["methods-report-text", "methods-abbreviations"]:
        assert f'href="#{topic_id}"' in toc, topic_id
        assert f'id="{topic_id}"' in METHODS


def test_population_section_says_who_is_counted():
    who = re.search(r'<h6 id="methods-population-who">.*?</h6>\s*<p>(.*?)</p>', METHODS, re.S)
    assert who, "the 'who is counted' heading is missing"
    text = flat(who.group(1))
    assert "all persons of all ages" in text and "not limited to adults" in text and "not households" in text
    assert "B01003" in text and "B03002" in text and "P005" in text


def test_every_methods_link_under_a_table_lands_on_a_real_heading():
    links = re.findall(r'<a href="#(methods-[^"]+)"', REPORT)
    assert len(re.findall(r'class="app-methods-link"', REPORT)) == 8          # one under each of the eight tables and charts
    assert links and all(l in ids(METHODS) for l in links), [l for l in links if l not in ids(METHODS)]
    for must in ("methods-population-who", "methods-metro-income", "methods-borrower-income", "methods-tract-income",
                 "methods-tract-quartiles", "methods-hhi", "methods-lenders", "methods-race-ethnicity"):
        assert must in links, must


def test_the_original_definitions_and_calculations_are_still_there():
    text = flat(METHODS)
    for phrase in (
        "Completed mortgage loans where action taken = 1",
        "at or below 80% of Area Median Family Income (AMFI)",
        "HHI < 1,500: Low concentration",
        "Calculate the 25th, 50th, and 75th percentiles",
        "Code 5: White",
        "per LEI, the lender's Legal Entity Identifier",
        "Change = Last Year Share",
        "Majority-Minority Census Tract (MMCT)",
        "Planning region",
    ):
        assert phrase in text, phrase
    for dynamic in ("lsCensusSourceText", "lsLmiMethods", "lsMetroCounties", "lsQuartiles", "lsVersion"):
        assert f'id="{dynamic}"' in METHODS                # filled in by ls_report.js


def test_metro_income_heading_always_has_a_sentence_under_it():
    block = re.search(r'<h6 id="methods-metro-income">.*?</h6>\s*<p>(.*?)</p>', METHODS, re.S)
    assert block and "area median family income" in flat(block.group(1)) and "metro area" in flat(block.group(1))
