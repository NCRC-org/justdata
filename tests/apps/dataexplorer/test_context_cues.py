"""Context cues for numbers that look alarming without a sense of normal (Jay, 2026-12-08).

Lender Report Table C: commercial real estate concentration on the 2006 interagency
guidance definition, with a marker at the 300% (and construction 100%) screen.
Area Report Table 5 and the Lender Report loan costs table: loan counts under each
year, a caution when an average rests on fewer than 50 loans, and a national reference.
"""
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


# ---- CRE measure (fdic.py) ------------------------------------------------------------------

def _call(cons=0, multi=0, nonres_other=0, nonres_owner=0, comre=0, rbc=1000, t1=0, alll=0):
    return {'LNRECONS': cons, 'LNREMULT': multi, 'LNRENROT': nonres_other, 'LNRENROW': nonres_owner,
            'LNRENRES': nonres_other + nonres_owner, 'LNCOMRE': comre, 'RBC': rbc, 'RBCT1': t1, 'LNATRES': alll}


def test_cre_uses_guidance_definition_and_total_risk_based_capital():
    from justdata.apps.dataexplorer.lender_background.fdic import cre_measures
    # Owner-occupied nonfarm nonresidential is left out: 500 + 1,000 + 1,400 + 100 = 3,000 of 1,000 capital
    m = cre_measures(_call(cons=500, multi=1000, nonres_other=1400, nonres_owner=5000, comre=100), None)
    assert m['cre_to_capital_pct'] == 300.0
    assert m['construction_to_capital_pct'] == 50.0
    assert m['cre_capital_basis'] == 'total_risk_based_capital'
    assert m['cre_definition'] == 'interagency_2006'


def test_cre_marker_threshold_and_both_part_screen():
    from justdata.apps.dataexplorer.lender_background.fdic import cre_measures
    at = cre_measures(_call(multi=3000), _call(multi=2000))          # 300%, grew 50%
    assert at['cre_at_or_above_300'] and at['cre_growth_36m_pct'] == 50.0 and at['cre_screen_met']
    slow = cre_measures(_call(multi=3500), _call(multi=3000))        # 350%, grew 16.7%
    assert slow['cre_at_or_above_300'] and not slow['cre_screen_met']
    below = cre_measures(_call(multi=2999), _call(multi=1000))       # 299.9%, grew a lot
    assert not below['cre_at_or_above_300'] and not below['cre_screen_met']
    no_history = cre_measures(_call(multi=4000), None)
    assert no_history['cre_growth_36m_pct'] is None and not no_history['cre_screen_met']
    cons = cre_measures(_call(cons=1000), None)
    assert cons['construction_screen_met'] and not cre_measures(_call(cons=999), None)['construction_screen_met']


def test_cre_capital_falls_back_for_community_bank_leverage_ratio_banks():
    from justdata.apps.dataexplorer.lender_background.fdic import cre_measures
    m = cre_measures(_call(multi=900, rbc=0, t1=250, alll=50), None)
    assert m['cre_capital_basis'] == 'tier1_plus_allowance' and m['cre_to_capital_pct'] == 300.0
    none = cre_measures(_call(multi=900, rbc=0), None)
    assert none['cre_to_capital_pct'] is None and not none['cre_at_or_above_300']


def test_quarters_back():
    from justdata.apps.dataexplorer.lender_background.fdic import _quarters_back
    assert _quarters_back('20260930', 12) == '20230930'
    assert _quarters_back('20251231', 12) == '20221231'
    assert _quarters_back('20260331', 12) == '20230331'
    assert _quarters_back('20260630', 1) == '20260331'


def test_year_end_financials_reads_guidance_fields(monkeypatch):
    from justdata.apps.dataexplorer.lender_background import fdic
    seen = {}

    def fake_get(endpoint, params):
        seen.update(params)
        return [dict(_call(multi=3300), REPDTE='20251231', DEP=1, LNLSGR=1),
                dict(_call(multi=2000), REPDTE='20221231', DEP=1, LNLSGR=1)]
    monkeypatch.setattr(fdic, '_get', fake_get)
    rows = fdic.year_end_financials(1, [2025])
    for f in ('LNRENROT', 'LNCOMRE', 'RBC'):
        assert f in seen['fields']
    assert len(rows) == 1 and rows[0]['cre_to_capital_pct'] == 330.0 and rows[0]['cre_growth_36m_pct'] == 65.0
    assert rows[0]['cre_screen_met']


# ---- National loan cost reference (report_builder/national_costs.py) ------------------------

def test_national_query_uses_report_filters_and_leaves_out_purpose_5():
    from justdata.apps.dataexplorer.report_builder.national_costs import build_national_costs_query
    sql, params = build_national_costs_query(2025, {
        'action_taken': ['1', '2', '3', '4', '5'], 'occupancy': ['1', '3'], 'total_units': ['5+'],
        'construction': ['1', '2'], 'loan_type': ['1'], 'loan_purpose': ['purchase'], 'exclude_reverse_mortgages': True})
    assert "h.action_taken IN ('1', '2', '3', '4', '5')" in sql
    assert "h.occupancy_type IN ('1', '3')" in sql
    assert "h.total_units IN ('5-24','25-49','50-99','100-149','>149')" in sql and "h.total_units IN ('1','2','3','4')  -- 1-4 units" not in sql
    assert "h.construction_method IN ('1', '2')" in sql and "h.loan_type = '1'" in sql
    assert "h.loan_purpose IN ('1')" in sql
    assert 'justdata-ncrc.dataexplorer.de_hmda' in sql and 'h.activity_year = @year' in sql
    assert params[0].value == 2025
    every, _ = build_national_costs_query(2025, {})
    assert "h.loan_purpose IN ('1', '31', '32', '2', '4')" in every and "'5'" not in every


def test_national_summary_by_purpose_view():
    from justdata.apps.dataexplorer.report_builder.national_costs import summarize
    rows = [
        {'loan_purpose': '1', 'loans': 10, 'pv_n': 10, 'pv_sum': 1_000_000, 'la_n': 10, 'la_sum': 800_000, 'dp_n': 10, 'dp_sum': 200_000,
         'ir_n': 10, 'ir_sum': 65.0, 'tc_n': 5, 'tc_sum': 25_000, 'oc_n': 0, 'oc_sum': 0},
        {'loan_purpose': '31', 'loans': 30, 'pv_n': 30, 'pv_sum': 9_000_000, 'la_n': 30, 'la_sum': 6_000_000, 'dp_n': 30, 'dp_sum': 3_000_000,
         'ir_n': 30, 'ir_sum': 210.0, 'tc_n': 0, 'tc_sum': 0, 'oc_n': 0, 'oc_sum': 0},
    ]
    out = summarize(rows, 2025, ['purchase', 'refinance'])
    # One view per purpose, never a combined one: pooling purposes would blend their rates and costs.
    assert out['year'] == 2025 and set(out['by_purpose']) == {'purchase', 'refinance'}
    assert out['by_purpose']['purchase']['loans'] == 10 and out['by_purpose']['refinance']['loans'] == 30
    assert out['by_purpose']['purchase']['values']['Property Value'] == '$100,000'
    assert out['by_purpose']['refinance']['values']['Interest Rate'] == '7.00%'
    assert out['by_purpose']['purchase']['values']['Closing Costs'] == '$5,000'
    assert out['by_purpose']['refinance']['values']['Origination Fees'] is None


def test_national_reference_never_blocks_the_report(monkeypatch):
    from justdata.apps.dataexplorer.report_builder import national_costs

    def boom(*a, **k):
        raise RuntimeError('no BigQuery here')
    monkeypatch.setattr(national_costs, 'build_national_costs_query', boom)
    assert national_costs.national_loan_costs(2025, {}) is None


# ---- Area Report Table 5 (de_area_tables.js) ------------------------------------------------

COSTS = [
    {'Metric': 'Property Value', '2023': '$4,410,833', '2025': '$28,185,417', 'Change Over Time (2023-2025)': '+539.0%'},
    {'Metric': 'Interest Rate', '2023': '6.10%', '2025': '6.50%', 'Change Over Time (2023-2025)': '+0.40pp'},
]
NAT = {'year': 2025, 'by_purpose': {'purchase': {'loans': 31171, 'values': {'Property Value': '$13,977,384', 'Interest Rate': '7.16%'}}}}


def _area_costs(bases, apps, national=True):
    script = r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x); }, charts: {}};
      require('./de_area_tables.js');
      var T = window.DEAreaTables;
      var def = {key: 'loans_by_loan_costs', title: 'Loan costs', pop: null, costs: true, note: 'Averages weighted by loans.'};
      var nat = NATIONAL ? T.nationalFor(NAT, 'purchase') : null;
      console.log(JSON.stringify({html: T.s2Table(def, COSTS, [2023, 2025], BASES, APPS, 5, nat), base: T.CAUTION_BASE,
        c1: T.cautionChange({2023: 49, 2025: 500}, [2023, 2025]), c2: T.cautionChange({2023: 50, 2025: 50}, [2023, 2025]),
        c3: T.cautionChange({2023: 10, 2024: 10, 2025: 60}, [2023, 2024, 2025]) === T.cautionChange({2023: 10, 2025: 60}, [2023, 2025]),
        none: T.nationalFor(null, 'purchase')}));
    """
    for k, v in (('NATIONAL', national), ('NAT', NAT), ('COSTS', COSTS), ('BASES', bases), ('APPS', apps)):
        script = script.replace(k, json.dumps(v))
    return _node(script)


def test_area_costs_small_sample_marker_threshold():
    few = _area_costs({'2023': 31, '2025': 33}, False)
    assert few['base'] == 50 and few['c1'] is True and few['c2'] is False and few['none'] is None
    html = few['html']
    assert 'de-caution' in html and '&dagger;' in html
    assert ('Based on fewer than 50 loans in at least one year. A few large loans can move these averages a lot, '
            'so treat the change with caution.') in html
    # Loan counts under each year heading
    assert '31 loans' in html and '33 loans' in html
    ok = _area_costs({'2023': 50, '2025': 400}, False)['html']
    assert 'de-caution' not in ok and 'fewer than 50' not in ok and '+539.0%' in ok


def test_area_costs_national_reference_rendered_and_labeled():
    html = _area_costs({'2023': 31, '2025': 33}, False)['html']
    assert 'Nationally, 2025' in html and '31,171 loans' in html
    assert '$13,977,384' in html and '7.16%' in html
    assert 'The Nationally column is the same average for loans nationwide in 2025' in html and 'same loan purpose as the table' in html
    old = _area_costs({'2023': 31, '2025': 33}, False, national=False)['html']
    assert 'Nationally' not in old


def test_area_costs_applications_wording():
    html = _area_costs({'2023': 31, '2025': 33}, True)['html']
    assert '31 applications' in html and '31,171 applications' in html
    assert 'Based on fewer than 50 applications in at least one year' in html
    # The loan costs note deliberately says costs come from loans that were made.
    note = 'HMDA reports loan costs only for loans that were made, so this table describes originations, not all applications.'
    assert note in html
    assert not re.search(r'\bloans\b|\d loan\b', html.replace(note, ''))


def test_area_costs_text_has_no_em_dash_or_semicolon_in_new_wording():
    src = (JS / 'de_area_tables.js').read_text(encoding='utf-8')
    for line in src.splitlines():
        if 'CAUTION_BASE' in line or 'Nationally' in line:
            for s in re.findall(r"'([^']*)'", line):
                words = re.sub(r'&#?\w+;', '', s)   # HTML entities are markup, not wording
                assert ';' not in words and '—' not in words, s


# ---- Lender Report loan costs (de_lender_tables.js) -----------------------------------------

def _lender_costs(n2024):
    script = r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x); }};
      require('./de_lender_tables.js');
      var L = window.DELenderTables;
      var race = [{Metric: 'Total Loans', '2024_Subject': 'N2024', '2025_Subject': '1,200', '2024_Peer': '9,000', '2025_Peer': '9,500'}];
      var costs = [{Metric: 'Property Value', '2024_Subject': '$500,000', '2024_Peer': '$400,000', '2024_Diff': '$+100,000',
                    '2025_Subject': '$450,000', '2025_Peer': '$410,000', '2025_Diff': '$+40,000'}];
      var counts = L.lenderCounts(race);
      console.log(JSON.stringify({counts: counts, html: L.tableHtml({key: 'loans_by_loan_costs', title: 'Loan costs', neutral: true}, costs, 4, ['2024', '2025'], counts)}));
    """.replace('N2024', str(n2024))
    return _node(script)


def test_lender_costs_counts_and_caution():
    out = _lender_costs(31)
    assert out['counts'] == {'2024': 31, '2025': 1200}
    html = out['html']
    assert 'Lender: 31 loans' in html and 'Lender: 1,200 loans' in html
    assert html.count('&Dagger;') == 2  # the 2024 cell and the caption
    assert "rests on fewer than 50 loans that year" in html
    ok = _lender_costs(50)['html']
    assert '&Dagger;' not in ok


# ---- Lender background Table C (de_lender_background.js) ------------------------------------

def test_cre_cell_marker_and_caption():
    out = _node(r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x); }};
      require('./de_lender_background.js');
      var B = window.DELenderBackground;
      var fin = [{report_date: '2024-12-31', cre_definition: 'interagency_2006', cre_capital_basis: 'total_risk_based_capital', cre_screen_met: false},
                 {report_date: '2025-12-31', cre_definition: 'interagency_2006', cre_capital_basis: 'tier1_plus_allowance', cre_screen_met: true}];
      console.log(JSON.stringify({at: B.screenCell(300, 300), above: B.screenCell(394.6, 300), below: B.screenCell(299.9, 300),
        none: B.screenCell(null, 300), cons: B.screenCell(100, 100),
        cap: B.financialsCaption(fin, true), old: B.financialsCaption([{report_date: '2024-12-31'}], false)}));
    """)
    assert 'de-flag' in out['at'] and 'de-flag' in out['above'] and out['at'].startswith('300.0%')
    assert out['below'] == '299.9%' and 'de-flag' not in out['none'] and 'de-flag' in out['cons']
    cap = out['cap']
    assert 'managing-commercial-real-estate-concentrations' in cap and '2006 interagency guidance' in cap
    assert 'screen for closer supervisory review' in cap and 'violat' not in cap
    assert 'Both parts of the commercial real estate screen were met on Dec. 31, 2025' in cap
    assert 'community bank leverage ratio' in cap
    assert 'not directly comparable' in out['old']
    for text in (cap, out['old']):
        assert ';' not in text.replace('&#9650;', '') and '—' not in text


# ---- Excel (de_area_export.js, de_lender_export.js) -----------------------------------------

def test_excel_costs_and_financials_carry_the_same_context():
    out = _node(r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x); }, charts: {}};
      require('./de_area_tables.js'); require('./de_lender_export.js');
      var E = window.DELenderExport;
      var fin = [{report_date: '2025-12-31', cre_definition: 'interagency_2006', cre_to_capital_pct: 276.8}];
      var costs = [{Metric: 'Property Value', '2024_Subject': '$1', '2024_Peer': '$1', '2024_Diff': '$0'}];
      var race = [{Metric: 'Total Loans', '2024_Subject': '12'}];
      console.log(JSON.stringify({fin: E.financialRows(fin), old: E.financialRows([{report_date: 'x'}]), costs: E.costRows(costs, race)}));
    """)
    assert '2006 interagency guidance' in out['fin'][-1]['report_date'] and 'screen for closer supervisory review' in out['fin'][-1]['report_date']
    assert 'not directly comparable' in out['old'][-1]['report_date']
    assert out['costs'][1] == {'Metric': 'Lender loans counted', '2024_Subject': 12}
    assert 'fewer than 50 loans in 2024' in out['costs'][-1]['Metric']


def test_area_excel_costs_sheet_has_national_column_and_caution():
    sheets = _node(r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x); }, charts: {}};
      require('./de_area_tables.js'); require('./de_area_export.js');
      var book;
      window.XLSX = {utils: {book_new: function () { book = {sheets: []}; return book; },
        aoa_to_sheet: function (aoa) { return {aoa: aoa}; }, book_append_sheet: function (b, ws, name) { b.sheets.push({name: name, aoa: ws.aoa}); },
        encode_cell: function () { return 'Z1'; }, decode_range: function () { return {s: {r: 0, c: 0}, e: {r: 0, c: 0}}; }, encode_range: function () { return 'A1'; }},
        writeFile: function () {}};
      var rd = {section2: {years: [2023, 2025], national_costs: NAT, by_purpose: {purchase: {
        loans_by_race_ethnicity: [{Metric: 'Total Loans', '2023': '31', '2025': '33'}], loans_by_loan_costs: COSTS}}}};
      window.DEAreaExport.build(rd, {years: [2023, 2025], filters: {actionTaken: 'origination', loanPurpose: ['home-purchase', 'refinance', 'home-equity']}}, {}, 'Test', null);
      console.log(JSON.stringify(book.sheets.filter(function (s) { return / Costs$/.test(s.name); }).map(function (s) { return s.aoa; })));
    """.replace('NAT', json.dumps(NAT)).replace('COSTS', json.dumps(COSTS)))
    assert sheets, 'no costs sheet'
    text = json.dumps(sheets[0])
    assert 'Nationally, 2025' in text and '13977384' in text
    assert 'Loans counted' in text and 'Based on fewer than 50 loans in at least one year' in text
