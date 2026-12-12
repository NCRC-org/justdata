"""Static and render checks for the Analytics Pricing tab (page only; the
data layer has its own tests)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
ANALYTICS = REPO / "justdata" / "apps" / "analytics"
TEMPLATE = ANALYTICS / "templates" / "analytics" / "pricing.html"
TABS = ANALYTICS / "templates" / "analytics" / "_tabs.html"
JS = ANALYTICS / "static" / "js" / "pricing.js"
CSS = ANALYTICS / "static" / "css" / "pricing.css"
FIXTURE = Path(__file__).parent / "fixtures" / "pricing_fixture.json"
CHECK = Path(__file__).parent / "pricing_render_check.js"
NODE = shutil.which("node")


def _read(p):
    return p.read_text(encoding="utf-8")


def test_template_has_the_sections_and_ids():
    html = _read(TEMPLATE)
    for needle in (
        "Average cost per original run", "Total cost", "What one report costs",
        "AI cost by model", "AI cost by narrative section", "Most expensive runs",
        "All original runs", "Check against the bills", "How these numbers are calculated",
    ):
        assert needle in html, needle
    for i in (
        "pricing-page", "pricing-env", "pricing-refresh", "pricing-status", "pricing-avg-table",
        "pricing-total-table", "pricing-runs-note", "pricing-per-report", "pricing-model-app",
        "pricing-models", "pricing-sections", "pricing-top-runs", "pricing-runs", "pricing-runs-toggle",
        "pricing-recon-bq", "pricing-recon-ai", "pricing-recon-notes", "pricing-assumptions",
    ):
        assert 'id="%s"' % i in html, i
    for env in ("all", "production", "testing"):
        assert 'name="pricing-env" value="%s"' % env in html
    assert "api/pricing" in html
    assert "pricing.js" in html and "pricing.css" in html


def test_page_order_tables_first():
    html = _read(TEMPLATE)
    order = [html.index(x) for x in (
        "pricing-avg-table", "pricing-total-table", "pricing-per-report", "pricing-models",
        "pricing-top-runs", "pricing-runs\"", "pricing-recon-bq", "pricing-assumptions")]
    assert order == sorted(order)


def test_no_inline_style_attributes_and_no_em_dashes():
    for p in (TEMPLATE, TABS, JS, CSS):
        text = _read(p)
        assert not re.search(r'\sstyle\s*=', text), p.name
        assert "—" not in text, p.name
    assert ".style." not in _read(JS) and "style=" not in _read(JS)


def test_tabs_link_to_pricing():
    tabs = _read(TABS)
    assert "'pricing'" in tabs and "Pricing" in tabs


def test_css_is_pricing_scoped():
    for sel in re.findall(r"^([.#][^{]+)\{", _read(CSS), re.M):
        for part in sel.split(","):
            assert ".pricing" in part or ".is-expanded" in part or "#pricing" in part or ".tm-" in part, part


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_js_has_no_syntax_errors():
    r = subprocess.run([NODE, "--check", str(JS)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr


@pytest.fixture(scope="module")
def rendered():
    if NODE is None:
        pytest.skip("node not installed")
    r = subprocess.run([NODE, str(CHECK), str(JS), str(FIXTURE)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_number_formatting(rendered):
    f = rendered["fmt"]
    assert f["zero"] == "$0" and f["tiny"] == "$0"
    assert f["cents4"] == "$0.0309"
    assert f["nineCents"] == "$0.0900"
    assert f["tenCents"] == "$0.10"
    assert f["over1"] == "$13.56"
    assert f["thousands"] == "$1,234.50"
    assert f["none"] == "–"
    assert f["secs"] == "1 min 15 s"
    assert f["pct"] == "16.4%"


def test_times_are_eastern_ap_style(rendered):
    f = rendered["fmt"]
    assert f["when"] == "Dec. 11, 9:05 am"
    assert f["whenHour"] == "Dec. 10, 9 am"
    assert f["summer"] == "July 1, 12 pm"      # 16:00 UTC is 12 pm EDT


def test_average_table_known_numbers(rendered):
    rows = {r[0]: r for r in rendered["avg"]}
    assert [r[0] for r in rendered["avg"]] == [
        "LendSight", "BizSight", "BranchSight", "DataExplorer", "MergerMeter", "BranchMapper", "Combined"]
    # runs, BigQuery, AI, total for the 30, 60 and 90 day windows
    assert rows["LendSight"][1:5] == ["4", "$0.0500", "$0.20", "$0.25"]
    assert rows["LendSight"][9:13] == ["8", "$0.0500", "$0.20", "$0.25"]
    assert rows["BizSight"][1:5] == ["2", "$0", "$0.0309", "$0.0309"]
    assert rows["BranchSight"][1:5] == ["0", "–", "–", "–"]
    assert rows["DataExplorer"][1:5] == ["1", "$12.50", "$0", "$12.50"]
    assert rows["Combined"][1] == "7"


def test_total_table_known_numbers(rendered):
    rows = {r[0]: r for r in rendered["total"]}
    assert rows["LendSight"][1:5] == ["4", "$0.20", "$0.80", "$1.00"]
    assert rows["LendSight"][9:13] == ["8", "$0.40", "$1.60", "$2.00"]
    assert rows["BizSight"][9:13] == ["4", "$0", "$0.12", "$0.12"]
    assert rows["MergerMeter"][1:5] == ["0", "–", "–", "–"]
    assert rows["Combined"][9:13] == ["14", "$25.40", "$1.72", "$27.12"]


def test_note_counts_estimated_runs(rendered):
    assert rendered["note"].startswith("Original runs only. Reports served from storage are not counted.")
    assert "2 of 14 runs use older flat estimates." in rendered["note"]


def test_per_report_table(rendered):
    rows = {r[0]: r for r in rendered["perReport"]}
    # queries, TiB, BigQuery $, AI calls, tokens in, tokens out, AI $, total $, most expensive
    assert rows["LendSight"][1:] == ["5", "0.0100", "$0.0500", "3", "30,000", "6,000", "$0.20", "$0.25", "$0.50"]
    assert rows["BizSight"][1:8] == ["2", "0", "$0", "1", "2,000", "500", "$0.0309"]
    assert rows["BranchSight"][1:] == ["–"] * 9
    assert rows["Combined"][1] == "4"          # 48 queries over 12 runs


def test_model_and_section_tables(rendered):
    assert rendered["models"][0] == ["claude-sonnet-4", "24", "240,000", "48,000", "$1.60", "$3.00", "$15.00"]
    combined = {r[0]: r for r in rendered["modelsCombined"]}
    assert combined["claude-sonnet-4"][1] == "24" and combined["claude-haiku-4"][1] == "4"
    assert rendered["types"][0] == ["Executive summary", "8", "$0.90", "$0.11"]


def test_runs_table_is_collapsed_to_ten(rendered):
    html = rendered["runsHtml"]
    assert html.count("<tr class=\"pricing-extra\">") == 2   # 12 runs, 10 shown
    assert "Load time" in html and "When (ET)" in html
    assert rendered["toggleCollapsed"] == "Show all 12 runs"
    assert rendered["toggleExpanded"] == "Show 10 newest"
    assert rendered["topRuns"][0][1] == "LendSight" and rendered["topRuns"][0][13] == "$0.50"


def test_reconciliation_and_assumption_states(rendered):
    bq = rendered["reconBq"]
    assert "Not connected" in bq and "No billing export table found." in bq
    assert "A billing export to BigQuery, set up once by someone with billing access, makes this exact." in bq
    assert "16.4%" in bq and "$15.20" in bq
    ai = rendered["reconAi"]
    assert "Connected" in ai and "$1.80" in ai and "$0.0764" in ai      # difference 1.8 - 1.7236
    a = rendered["assume"]
    assert "$6.25" in a and "Unverified" in a and "Dec. 1, 2026" in a
    assert rendered["emptyOk"] is True


def test_page_wiring_fills_every_panel_from_the_demo_data():
    """pricing.js (renderers) and pricing_page.js (loading and wiring) work together on a stand-in page."""
    import json
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        import pytest
        pytest.skip("node is not installed")
    demo = ANALYTICS / "demo_data" / "pricing_demo.json"
    res = subprocess.run([node, str(ANALYTICS.parent.parent.parent / "tests" / "apps" / "analytics" / "pricing_wiring_check.js"),
                          str(ANALYTICS / "static" / "js"), str(demo)], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert out["calls"] == ["/analytics/api/pricing?env=all"]
    for k in ("avgTable", "totalTable", "perReport", "runs", "reconBq", "assumptions", "statusHidden"):
        assert out[k] is True, k
    assert out["selectorOptions"] == 7            # combined plus the six apps
    assert out["generated"].startswith("Numbers as of")


def test_every_pricing_script_is_under_the_500_line_limit():
    for name in ("pricing.js", "pricing_page.js"):
        assert sum(1 for _ in open(ANALYTICS / "static" / "js" / name, encoding="utf-8")) <= 500, name
