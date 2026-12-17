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
    assert "window.pageYOffset" in JS and "window.scrollTo({ top: y" in JS          # exact spot saved and restored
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


def _node_run(script: str):
    import json
    import shutil
    import subprocess
    if not shutil.which("node"):
        import pytest
        pytest.skip("node not installed")
    path = json.dumps(str(ROOT / "shared/web/static/js/methods_links.js"))
    harness = """
var handlers = {}, doc = { top: 0 }, scrolls = [], pending = [];
globalThis.Node = { DOCUMENT_POSITION_FOLLOWING: 4 };
var created = [];
globalThis.document = {
  addEventListener: function (t, f, cap) { handlers[t] = { fn: f, capture: !!cap }; },
  createElement: function () { var el = { hidden: false, children: [], setAttribute: function () {}, appendChild: function (c) { this.children.push(c); },
    addEventListener: function (t, f) { this.click = f; } }; created.push(el); return el; },
  querySelectorAll: function () { return []; },
  body: { appendChild: function () {} }
};
globalThis.window = { pageYOffset: 0, history: null, addEventListener: function () {},
  requestAnimationFrame: function (f) { f(); },
  scrollTo: function (a, b) { var top = typeof a === 'object' ? a.top : b; scrolls.push(top); window.pageYOffset = top; } };
globalThis.location = { pathname: '/lendsight/report', search: '?job_id=1' };
require(%s);
// a link whose place in the page is doc.linkY; its screen position follows the scroll
var link = { closest: function (sel) { return sel === 'a[href^="#methods-"]' ? link : null; },
  getBoundingClientRect: function () { return { top: doc.linkY - window.pageYOffset }; }, focus: function () {}, isConnected: true };
function clickLink() { handlers.click.fn({ target: { closest: function (sel) { return link.closest(sel); } } }); }
function backButton() { return created[0]; }
""" % path
    out = subprocess.run(["node", "-e", harness + script], capture_output=True, text=True, encoding="utf-8",
                         check=True, timeout=30)
    return json.loads(out.stdout)


def test_back_returns_to_the_table_even_when_the_layout_moved():
    # LendSight regression: the table sits ~6,700 px down. The reader jumps to the methods; content above then
    # changes height (the link now sits 400 px lower), and Back must follow the link, not the old pixel count.
    res = _node_run("""
doc.linkY = 7000; window.pageYOffset = 6700; clickLink();
window.pageYOffset = 20000; doc.linkY = 7400;
backButton().click();
console.log(JSON.stringify({ scrolls: scrolls, hidden: backButton().hidden }));
""")
    assert res["scrolls"] == [7100] and res["hidden"] is True


def test_back_returns_to_the_saved_spot_when_nothing_moved_and_never_to_the_top():
    res = _node_run("""
doc.linkY = 7000; window.pageYOffset = 6700; clickLink();
window.pageYOffset = 20000;
backButton().click();
console.log(JSON.stringify({ scrolls: scrolls }));
""")
    assert res["scrolls"] == [6700]


def test_click_spot_is_read_in_the_capture_phase():
    res = _node_run("console.log(JSON.stringify({ capture: handlers.click.capture }));")
    assert res["capture"] is True
