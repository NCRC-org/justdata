"""The progress page's "Reload this page" link must be hidden until a run is stuck.

Source-level check only: no browser is run. The link carries the hidden attribute, and
a class rule that sets display (.back-link) would override it, so the page needs a
[hidden] rule that wins.
"""
import re
from pathlib import Path

PAGE = Path(__file__).resolve().parents[3] / "justdata" / "apps" / "dataexplorer" / "templates" / "area_report_progress.html"


def _page():
    return PAGE.read_text(encoding="utf-8")


def test_reload_link_starts_hidden():
    assert re.search(r'<a [^>]*id="reloadLink"[^>]*\shidden[\s>]', _page())


def test_hidden_attribute_wins_over_the_display_rules():
    css = re.search(r"<style>(.*?)</style>", _page(), re.S).group(1)
    assert re.search(r"\[hidden\]\s*\{[^}]*display:\s*none\s*!important", css)
    assert "display: inline-block" in css       # the rule the hidden rule has to beat


def test_every_hidden_element_on_the_page_is_covered():
    page = _page()
    body = page.split("<body>", 1)[1]
    markup = body.split("<script", 1)[0]
    hidden_ids = re.findall(r'<[^>]*id="(\w+)"[^>]*\shidden[\s>]', markup)
    assert hidden_ids == ["reloadLink"]
