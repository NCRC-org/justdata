"""Fixes from the 2026-12-08 DataExplorer live test: comparison group keeps the subject lender,
no shares on small samples in the Lender Report tiles, CRA exam PDFs as Excel links."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
EXPORT_JS = (DE / 'static' / 'js' / 'de_lender_export.js').as_posix()
REPORT_JS = (DE / 'static' / 'js' / 'de_lender_report.js').as_posix()
AREA_TABLES_JS = (DE / 'static' / 'js' / 'de_area_tables.js').as_posix()
CORE_PY = DE / 'lender_analysis' / 'core.py'


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


# ---- 1. Comparison group keeps the subject lender (source-level check) ---------------------

def test_volume_query_keeps_subject_lender_with_a_parameter():
    src = CORE_PY.read_text(encoding='utf-8')
    volumes = (CORE_PY.parent / 'peer_volumes.py').read_text(encoding='utf-8')   # the query moved here, 2026-12-17
    assert 'UPPER(h.lei) = UPPER(@subject_lei) OR {type_condition}' in volumes
    assert 'subject_lei=subject_lei' in src
    # the type condition no longer stands alone as an AND on every row
    assert 'type_filter = "AND LOWER' not in volumes


# ---- 2. Headline tiles on small samples --------------------------------------------------------

TILES_JS = """
  global.window = global;
  const el = () => new Proxy({ hidden: false, textContent: '', innerHTML: '', tBodies: [{}], tHead: {}, classList: { toggle() {} },
    addEventListener() {}, setAttribute() {}, closest() { return {}; } },
    { get: (t, k) => (k in t ? t[k] : () => {}), set: (t, k, v) => { t[k] = v; return true; } });
  const els = {};
  global.document = { readyState: 'complete', getElementById: id => els[id] || (els[id] = el()), querySelectorAll: () => [] };
  const row = (m, s, p) => ({ Metric: m, '2025_Subject': s, '2025_Peer': p });
  global.DE_LENDER = { reportData: { years: [2025], section2: { years: [2025], by_purpose: { purchase: {
    loans_by_race_ethnicity: [row('Total Loans', 'SUBJECT_TOTAL', 'PEER_TOTAL')],
    loans_by_borrower_income: [row('Low to Moderate Income Borrowers (%)', '37.5%', '0.0%')],
    loans_by_neighborhood_income: [row('Low to Moderate Income Census Tracts (%)', '18.8%', '12.0%')],
    loans_by_neighborhood_demographics: [row('Majority Minority (%)', '25.0%', '30.0%')] } } } }, metadata: {} };
  global.AppReport = { esc: s => String(s), charts: { ready: () => Promise.reject(new Error('x')), token: () => '' } };
  global.DELenderBackground = { render() {} }; global.DELenderTables = { init(rd, md, cb) { cb('purchase', { views: [{ key: 'purchase', word: 'home purchase' }] }); } }; global.DELenderExport = {};
  require('AREA_TABLES_JS');
  require('REPORT_JS');
  console.log(JSON.stringify(els['deSummary'].innerHTML));
"""


def _tiles(subject_total, peer_total):
    return _node(TILES_JS.replace('SUBJECT_TOTAL', subject_total).replace('PEER_TOTAL', peer_total)
                 .replace('AREA_TABLES_JS', AREA_TABLES_JS).replace('REPORT_JS', REPORT_JS))


def test_tiles_show_dash_and_note_when_lender_base_under_30():
    html = _tiles('16', '5,000')
    assert '37.5%' not in html and '18.8%' not in html and '25.0%' not in html
    assert 'Fewer than 30 originations' in html
    assert '>16<' in html  # the count tile stays
    assert 'Peers: 0.0%' in html  # peers are large, their figure stays


def test_tiles_dash_the_peer_figure_when_peer_base_under_30():
    html = _tiles('1,200', '7')
    assert '37.5%' in html  # lender figure stays
    assert 'Peers: 0.0%' not in html and 'Peers: — (the peer group had fewer than 30 originations)' in html


def test_tiles_unchanged_when_both_bases_are_large():
    html = _tiles('1,200', '5,000')
    assert '37.5%' in html and 'Peers: 0.0%' in html and 'Fewer than' not in html


# ---- 3. CRA exam PDFs as Excel links --------------------------------------------------------------

def test_cra_sheet_has_plain_headers_and_real_hyperlinks():
    out = _node(f"""
      global.window = global; const E = require('{EXPORT_JS}');
      console.log(JSON.stringify(E.craAoa([
        {{ exam_date: '2024-03-04', agency_name: 'OCC', rating_name: 'Satisfactory', exam_method_name: 'Large Bank', institution_name: 'Webster Bank', pdf_url: 'https://example.org/a.pdf' }},
        {{ exam_date: '2021-01-02', agency_name: 'FDIC', rating_name: 'Outstanding', exam_method_name: 'Small Bank', institution_name: 'X', pdf_url: 'http://example.org/b.pdf' }},
        {{ exam_date: '2020-01-02', agency_name: 'FRS', rating_name: 'Satisfactory', exam_method_name: 'Small Bank', institution_name: 'Y', pdf_url: null }}])));
    """)
    # Same columns as page Table F; exam dates are real Excel dates (serial numbers); no link is an empty cell.
    assert out[0] == ['Exam date', 'Regulator', 'Overall rating', 'Exam type', 'Performance evaluation']
    assert out[1][0] == {'t': 'n', 'v': 45355, 'z': 'mmm d, yyyy'}
    assert out[1][4] == {'t': 's', 'v': 'Open PDF', 'l': {'Target': 'https://example.org/a.pdf', 'Tooltip': 'Open the CRA performance evaluation'}}
    assert out[2][4] is None and out[3][4] is None
