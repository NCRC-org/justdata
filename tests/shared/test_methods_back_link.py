"""A way back from the methods (Jay, 2026-12-11).

Clicking a "Methods:" link under a report table jumps to a heading in the methods. js/methods_links.js remembers where the
reader was and shows a "Back to <table>" button that returns them there. It is loaded on the five report pages."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "justdata"
JS = (ROOT / "shared/web/static/js/methods_links.js").read_text(encoding="utf-8")
CSS = (ROOT / "shared/web/static/css/app.css").read_text(encoding="utf-8")
PAGES = [
    "apps/lendsight/templates/lendsight_analysis.html",
    "apps/bizsight/templates/bizsight_analysis.html",
    "apps/branchsight/templates/branchsight_analysis.html",
    "apps/dataexplorer/templates/area_report.html",
    "apps/dataexplorer/templates/lender_report.html",
]


def test_script_loads_on_all_five_report_pages():
    for rel in PAGES:
        html = (ROOT / rel).read_text(encoding="utf-8")
        assert html.count('{% include "partials/methods_links_script.html" %}') == 1, rel
    partial = (ROOT / "shared/web/templates/partials/methods_links_script.html").read_text(encoding="utf-8")
    assert "js/methods_links.js" in partial


def test_script_remembers_the_spot_and_returns_to_it():
    assert "window.pageYOffset" in JS and "window.scrollTo(0, s.y)" in JS          # exact spot saved and restored
    assert "a[href^=\"#methods-\"]" in JS and "app-methods-body" in JS            # only links into the methods, from outside them
    assert "'Back to ' + label" in JS and "Back to where you were" in JS          # labeled with the table, with a fallback
    assert "key === 'Escape'" in JS and "history.replaceState" in JS              # Esc dismisses, the hash is cleared on return
    assert "focus({ preventScroll: true })" in JS                                # focus goes back to the link they used
    assert "innerHTML" not in JS                                                  # text only, never markup


def test_back_button_styles_keep_clear_of_the_chat_and_print():
    block = re.search(r"\.app-methods-back \{.*?\}", CSS, re.S).group(0)
    assert "position: fixed" in block and "left: var(--s-4)" in block              # bottom left; the chat button sits bottom right
    assert "safe-area-inset-bottom" in CSS and "@media print { .app-methods-back { display: none; } }" in CSS
    assert ".app-methods-back { min-height: 44px; }" in CSS                            # touch target
