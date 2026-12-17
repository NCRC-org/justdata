"""Type-to-search metro and lender pickers on the report panel (2026-12-03).

Jay: typing PHIL should bring up Philadelphia on the Area Report metro list,
and lenders should search the same way. Ranking runs in node against the real
de_picker.js.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PICKER = Path(__file__).resolve().parents[3] / "justdata/apps/dataexplorer/static/js/de_picker.js"

METROS = [  # alphabetical, as /api/metros arrives after the panel sorts it
    {"value": "12060", "name": "Atlanta-Sandy Springs-Roswell, GA"},
    {"value": "12100", "name": "Atlantic City-Hammonton, NJ"},
    {"value": "19100", "name": "Dallas-Fort Worth-Arlington, TX"},
    {"value": "37980", "name": "Philadelphia-Camden-Wilmington, PA-NJ-DE-MD"},
    {"value": "38060", "name": "Phoenix-Mesa-Chandler, AZ"},
    {"value": "48864", "name": "Wilmington, DE"},
]

LENDERS = [  # largest first, as /api/lenders arrives
    {"name": "JPMORGAN CHASE BANK, NATIONAL ASSOCIATION", "lei": "7H6GLXDRUGQFU57RNE97"},
    {"name": "WELLS FARGO BANK, NATIONAL ASSOCIATION", "lei": "KB1H1DSPRFMYMCUFXT09"},
    {"name": "PURCHASE FINANCIAL LLC", "lei": "AAAAAAAAAAAAAAAAAAAA"},
    {"name": "CHASE HOME LENDING CO", "lei": "BBBBBBBBBBBBBBBBBBBB"},
]


def _rank(term, items, fields, any_word=False, limit=50):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = (
        f"const P = require({json.dumps(str(PICKER))});"
        f"const items = {json.dumps(items)};"
        f"const out = P.rank({json.dumps(term)}, items, m => [{fields}], {limit}, {json.dumps(any_word)});"
        "process.stdout.write(JSON.stringify(out));"
    )
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(res.stdout)


def _metros(term):
    return [m["value"] for m in _rank(term, METROS, "m.name, m.value")]


def _lenders(term):
    return [l["name"].split()[0] for l in _rank(term, LENDERS, "m.name, m.lei", any_word=True)]


@pytest.mark.parametrize("term", ["PHIL", "phil", "Phila", "  phil  "])
def test_phil_finds_philadelphia(term):
    assert _metros(term) == ["37980"]


def test_atl_lists_atlanta_before_atlantic_city():
    assert _metros("atl") == ["12060", "12100"]


def test_a_principal_city_finds_its_metro_and_the_metro_named_for_it_comes_first():
    # Wilmington, DE starts with the word; Philadelphia-Camden-Wilmington has it later.
    assert _metros("wilmington") == ["48864", "37980"]
    assert _metros("camden") == ["37980"]


def test_every_word_must_match():
    assert _metros("phil pa") == ["37980"]
    assert _metros("wilmington de") == ["48864", "37980"]
    assert _metros("phil tx") == []


def test_cbsa_code_finds_the_metro():
    assert _metros("12060") == ["12060"]


def test_empty_term_keeps_the_list_order():
    assert _metros("") == [m["value"] for m in METROS]


def test_lender_word_start_beats_inside_a_word_and_volume_decides_ties():
    # JPMorgan Chase (larger) before Chase Home Lending; PURCHASE only matches inside a word.
    assert _lenders("chase") == ["JPMORGAN", "CHASE", "PURCHASE"]


def test_lender_lei_search_still_works():
    assert _lenders("kb1h1") == ["WELLS"]


def test_panel_loads_the_picker_before_the_panel_script():
    html = (Path(__file__).resolve().parents[3]
            / "justdata/apps/dataexplorer/templates/report_panel.html").read_text(encoding="utf-8")
    assert html.index("filename='js/de_picker.js'") < html.index("filename='js/de_panel.js'")
