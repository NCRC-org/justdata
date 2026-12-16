"""The rebuilt DataExplorer Lender Report page renders on the shared framework."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer' / 'static' / 'js'


def _sample():
    year_row = lambda metric, s, p, d: {  # noqa: E731
        'Metric': metric, '2025_Subject': s, '2025_Peer': p, '2025_Diff': d,
        '2025_Diff_Significant': d.endswith('*'), '2025_Diff_IsNegative': d.startswith('-'),
    }
    report_data = {
        'years': [2023, 2024, 2025],
        'loan_purpose_over_time': [{'year': 2025, 'Home Purchase': 10, 'Refinance': 5, 'Home Equity': 2}],
        'loan_amount_purpose_over_time': [{'year': 2025, 'Home Purchase': 1e6, 'Refinance': 5e5, 'Home Equity': 2e5}],
        'top_metros': [],
        'section2': {'years': [2025], 'by_purpose': {'purchase': {
            'loans_by_race_ethnicity': [year_row('Total Loans', '17', '900', '—'), year_row('Black (%)', '5.0%', '9.0%', '-4.0pp*')],
        }}},
        'lender_background': None,
    }
    metadata = {'lender': {'name': 'TEST BANK <script>', 'lei': 'X', 'rssd': '1'}, 'years': [2023, 2024, 2025],
                'peer_count': 12, 'markets_analyzed': [{'name': 'Test Metro', 'counties': 2}]}
    return report_data, metadata


@pytest.fixture
def app():
    from justdata.main.app import create_app
    a = create_app()
    a.config['TESTING'] = True
    return a


def test_lender_report_renders_on_shared_framework(app):
    from flask import render_template
    from justdata.shared.web.app_page import find_app
    report_data, metadata = _sample()
    group_label, entry = find_app('dataexplorer')
    with app.test_request_context('/dataexplorer/report/abc'):
        html = render_template('lender_report.html', report_data=report_data, metadata=metadata, job_id='abc',
                               app=entry, group_label=group_label, data_vintage='HMDA 2023 to 2025', help_url=None)
    # Shared framework: app header band, shared tokens and AppReport helpers
    assert 'class="app-header"' in html
    assert 'css/tokens.css' in html and 'js/app_report.js' in html
    # Page scripts and sections
    for marker in ('de_lender_report.js', 'de_lender_tables.js', 'de_lender_background.js', 'de_lender_export.js',
                   'id="deSection2"', 'id="bgSection"', 'id="deMethods"'):
        assert marker in html
    # Data is injected as JSON, with the job id for the cached Excel export,
    # and the lender name is escaped in the <title>
    assert '"jobId": "abc"' in html or '"abc"' in html
    assert 'TEST BANK <script>' not in html.split('<body')[0]
    payload = html.split('reportData: ', 1)[1].split(',\n', 1)[0]
    assert json.loads(payload)['years'] == [2023, 2024, 2025]


def _render(app, peer_list=None):
    from flask import render_template
    from justdata.shared.web.app_page import find_app
    report_data, metadata = _sample()
    group_label, entry = find_app('dataexplorer')
    with app.test_request_context('/dataexplorer/report/abc'):
        return render_template('lender_report.html', report_data=report_data, metadata=metadata, job_id='abc', app=entry,
                               group_label=group_label, data_vintage='HMDA 2023 to 2025', help_url=None, peer_list=peer_list)


def test_page_has_no_all_loans_tab_a_data_button_and_a_peer_note_line(app):
    html = _render(app)
    assert 'data-purpose="all"' not in html and '>All loans<' not in html
    for k in ('purchase', 'refinance', 'equity'):
        assert 'data-purpose="%s"' % k in html
    assert 'id="deExportData"' in html and 'Download data (R, Stata)' in html and 'js/de_data_export.js' in html
    assert html.index('id="deExportXlsx"') < html.index('id="deExportData"')
    assert 'id="deSection2PeerNote"' in html and 'id="deSummaryPurpose"' in html
    assert 'chosen separately for each loan purpose' in html and 'no combined view' in html


def test_peer_rows_carry_their_purpose_when_peers_are_chosen_by_purpose(app):
    rows = [{'name': 'A', 'lei': 'L1', 'loans': 5, 'purpose': 'purchase'}, {'name': 'B', 'lei': 'L2', 'loans': 7, 'purpose': 'equity'}]
    html = _render(app, {'rows': rows, 'total': 2})
    assert '<tr data-purpose="purchase">' in html and '<tr data-purpose="equity">' in html and 'data-total="2"' in html
    plain = _render(app, {'rows': [{'name': 'C', 'lei': 'L3', 'loans': 1, 'purpose': None}], 'total': 1})
    assert 'data-purpose="None"' not in plain and '<tr><th scope="row">C</th>' in plain


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30, cwd=str(JS))
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_peer_wording_by_purpose():
    out = _node(r"""
      global.window = global; var P = require('./de_lender_peers.js');
      var md = {peers_by_purpose: {purchase: {count: 12, strategy: 'standard', method: '50% to 200% of subject lender volume', status: 'ok'},
        refinance: {count: 3, strategy: 'expanded', method: 'widened', status: 'ok'},
        equity: {count: 0, strategy: 'none', method: 'none', status: 'no_peers'}}};
      var none = P.statusNote(md, 'equity', 'home equity', 'loans');
      console.log(JSON.stringify({none: none, wide: P.statusNote(md, 'refinance', 'refinance', 'loans'), ok: P.statusNote(md, 'purchase', 'home purchase', 'loans'),
        nosubj: P.statusNote({peers_by_purpose: {equity: {status: 'no_subject_loans', strategy: 'none'}}}, 'equity', 'home equity', 'applications'),
        custom: P.statusNote({peers_by_purpose: {equity: {status: 'no_peers', strategy: 'custom'}}}, 'equity', 'home equity', 'loans'),
        old: P.statusNote({}, 'equity', 'home equity', 'loans'),
        intro: P.introText(md, 'purchase'), introOld: P.introText({peer_selection_method: 'X', peer_count: 2}, 'purchase'),
        rows: P.rowsFor([{purpose: 'equity', n: 1}, {purpose: 'purchase', n: 2}, {purpose: null, n: 3}], 'purchase').map(function (r) { return r.n; }),
        oldRows: P.rowsFor([{n: 1}, {n: 2}], 'equity').length}));
    """)
    assert out['none'].startswith('No lenders had home equity volume between 50% and 200% of this lender') and 'no peer comparison is shown' in out['none']
    assert 'widened to 25% to 400%' in out['wide'] and out['ok'] == ''
    assert 'no home equity applications' in out['nosubj'] and 'None of the peers chosen' in out['custom'] and out['old'] == ''
    assert 'Peers: 50% to 200% of subject lender volume (12 lenders)' in out['intro'] and 'Peers: X (2 lenders)' in out['introOld']
    assert out['rows'] == [2, 3] and out['oldRows'] == 2


def test_peers_sheet_gains_a_loan_purpose_column_only_when_rows_have_one():
    out = _node(r"""
      global.window = global; var P = require('./de_lender_peers.js');
      var a = P.peersSheet([{name: 'A', lei: 'L1', loans: 5, purpose: 'equity'}, {name: 'A', lei: 'L1', loans: 9, purpose: 'purchase'}], {});
      var b = P.peersSheet([{name: 'B', lei: 'L2', loans: 5, purpose: null}], {});
      console.log(JSON.stringify({a: a.aoa.slice(0, 3), acols: a.cols.length, b: b.aoa[0], bcols: b.cols.length}));
    """)
    assert out['a'][0] == ['Lender', 'LEI', 'Type', 'Loan Purpose', 'Loans in scope', 'Chosen by']
    assert out['a'][1][3] == 'Home equity' and out['a'][2][3] == 'Home purchase' and out['acols'] == 6
    assert out['b'] == ['Lender', 'LEI', 'Type', 'Loans in scope', 'Chosen by'] and out['bcols'] == 5


def test_lender_tabs_summary_and_old_stored_reports():
    out = _node(r"""
      global.window = global; window.AppReport = {esc: String};
      var els = {};
      var mk = function (id) { return els[id] || (els[id] = {id: id, hidden: false, innerHTML: '', textContent: '', children: [], appendChild: function (c) { this.children.push(c); },
        addEventListener: function () {}, querySelectorAll: function () { return []; }, setAttribute: function () {}, get ownerDocument() { return global.document; }}); };
      global.document = {getElementById: function (id) { return id === 'dePeerList' ? null : mk(id); }, createElement: function () { return mk('c' + Math.random()); },
        querySelector: function (q) { return q === '.de-tabs' ? mk('tabs') : mk('h3'); }};
      require('./de_lender_tables.js');
      var row = function (m, v) { var r = {Metric: m}; r['2025_Subject'] = v; r['2025_Peer'] = '1'; r['2025_Diff'] = '+1.0pp'; return r; };
      var tb = function (v) { return {loans_by_race_ethnicity: [row('Total Loans', v)]}; };
      var run = function (by, chosen, md) {
        els = {}; var seen = [];
        window.DELenderTables.init({section2: {years: [2025], by_purpose: by}}, Object.assign({hmda_filters: {loan_purpose: chosen}}, md || {}), function (k, pv) { seen.push([k, pv.views.map(function (v) { return v.key; }), els.deSection2Tables.innerHTML.indexOf('>' + (by[k].loans_by_race_ethnicity[0]['2025_Subject']) + '<') !== -1]); });
        return {seen: seen, tabs: (els.tabs.children || []).length, status: els.deSection2PeerNote.textContent, h3: els.h3 && els.h3.textContent};
      };
      var md = {peers_by_purpose: {purchase: {count: 3, strategy: 'standard', method: 'm', status: 'ok'}, equity: {count: 0, strategy: 'none', method: 'm', status: 'no_peers'}}};
      console.log(JSON.stringify({two: run({purchase: tb('111'), equity: tb('222')}, ['purchase', 'equity'], md),
        old3: run({all: tb('999'), purchase: tb('111'), refinance: tb('222')}, ['purchase', 'refinance']),
        old1: run({all: tb('333')}, ['equity'])}));
    """)
    assert out['two']['seen'] == [['purchase', ['purchase', 'equity'], True]] and out['two']['tabs'] == 2
    assert out['old3']['seen'] == [['purchase', ['purchase', 'refinance'], True]]
    assert out['old1']['seen'] == [['all', ['all'], True]] and out['old1']['tabs'] == 0


def test_peers_are_listed_and_described_for_each_year():
    out = _node(r"""
      global.window = global; var P = require('./de_lender_peers.js');
      var md = {years: [2023, 2024], peers_by_purpose: {purchase: {count: 5, strategy: 'standard', method: '50% to 200% of subject lender volume', status: 'ok',
        by_year: {2023: {count: 3}, 2024: {count: 4}}}}};
      var rows = [{name: 'A', lei: 'L1', type: 'Bank', loans: 10, purpose: 'purchase', year: 2023, chosen_by: 'rule'},
                  {name: 'A', lei: 'L1', type: 'Bank', loans: 12, purpose: 'purchase', year: 2024, chosen_by: 'rule'}];
      var s = P.peersSheet(rows, md);
      console.log(JSON.stringify({intro: P.introText(md, 'purchase'), headers: s.aoa[0], first: s.data[0], widths: s.cols.length,
        old: P.peersSheet([{name: 'B', lei: 'L2', type: '', loans: 1, purpose: 'purchase', chosen_by: 'rule'}], {}).aoa[0]}));
    """)
    assert 'Peers: 50% to 200% of subject lender volume (3 in 2023, 4 in 2024)' in out['intro']
    assert out['headers'] == ['Lender', 'LEI', 'Type', 'Loan Purpose', 'Year', 'Loans in scope', 'Chosen by'] and out['widths'] == 7
    assert out['first']['Year'] == 2023 and out['first']['Loans in scope'] == 10
    assert 'Year' not in out['old']            # reports stored before per-year peers keep their layout
