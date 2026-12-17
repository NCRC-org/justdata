"""The overview a reader can follow, and each table on the same page as its
narrative (Jay, 2026-12-07)."""
from io import BytesIO

import pymupdf
from reportlab.lib.pagesizes import letter
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table
from reportlab.lib.styles import getSampleStyleSheet

from justdata.apps.lendsight.analysis import _place, overview_intro, overview_total_claim
from justdata.apps.lendsight import pdf_report
from justdata.shared.analysis.narrative.facts import Fact, FactSet


def facts(a=7856, b=5028, direction="down"):
    fs = FactSet("lendsight", _place(["Baltimore city, Maryland"]), [2021, 2025])
    fs.add(Fact("race.total.2021", "Total loans, 2021", a, f"{a:,}", "count", (2021,)))
    fs.add(Fact("race.total.2025", "Total loans, 2025", b, f"{b:,}", "count", (2025,)))
    fs.add(Fact("race.total.change", "Total loans, change", (b - a) / a * 100, "-36.0%", "pct", (2021, 2025),
                direction=direction))
    return fs


def test_an_independent_city_reads_as_a_city():
    assert _place(["Baltimore city, Maryland"]) == "Baltimore City, Maryland"
    assert _place(["Carson City, Nevada"]) == "Carson City, Nevada"


def test_the_intro_says_what_the_report_covers_and_where_the_figures_come_from():
    text = overview_intro(facts())
    assert text.startswith("This report describes home mortgage lending in Baltimore City, Maryland, from 2021 "
                           "through 2025.")
    assert "Home Mortgage Disclosure Act (HMDA)" in text and "Census Bureau" in text
    assert "called originations" in text


def test_the_headline_is_a_whole_percentage():
    first = overview_total_claim(facts()).variants[0]
    assert first.startswith("Between 2021 and 2025, mortgage loan originations in Baltimore City, Maryland, "
                            "fell 36%. The number dropped every year.")
    assert "7,856" not in first


def test_every_year_only_when_the_total_moved_every_year():
    assert "every year" not in overview_total_claim(facts(direction=None)).variants[0]


def test_a_rise_reads_as_a_rise():
    assert "rose 25%" in overview_total_claim(facts(a=4000, b=5000, direction=None)).variants[0]


def _pages_with(pdf_bytes, needle):
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    return [i for i, page in enumerate(doc) if needle in page.get_text()]


def _build(story):
    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=letter, leftMargin=46.8, rightMargin=46.8,
                      topMargin=40, bottomMargin=40).build(story)
    return buf.getvalue()


def _narrative(*paragraphs):
    text = "\n\n".join(paragraphs)
    return pdf_report._ai_narrative_block(text, ai=True, explanation="EXPLAINED " + "plain words " * 40)


def _group(rows, *paragraphs):
    style = getSampleStyleSheet()["BodyText"]
    table = Table([["TABLEROW", "1"]] * rows)
    return [Paragraph("HEADING", style), table, Paragraph("Source: HMDA data", style)] + _narrative(*paragraphs), table


def test_a_table_moves_with_the_start_of_its_narrative():
    flow, table = _group(12, "FIRSTPARA " + "words " * 60, "SECONDPARA " + "words " * 60)
    pdf = _build([Spacer(1, 560)] + pdf_report._on_one_page(flow, table))
    assert _pages_with(pdf, "TABLEROW") == _pages_with(pdf, "FIRSTPARA") == [1]


def test_nothing_shrinks_a_long_narrative_carries_on_at_full_size():
    flow, table = _group(25, *["PARA%d " % i + "words " * 120 for i in range(6)])
    pdf = _build(pdf_report._on_one_page(flow, table))
    assert _pages_with(pdf, "TABLEROW") == _pages_with(pdf, "PARA0") == [0]
    assert _pages_with(pdf, "PARA5")[0] > 0              # carried on, not squeezed onto page one
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    sizes = {round(s["size"], 1) for page in doc for b in page.get_text("dict")["blocks"]
             for line in b.get("lines", []) for s in line["spans"] if "words" in s["text"]}
    assert len(sizes) == 1                               # every paragraph at one size: none scaled


def test_the_closing_note_never_stands_alone():
    pieces = _narrative("ONE " + "words " * 20, "TWO " + "words " * 20)
    assert len(pieces) == 3                              # two paragraphs and the explanation
