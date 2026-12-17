"""Fixes from the 2026-12-08 test deck: the Area Report loan type filter, loan purpose 5,
the unit word (loans or applications), loan purpose views and the empty-filter panel."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
JS = DE / 'static' / 'js'


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=60, cwd=str(JS))
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


# ---- Item 1: the Area Report applies the loan type filter ----------------------------------

def _template():
    from justdata.apps.lendsight.core import load_sql_template
    return load_sql_template()


def test_area_query_includes_loan_type_clause_and_purpose_names():
    from justdata.apps.dataexplorer.data_utils import build_area_mortgage_query
    sql, _ = build_area_mortgage_query(_template(), ['A County, X'], [2025], ['purchase', 'refinance', 'equity'],
                                       ['1'], ['1'], ['1', '2', '3', '4'], ['1', '2'], True, loan_type=['3', '4'])
    assert "h.loan_type IN ('3', '4')" in sql
    # The loan type line sits in the WHERE clause, before GROUP BY
    assert sql.index("h.loan_type IN ('3', '4')") < sql.index('GROUP BY')
    # Loan purpose is named, never 'all' (which let HMDA code 5 through). The template's codes are 1, 31, 32, 2 and 4.
    assert "'equity,purchase,refinance'" in sql and "@loan_purpose" not in sql
    for code in ("h.loan_purpose = '1'", "h.loan_purpose IN ('31','32')", "h.loan_purpose IN ('2','4')"):
        assert code in sql


def test_area_query_one_loan_type_and_none():
    from justdata.apps.dataexplorer.data_utils import build_area_mortgage_query
    one, _ = build_area_mortgage_query(_template(), ['A, X'], [2025], loan_type=['2'])
    assert "h.loan_type = '2'" in one
    none, _ = build_area_mortgage_query(_template(), ['A, X'], [2025])
    assert 'loan_type' not in none
    with pytest.raises(ValueError):
        build_area_mortgage_query(_template(), ['A, X'], [2025], loan_type=["1' OR '1'='1"])


def test_every_purpose_choice_names_purposes_never_all():
    from justdata.apps.dataexplorer.shared.filters import loan_purpose_param
    assert loan_purpose_param(None) == loan_purpose_param([]) == 'equity,purchase,refinance'
    assert loan_purpose_param(['equity', 'purchase']) == 'equity,purchase'
    assert loan_purpose_param(['refinance']) == 'refinance'


def test_core_passes_loan_type_to_the_area_query():
    import inspect
    from justdata.apps.dataexplorer import core
    assert "loan_type=filters.get('loan_type')" in inspect.getsource(core.run_area_analysis)


def test_wizard_loan_types_reach_query_filters():
    from justdata.apps.dataexplorer.core import parse_wizard_parameters
    _, _, q = parse_wizard_parameters({'geography': {'counties': ['51009']}, 'years': [2025],
                                       'filters': {'loanType': ['va', 'rhs'], 'loanPurpose': ['refinance']}})
    assert q['loan_type'] == ['3', '4'] and q['loan_purpose'] == ['refinance']


def test_old_area_hmda_cache_is_not_read_and_report_revision_moved():
    import inspect
    from justdata.apps.dataexplorer import cache_utils, core
    assert cache_utils.HMDA_RAW_CACHE_TYPE not in ('hmda_raw', 'hmda')
    assert cache_utils.HMDA_CACHE_TYPE != 'hmda'
    assert 'hmda_raw.pkl' not in inspect.getsource(core)
    from justdata.shared.utils.analysis_cache import REPORT_REVISIONS
    assert REPORT_REVISIONS['dataexplorer'] >= 2


# ---- Item 3: loan purpose 5 is in no DataExplorer query --------------------------------------

GUARDS = ('loan_purpose IN', '{purpose_clause}', '{purpose_sql}', 'purpose_codes_sql', 'loan_purpose_clause(',
          '@loan_purpose', '_INCLUDED_PURPOSES_SQL')
# Queries on de_hmda that count nothing: they only look up the county name of a county code.
NO_COUNT_MARKERS = ('h.county_state IS NOT NULL',)
LEGACY = {'check_connecticut_hmda.py', 'verify_tableau_totals.py', 'check_report_totals.py', 'inspect_recent_report.py',
          'query_bq_history.py', 'analyze_multi_racial.py', 'run_multiracial_analysis.py'}


def _query_blocks(path):
    text = path.read_text(encoding='utf-8')
    for m in re.finditer(r'f?"""(.*?)"""', text, re.S):
        body = m.group(1)
        if re.search(r'de_hmda`|\{DE_HMDA\}|\{LOAN_FEATURES\}|lender_loan_features', body) and re.search(r'\bFROM\b', body, re.I):
            yield body


def test_no_dataexplorer_hmda_query_can_include_loan_purpose_5():
    checked = 0
    for path in list(DE.rglob('*.py')) + [DE / 'sql_templates' / 'peer_data.sql']:
        if path.name in LEGACY or 'scripts' in path.parts or path.name.startswith('test_'):
            continue
        if path.suffix == '.sql':
            blocks = [path.read_text(encoding='utf-8')]
        else:
            blocks = list(_query_blocks(path))
        for b in blocks:
            if any(mk in b for mk in NO_COUNT_MARKERS):
                continue
            checked += 1
            assert any(g in b for g in GUARDS), f'{path.relative_to(DE)} has an HMDA query with no loan purpose guard:\n{b[:300]}'
    assert checked >= 8   # data_utils, lender_analysis core and data_check, panel_data, lender_background, peer sql


def test_no_dataexplorer_code_asks_for_all_purposes_or_uses_the_lendsight_param():
    for path in DE.rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        assert not re.search(r"loan_purpose\s*=\s*['\"]all['\"]", text), path.name
        assert 'justdata.apps.lendsight.data_utils import loan_purpose_param' not in text, path.name


def test_loan_purpose_clause_and_df_filter_leave_out_code_5():
    import pandas as pd
    from justdata.apps.dataexplorer.lender_analysis.filters import loan_purpose_clause
    from justdata.apps.dataexplorer.shared.filters import filter_df_by_loan_purpose, purpose_codes_sql
    for purposes in (None, [], ['purchase', 'refinance', 'equity']):
        assert loan_purpose_clause(purposes) == "h.loan_purpose IN ('1', '31', '32', '2', '4')"
    assert purpose_codes_sql('', ['equity']) == "loan_purpose IN ('2', '4')"
    df = pd.DataFrame({'loan_purpose': ['1', '31', '32', '2', '4', '5'], 'n': range(6)})
    assert sorted(filter_df_by_loan_purpose(df, 'all')['loan_purpose']) == ['1', '2', '31', '32', '4']
    assert filter_df_by_loan_purpose(df, 'refinance')['n'].sum() == 3


def test_legacy_hmda_query_builder_drops_code_5():
    from justdata.apps.dataexplorer.query_builders import build_hmda_query
    for purposes in (None, ['1', '5']):
        out = build_hmda_query(['51009'], [2025], loan_purpose=purposes)
        sql = out[0] if isinstance(out, tuple) else out
        in_list = sql.split('loan_purpose IN', 1)[1].split(')', 1)[0]
        assert "'5'" not in in_list


CODE5 = ('Loans with no applicable loan purpose (HMDA code 5) are not included. There were about 1,100 such '
         'originations nationwide in 2025, under 0.02% of the total.')


def test_methods_and_notes_carry_the_code_5_line():
    for rel in ('templates/partials/_de_area_methods.html', 'templates/partials/_lender_report_methodology.html'):
        assert CODE5 in (DE / rel).read_text(encoding='utf-8')
    out = _node(r"""
      global.window = global; window.AppReport = {esc: function (x) { return x; }, charts: {}};
      require('./de_area_export.js'); var A = window.DEAreaExport; var L = require('./de_lender_export.js');
      var a = A.notesAoa({years: [2025], filters: {actionTaken: 'application'}}, 'Geo', {}, 'scope');
      var l = L.notesRows({lender: {}, hmda_filters: {}}, {years: [2025], data_type: 'applications'}, 'now');
      var j = function (rows) { return rows.map(function (r) { return r.join(' '); }).join('|'); };
      console.log(JSON.stringify([j(a), j(l)]));
    """)
    for text in out:
        assert CODE5 in text   # keeps "originations" in applications mode: the figure counts originations


# ---- Item 4: purpose views --------------------------------------------------------------------

def test_purpose_views_follow_the_choice():
    from justdata.apps.dataexplorer.shared.filters import purpose_views
    assert purpose_views(None) == purpose_views(['purchase', 'refinance', 'equity']) == ['purchase', 'refinance', 'equity']
    assert purpose_views(['refinance', 'purchase']) == ['purchase', 'refinance']
    assert purpose_views(['equity']) == ['equity']


def test_builders_loop_only_over_the_views_shown():
    for rel in ('report_builder/coordinator.py', 'report_builder/coordinator_all_lenders.py', 'lender_report_builder.py'):
        text = (DE / rel).read_text(encoding='utf-8')
        assert "['all', 'purchase', 'refinance', 'equity']" not in text and 'purpose_views(' in text, rel
    for rel in ('core.py', 'lender_analysis/core.py'):
        assert 'loan_purposes=' in (DE / rel).read_text(encoding='utf-8'), rel


def test_js_purpose_tabs_one_per_purpose_never_combined():
    out = _node(r"""
      var U = require('./de_units.js');
      var avail = ['purchase', 'refinance', 'equity'];
      var f = function (apps, chosen, a) { var v = U.purposeViews(apps, chosen, a || avail); return [v.views.map(function (x) { return x.key + ':' + x.label; }), v.single, v.first, v.views.map(function (x) { return x.purpose; })]; };
      console.log(JSON.stringify([f(false, ['home-purchase', 'refinance', 'home-equity']), f(true, null), f(false, ['home-purchase', 'refinance'], ['purchase', 'refinance']),
        f(false, ['refinance', 'home-equity'], ['refinance', 'equity']), f(false, ['home-equity'], ['equity']),
        // Reports stored before the combined view was removed: "all" is ignored beside purpose keys, and shown as the one purpose when alone.
        f(false, ['home-purchase', 'refinance', 'home-equity'], ['all', 'purchase', 'refinance', 'equity']),
        f(false, ['home-equity'], ['all']), f(true, ['refinance'], ['all']), f(false, null, [])]));
    """)
    three = ['purchase:Home purchase', 'refinance:Refinance', 'equity:Home equity']
    assert out[0] == [three, None, 'purchase', ['purchase', 'refinance', 'equity']]
    assert out[1][0] == three and out[1][1] is None
    assert out[2][0] == three[:2] and out[2][1] is None
    assert out[3][0] == three[1:] and out[3][2] == 'refinance'
    assert out[4] == [['equity:Home equity'], 'home equity', 'equity', ['equity']]
    assert out[5] == out[0]
    assert out[6] == [['all:Home equity'], 'home equity', 'all', ['equity']]
    assert out[7][0] == ['all:Refinance'] and out[7][3] == ['refinance']
    assert out[8][0] == three      # no key list at all: the purposes chosen


AREA_DATA = r"""
  var rows = function () { return [{Metric: 'Total Loans', '2024': '40', '2025': '50'}, {Metric: 'White', '2024': '50.0', '2025': '60.0', 'Population Share (%)': '70.0'}]; };
  var purp = function () { return {loans_by_race_ethnicity: rows(), loans_by_borrower_income: rows(), loans_by_neighborhood_income: rows(),
    loans_by_neighborhood_demographics: rows(), loans_by_loan_costs: rows()}; };
  var lenderRows = function () { return [{Lender: 'Acme Loans Inc', 'Lender Type': 'Bank', 'Total Loans': '10', White: '50.0', _share_base: 10}]; };
  var sec3 = function () { return {loans_by_race_ethnicity: lenderRows(), loans_by_borrower_income: lenderRows(), loans_by_neighborhood_income: lenderRows(),
    loans_by_neighborhood_demographics: lenderRows(), loans_by_loan_costs: {All: lenderRows()}}; };
  var byPurpose = function (keys, f) { var o = {}; keys.forEach(function (k) { o[k] = f(); }); return o; };
  var rd = function (apps, keys) { return {data_type: apps ? 'applications' : 'originations',
    loan_purpose_over_time: [{year: 2025, 'Home Purchase': 5, Refinance: 3, 'Home Equity': 0}],
    loan_amount_purpose_over_time: [{year: 2025, 'Home Purchase': 500, Refinance: 300, 'Home Equity': 0}],
    section2: {years: [2024, 2025], by_purpose: byPurpose(keys, purp)}, section3: {years: [2024, 2025], by_purpose: byPurpose(keys, sec3)},
    section4: {hhi_by_year_purpose: [{year: 2025, 'Home Purchase': 900, Refinance: 800, 'Home Equity': null}]}}; };
"""

XLSX_STUB = r"""
  var book = {sheets: []};
  window.XLSX = {utils: {book_new: function () { book = {sheets: []}; return book; },
    aoa_to_sheet: function (aoa) { return {aoa: aoa}; }, book_append_sheet: function (b, ws, name) { b.sheets.push({name: name, aoa: ws.aoa}); },
    encode_cell: function () { return 'Z1'; }, decode_range: function () { return {s: {r: 0, c: 0}, e: {r: 0, c: 0}}; }, encode_range: function () { return 'A1'; }},
    writeFile: function () {}};
"""


def _area_book(apps, chosen, keys):
    script = (r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x); }, charts: {}};
      require('./de_area_tables.js'); require('./de_area_export.js');
      """ + XLSX_STUB + AREA_DATA + r"""
      var md = {years: [2024, 2025], county_names: ['A County, X'], filters: {actionTaken: ACT, loanPurpose: CHOSEN}};
      window.DEAreaExport.build(rd(APPS, KEYS), md, {}, 'Test, all 1 county', null);
      console.log(JSON.stringify(book.sheets.map(function (s) { return {name: s.name, text: JSON.stringify(s.aoa)}; })));
    """)
    for k, v in (('ACT', 'application' if apps else 'origination'), ('CHOSEN', chosen), ('APPS', apps), ('KEYS', keys)):
        script = script.replace(k, json.dumps(v))
    return _node(script)


ALL4 = ['purchase', 'refinance', 'equity']
LEGACY4 = ['all', 'purchase', 'refinance', 'equity']
THREE = ['home-purchase', 'refinance', 'home-equity']


def test_area_excel_sheets_follow_purposes():
    names = [s['name'] for s in _area_book(False, THREE, ALL4)]
    assert any(n.startswith('S2 HP ') for n in names) and any(n.startswith('S2 HE ') for n in names)
    assert not any(n.startswith(('S2 All ', 'S3 All ')) for n in names)
    two = _area_book(False, ['home-purchase', 'refinance'], ['purchase', 'refinance'])
    names = [s['name'] for s in two]
    assert any(n.startswith('S2 Refi ') for n in names) and any(n.startswith('S2 HP ') for n in names)
    assert not any(n.startswith('S2 HE ') for n in names) and not any(n.startswith(('S2 All ', 'S2 HP+Refi ')) for n in names)
    names = [s['name'] for s in _area_book(False, ['home-equity'], ['equity'])]
    assert any(n.startswith('S2 HE ') for n in names) and not any(re.match(r'S[23] (All|HP|Refi) ', n) for n in names)
    # Charts and HHI hold only the purposes chosen
    hhi = [s for s in two if s['name'] == 'S4 HHI'][0]['text']
    assert 'Home Purchase HHI' in hhi and 'Refinance HHI' in hhi and 'Home Equity HHI' not in hhi
    assert 'Home Equity' not in [s for s in two if s['name'] == 'S1 Loan Purpose'][0]['text']


def test_area_excel_of_a_report_stored_before_the_combined_view_was_removed():
    # A three-purpose report stored with "all": the combined sheets are not written.
    names = [s['name'] for s in _area_book(False, THREE, LEGACY4)]
    assert not any(n.startswith(('S2 All ', 'S3 All ')) for n in names) and any(n.startswith('S2 HP ') for n in names)
    # A one-purpose report stored with only "all": its sheets are written as that purpose.
    names = [s['name'] for s in _area_book(False, ['home-equity'], ['all'])]
    assert any(n.startswith('S2 HE ') for n in names) and not any(n.startswith('S2 All ') for n in names)


def test_area_excel_unit_word_both_ways():
    apps = _area_book(True, THREE, ALL4)
    text = ' '.join(s['text'] + s['name'] for s in apps)
    # The only "loans" left are lender names (data) and the code 5 note, which counts originations
    scrubbed = text.replace('Acme Loans Inc', '').replace(CODE5, '')
    assert not re.search(r'\bLoans\b|\bloans\b|\bOriginations\b|\boriginations\b', scrubbed), re.findall(r'.{30}\b[Ll]oans\b.{10}', scrubbed)[:3]
    assert 'Total Applications' in text and 'Applications counted' in text
    otext = ' '.join(s['text'] for s in _area_book(False, THREE, ALL4))
    assert 'Total Loans' in otext and 'Loans counted' in otext and 'Total Applications' not in otext


def _s2_and_s3(apps):
    script = (r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x); }, charts: {}, sortableTable: function () {}};
      var els = {};
      var mk = function (id) { return els[id] || (els[id] = {id: id, hidden: false, innerHTML: '', textContent: '', children: [], appendChild: function (c) { this.children.push(c); },
        querySelector: function () { return {insertAdjacentHTML: function () {}, remove: function () {}, addEventListener: function () {}, appendChild: function () {}}; },
        addEventListener: function () {}, querySelectorAll: function () { return []; }, getAttribute: function () { return 's2'; }, setAttribute: function () {}}); };
      global.document = {getElementById: function (id) { return id === 'dePeerList' ? null : mk(id); }, createElement: function () { return mk('x' + Math.random()); },
        querySelectorAll: function () { return []; }, querySelector: function () { return null; }};
      require('./de_area_tables.js');
      """ + AREA_DATA + r"""
      var T = window.DEAreaTables;
      var apps = APPS;
      var d = rd(apps, ['purchase']);
      var b = {2024: 10, 2025: 10};
      var html = T.s2Table({key: 'loans_by_race_ethnicity', title: 'Loans by race and ethnicity', pop: 'Population share', note: 'Shares are of loans with race and ethnicity data.'},
        d.section2.by_purpose.purchase.loans_by_race_ethnicity, [2024, 2025], b, apps, 1);
      html += T.s2Table({key: 'loans_by_borrower_income', title: 'Loans by borrower income', note: 'Shares are of all loans.'}, d.section2.by_purpose.purchase.loans_by_borrower_income, [2024, 2025], b, apps, 2);
      T.init(d, {years: [2024, 2025], filters: {loanPurpose: ['home-purchase', 'refinance', 'home-equity']}}, apps);
      console.log(JSON.stringify({s2: html, s3: els.deSection3Tables.children.map(function (c) { return c.innerHTML || ''; }).join('|'), intro: els.deSection3Intro.textContent}));
    """).replace('APPS', json.dumps(apps))
    return _node(script)


def test_area_page_labels_both_ways():
    apps = _s2_and_s3(True)
    assert re.findall(r'<h4[^>]*>(.*?)</h4>', apps['s2']) == ['Table 1: Applications by race and ethnicity', 'Table 2: Applications by borrower income']
    assert '<th scope="row">Total applications</th>' in apps['s2']
    assert not re.search(r'\bLoans\b|\bloans\b', apps['s2'])
    assert 'applications in the area' in apps['intro'] and 'loans' not in apps['intro']
    assert re.search(r'The \d+ lenders with the most applications', apps['s3'])   # the count is the number of lenders in view
    assert not re.search(r'\bloans\b', apps['s3'].replace('Acme Loans Inc', ''))
    orig = _s2_and_s3(False)
    assert re.findall(r'<h4[^>]*>(.*?)</h4>', orig['s2']) == ['Table 1: Loans by race and ethnicity', 'Table 2: Loans by borrower income']
    assert '<th scope="row">Total loans</th>' in orig['s2'] and 'applications' not in orig['s2']
    assert 'most loans' in orig['s3']


LENDER_DATA = r"""
  var row = function (m) { var r = {Metric: m}; ['2024', '2025'].forEach(function (y) { r[y + '_Subject'] = '12'; r[y + '_Peer'] = '34'; r[y + '_Diff'] = '+1.0pp'; r[y + '_Diff_Tested'] = false; }); return r; };
  var tbls = function () { return {loans_by_race_ethnicity: [row('Total Loans'), row('Hispanic (%)')], loans_by_borrower_income: [row('Total Loans'), row('Low Income')],
    loans_by_neighborhood_income: [row('Total Loans'), row('Low Income')], loans_by_neighborhood_demographics: [row('Total Loans'), row('Majority Minority')],
    loans_by_loan_costs: [row('Interest Rate')]}; };
"""


def _lender_page(apps, chosen):
    script = (r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x); }};
      var els = {};
      var mk = function (id) { return els[id] || (els[id] = {id: id, hidden: false, innerHTML: '', textContent: '', children: [], appendChild: function (c) { this.children.push(c); },
        addEventListener: function () {}, querySelectorAll: function () { return []; }, setAttribute: function () {}, ownerDocument: global.document}); };
      global.document = {getElementById: function (id) { return id === 'dePeerList' ? null : mk(id); }, createElement: function () { return mk('c' + Math.random()); },
        querySelector: function (q) { return q === '.de-tabs' ? mk('tabs') : mk('h3'); }};
      require('./de_lender_tables.js');
      """ + LENDER_DATA + r"""
      var by = {purchase: tbls(), refinance: tbls(), equity: tbls()};
      window.DELenderTables.init({data_type: DT, section2: {years: [2024, 2025], by_purpose: by}}, {hmda_filters: {loan_purpose: CHOSEN}});
      console.log(JSON.stringify({html: els.deSection2Tables.innerHTML, tabsHidden: els.tabs.hidden, tabs: els.tabs.children.length}));
    """).replace('DT', json.dumps('applications' if apps else 'originations')).replace('CHOSEN', json.dumps(chosen))
    return _node(script)


def test_lender_page_labels_both_ways_and_tabs():
    apps = _lender_page(True, ['purchase', 'refinance', 'equity'])
    titles = re.findall(r'<h4[^>]*>(.*?)</h4>', apps['html'])
    assert titles[:4] == ['Table 1: Applications by race and ethnicity', 'Table 2: Applications by borrower income',
                          'Table 3: Applications by neighborhood income', 'Table 4: Applications by neighborhood demographics']
    assert 'Total Applications' in apps['html'] and 'Total Loans' not in apps['html']
    # The loan costs caption deliberately says costs come from loans that were made (HMDA reports them only for originations).
    costs_note = 'HMDA reports loan costs only for loans that were made, so this table describes originations, not all applications.'
    assert costs_note in apps['html']
    assert not re.search(r'\bloans\b|\bLoans\b|\boriginations\b', apps['html'].replace(costs_note, ''))
    assert apps['tabs'] == 3 and apps['tabsHidden'] is False
    orig = _lender_page(False, ['purchase', 'refinance', 'equity'])
    assert 'Table 1: Loans by race and ethnicity' in orig['html'] and 'Total Loans' in orig['html'] and 'Applications' not in orig['html']
    assert 'loans that were made' not in orig['html']
    assert _lender_page(False, ['purchase', 'refinance'])['tabs'] == 2
    assert _lender_page(False, ['equity'])['tabsHidden'] is True


def _lender_book(apps, chosen, keys):
    script = (r"""
      global.window = global; window.AppReport = {esc: String};
      var L = require('./de_lender_export.js');
      """ + XLSX_STUB + LENDER_DATA + r"""
      global.document = {getElementById: function () { return {hidden: false, classList: {toggle: function () {}}}; }};
      global.fetch = function () { return Promise.resolve({ok: true, json: function () {
        var by = {}; KEYS.forEach(function (k) { by[k] = tbls(); });
        return Promise.resolve({success: true, report_data: {years: [2024, 2025], data_type: DT, section2: {by_purpose: by},
          loan_purpose_over_time: [{year: 2025, 'Home Purchase': 5, Refinance: 3, 'Home Equity': 0}], loan_amount_purpose_over_time: []},
          all_metros_data: [{'CBSA Name': 'Test', 'All Loans': 3}], peer_data: []}); }}); };
      L.exportExcel({years: [2024, 2025], data_type: DT}, {lender: {lei: 'X'.repeat(20), name: 'Test'}, hmda_filters: {loan_purpose: CHOSEN}, years: [2024, 2025]}, 'job');
      setTimeout(function () { console.log(JSON.stringify(book.sheets.map(function (s) { return {name: s.name, text: JSON.stringify(s.aoa)}; }))); }, 50);
    """).replace('KEYS', json.dumps(keys)).replace('DT', json.dumps('applications' if apps else 'originations')).replace('CHOSEN', json.dumps(chosen))
    return _node(script)


def test_lender_excel_sheets_follow_purposes_and_unit_word():
    three = _lender_book(True, ['purchase', 'refinance', 'equity'], ALL4)
    names = [s['name'] for s in three]
    assert 'S2-Purchase-Race' in names and 'S2-Equity-Race' in names
    assert not any(n.startswith('S2-All') for n in names)
    assert 'S1-Metros' in names and 'S1-All Metros' not in names
    text = ' '.join(s['text'] for s in three if s['name'].startswith(('S2', 'S1', 'Contents')))
    assert not re.search(r'\bLoans\b|\bloans\b', text), re.findall(r'.{30}\b[Ll]oans\b.{10}', text)[:3]
    assert 'Total Applications' in text
    two = [s['name'] for s in _lender_book(False, ['purchase', 'refinance'], ['purchase', 'refinance'])]
    assert 'S2-Refinance-Race' in two and 'S2-Purchase-Race' in two
    assert not any('Equity' in n or 'All Loans' in n or 'Purchase+Refinance' in n for n in two)
    one = _lender_book(False, ['equity'], ['equity'])
    assert [s['name'] for s in one if s['name'].startswith('S2')][0].startswith('S2-Equity-')
    lp = [s for s in one if s['name'] == 'S1-Loan Purpose'][0]['text']
    assert 'Home Purchase' not in lp and 'Home Equity' in lp


def test_lender_excel_of_a_report_stored_before_the_combined_view_was_removed():
    names = [s['name'] for s in _lender_book(False, ['purchase', 'refinance', 'equity'], LEGACY4)]
    assert not any(n.startswith('S2-All') for n in names) and 'S2-Purchase-Race' in names
    names = [s['name'] for s in _lender_book(False, ['equity'], ['all'])]
    assert 'S2-Equity-Race' in names and not any(n.startswith('S2-All') for n in names)


# ---- Item 5: empty filter groups ------------------------------------------------------------

def test_panel_marks_empty_groups_and_disables_run():
    tpl = (DE / 'templates' / 'report_panel.html').read_text(encoding='utf-8')
    for g in ('purp', 'occ', 'cons', 'ltype'):
        assert f'data-empty-for="{g}"' in tpl
    assert 'style=' not in ''.join(re.findall(r'<p class="app-field-error" data-empty-for[^>]*>', tpl))
    js = (JS / 'de_panel.js').read_text(encoding='utf-8')
    assert 'setRun()' in js and 'F.emptyGroups()' in js
    for name in ('de_panel.js', 'de_panel_util.js', 'de_panel_payload.js'):
        assert len((JS / name).read_text(encoding='utf-8').splitlines()) <= 500


def test_county_checkboxes_have_a_name():
    assert 'type="checkbox" name="county"' in (JS / 'de_panel_util.js').read_text(encoding='utf-8')


# ---- Item 6: a stored report is never served for another job ---------------------------------

def test_load_result_never_crosses_jobs():
    from justdata.apps.dataexplorer import job_service, job_store
    store = job_store.InMemoryJobStore()
    service = job_service.JobService(store)
    ids = []
    for i in range(4):   # more jobs than LOCAL_CACHE_SIZE, so the local cache evicts
        rec = service.new_record('u', 'admin', 'area', {'geography': {'counties': ['01001']}, 'filters': {'n': i}}, job_id=f'job{i}')
        chunks, meta = job_service.pack_result({'success': True, 'marker': i})
        expires = service.now() + job_service.timedelta(days=90)
        store.put_result(rec['job_id'], rec['run_token'], chunks, expires)
        rec.update({'status': job_store.DONE, 'result': dict(meta, expires_at=expires, stored_at=service.now(), token=rec['run_token'])})
        store.create(rec)
        ids.append(rec['job_id'])
    for _ in range(2):
        for i, jid in enumerate(ids):
            assert service.load_result(jid)['marker'] == i
    for i in (3, 0, 2, 1):
        assert service.load_result(ids[i])['marker'] == i
