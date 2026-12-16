"""Branch geography for credit unions, the option states, the server refusal and the Section 1 labels."""
import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from justdata.apps.dataexplorer import lender_report_builder  # noqa: F401  (imported by core)
from justdata.apps.dataexplorer.lender_analysis import core, ncua_branches as nb, pushdown

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
EXPORT_JS = DE / 'static' / 'js' / 'de_lender_export.js'

OLD, NEW = date(2025, 12, 31), date(2026, 6, 30)


# ---- a fake BigQuery client for ncua_branches ------------------------------------------------

class _Job:
    def __init__(self, rows):
        self._rows = rows

    def result(self, timeout=None):
        return self._rows


class FakeBQ:
    """Answers the module's queries from small tables. Reads query parameters like BigQuery would."""

    def __init__(self, offices, cu=None, crosswalk=None, sod=None):
        self.offices = offices          # [{cu_number, cycle_date, country, county_fips}]
        self.cu = cu or {}              # {rssd: cu_number}
        self.crosswalk = crosswalk or {}  # {geoid5: market code}
        self.sod = sod                  # (year, branches) or None
        self.queries = []

    def query(self, sql, job_config=None):
        params = {p.name: (p.values if hasattr(p, 'values') else p.value)
                  for p in (job_config.query_parameters if job_config else [])}
        self.queries.append((sql, params))
        if 'MAX(cycle_date)' in sql and 'cu_branches_geo' in sql:
            return _Job([{'cycle_date': max(o['cycle_date'] for o in self.offices)}])
        if 'cu_financials' in sql:
            n = self.cu.get(params['rssd'])
            return _Job([{'cu_number': n, 'cu_name': 'CU'}] if n else [])
        if 'cu_branches_geo' in sql:
            counts = {}
            for o in self.offices:
                if (o['cu_number'] == params['cu_number'] and o['cycle_date'] == params['cycle_date']
                        and o['country'] == 'United States' and o['county_fips']):
                    counts[o['county_fips']] = counts.get(o['county_fips'], 0) + 1
            return _Job([{'county_fips': k, 'offices': v} for k, v in counts.items()])
        if 'IN UNNEST(@geoids)' in sql:
            return _Job([{'geoid5': g, 'code': self.crosswalk[g]} for g in params['geoids'] if g in self.crosswalk])
        if 'IN UNNEST(@codes)' in sql:
            return _Job([{'geoid5': g} for g, c in self.crosswalk.items() if c in params['codes']])
        if 'branchsight.sod' in sql:
            return _Job([{'year': self.sod[0], 'branches': self.sod[1]}] if self.sod else [{'year': '2025', 'branches': 0}])
        raise AssertionError(sql)


def _offices(cu, cycle, county_counts, country='United States'):
    return [{'cu_number': cu, 'cycle_date': cycle, 'country': country, 'county_fips': c}
            for c, n in county_counts.items() for _ in range(n)]


CROSSWALK = {'01001': 'A', '01003': 'A', '02001': 'B', '03001': 'C', '04001': 'D', '05001': 'E'}


# ---- latest cycle only -----------------------------------------------------------------------

def test_only_the_newest_cycle_is_used():
    rows = (_offices(7, OLD, {'05001': 50})                       # old cycle: all in metro E
            + _offices(7, NEW, {'01001': 10, '02001': 10}))         # new cycle: metros A and B
    client = FakeBQ(rows, cu={617677: 7}, crosswalk=CROSSWALK)
    g = nb.credit_union_branch_geography(client, '617677')
    assert g['cycle_date'] == NEW and g['total_offices'] == 20
    assert g['cbsa_codes'] == ['A', 'B']                          # E never appears
    assert '05001' not in g['county_geoids']
    # the cycle is passed as a parameter equal to the table's newest date, not written into the SQL
    office_query = [q for q in client.queries if 'COUNT(*) AS offices' in q[0]][0]
    assert office_query[1]['cycle_date'] == NEW
    assert '2026' not in office_query[0] and 'cycle_date = @cycle_date' in office_query[0]


def test_latest_cycle_follows_the_table_not_a_fixed_date():
    later = date(2027, 6, 30)
    rows = _offices(7, NEW, {'01001': 10}) + _offices(7, later, {'02001': 10})
    g = nb.credit_union_branch_geography(FakeBQ(rows, cu={1: 7}, crosswalk=CROSSWALK), 1)
    assert g['cycle_date'] == later and g['cbsa_codes'] == ['B']


def test_overseas_and_countyless_offices_are_not_counted():
    rows = (_offices(7, NEW, {'01001': 5})
            + _offices(7, NEW, {None: 3})
            + _offices(7, NEW, {'01001': 4}, country='Germany'))
    g = nb.credit_union_branch_geography(FakeBQ(rows, cu={1: 7}, crosswalk=CROSSWALK), 1)
    assert g['total_offices'] == 5


# ---- the 1% rule -----------------------------------------------------------------------------

def test_a_metro_needs_more_than_one_percent_of_offices():
    # 100 offices: metro D has exactly 1 (1.0%, not more than 1%), metro C has 2 (2%).
    rows = _offices(7, NEW, {'01001': 97, '03001': 2, '04001': 1})
    g = nb.credit_union_branch_geography(FakeBQ(rows, cu={1: 7}, crosswalk=CROSSWALK), 1)
    assert g['total_offices'] == 100
    assert g['cbsa_codes'] == ['A', 'C']
    assert g['offices_in_metros'] == {'A': 97, 'C': 2}


def test_offices_in_counties_outside_the_crosswalk_still_count_in_the_total():
    # Same as the bank path: the total includes every office, the metro count only mapped ones.
    rows = _offices(7, NEW, {'01001': 50, '99999': 50})
    g = nb.credit_union_branch_geography(FakeBQ(rows, cu={1: 7}, crosswalk=CROSSWALK), 1)
    assert g['total_offices'] == 100 and g['cbsa_codes'] == ['A']


def test_the_report_covers_every_county_in_the_selected_metros():
    rows = _offices(7, NEW, {'01001': 10})
    g = nb.credit_union_branch_geography(FakeBQ(rows, cu={1: 7}, crosswalk=CROSSWALK), 1)
    assert sorted(g['county_geoids']) == ['01001', '01003']


def test_queries_use_parameters_not_string_values():
    client = FakeBQ(_offices(7, NEW, {'01001': 10}), cu={617677: 7}, crosswalk=CROSSWALK)
    nb.credit_union_branch_geography(client, '617677')
    for sql, _ in client.queries:
        assert '617677' not in sql and '@' in sql or 'MAX(cycle_date)' in sql


# ---- option states (the three disabled reasons) ----------------------------------------------

def test_mortgage_company_is_refused_with_its_reason():
    o = nb.branch_option(FakeBQ([]), 'Mortgage Company', 12345)
    assert o['available'] is False and o['reason'] == "Mortgage companies don't report branch offices, so this option isn't available."


def test_credit_union_without_an_ncua_match_is_refused_with_its_reason():
    client = FakeBQ(_offices(7, NEW, {'01001': 1}), cu={})
    for rssd in (999, None, ''):
        o = nb.branch_option(client, 'Credit Union', rssd)
        assert o['available'] is False and o['reason'] == 'No NCUA branch record was found for this lender.'


def test_credit_union_with_offices_is_enabled_and_names_its_source():
    o = nb.branch_option(FakeBQ(_offices(7, NEW, {'01001': 1}), cu={5: 7}), 'Credit Union', 5)
    assert o['available'] is True and o['reason'] is None
    assert o['source'] == 'NCUA call report branch data, as of June 30, 2026'


def test_bank_without_a_sod_record_is_refused_with_its_reason():
    for rssd in (None, 123):
        o = nb.branch_option(FakeBQ([], sod=('2025', 0)), 'Bank or Affiliate', rssd)
        assert o['available'] is False and o['reason'] == 'No FDIC branch record was found for this lender.'


def test_bank_with_sod_branches_is_enabled():
    o = nb.branch_option(FakeBQ([], sod=('2025', 12)), 'Bank or Affiliate', 123)
    assert o['available'] is True and o['source'] == 'FDIC Summary of Deposits, as of June 30, 2025'


def test_the_panel_endpoint_uses_the_type_and_rssd_from_lenders18():
    from justdata.apps.dataexplorer import panel_data

    class Client(FakeBQ):
        def query(self, sql, job_config=None):
            if 'lenders18' in sql:
                return _Job([{'type_name': 'Credit Union', 'rssd': 5}])
            return super().query(sql, job_config)
    c = Client(_offices(7, NEW, {'01001': 1}), cu={5: 7})
    out = panel_data.lender_branch_option('A' * 20, client=c)
    assert out['available'] is True and out['kind'] == 'credit_union'
    with pytest.raises(ValueError):
        panel_data.lender_branch_option('bad', client=c)


def test_panel_never_hides_the_option_and_ties_the_reason_to_it():
    html = (DE / 'templates' / 'report_panel.html').read_text(encoding='utf-8')
    js = (DE / 'static' / 'js' / 'de_panel.js').read_text(encoding='utf-8')
    # The option's state lives in de_panel_util.js (branchOptionState); de_panel.js moves the choice.
    js += (DE / 'static' / 'js' / 'de_panel_util.js').read_text(encoding='utf-8')
    assert 'id="dePBranchInput"' in html and 'id="dePBranchReason"' in html
    assert "$('dePBranchOpt').hidden" not in js
    assert "setAttribute('aria-describedby', 'dePBranchReason')" in js and 'input.disabled = blocked' in js
    assert "setRadio('geo', 'loan_cbsas')" in js


def test_branch_option_route_is_registered():
    from justdata.main.app import create_app
    rules = {r.rule: r.endpoint for r in create_app().url_map.iter_rules()}
    assert rules['/dataexplorer/api/lender-branch-option'] == 'dataexplorer.api_lender_branch_option'


# ---- run_lender_analysis: server-side refusal, credit union path, bank path unchanged ---------

GEOIDS = ['01001', '01003']


class Tracker:
    def __init__(self):
        self.done = None

    def update_progress(self, *a, **k):
        pass

    def complete(self, success=True, error=None):
        self.done = (success, error)


@pytest.fixture
def run(monkeypatch):
    import justdata.apps.dataexplorer.data_utils as du
    import justdata.apps.dataexplorer.lender_background as lb

    def go(lender, execute=None, cu_geo=None, details=None):
        class Client:
            def query(self, *a, **k):
                raise RuntimeError('not available in this test')
        monkeypatch.setattr(core, 'get_bigquery_client', lambda *a, **k: Client())
        monkeypatch.setattr(core, 'execute_query', execute or (lambda client, sql, *a, **k: [{'geoid5': g, 'county_state': f'County {g}'} for g in GEOIDS]))
        monkeypatch.setattr(du, 'get_lender_details_by_lei', lambda *a, **k: details)
        monkeypatch.setattr(du, 'get_gleif_data_by_lei', lambda *a, **k: None)
        monkeypatch.setattr(lb, 'build_lender_background', lambda *a, **k: {})
        monkeypatch.setattr(core, '_generate_peer_data_sheet_for_excel', lambda *a, **k: [])
        monkeypatch.setattr(core, '_format_all_metros_for_excel', lambda *a, **k: [])
        if cu_geo is not None:
            monkeypatch.setattr(nb, 'credit_union_branch_geography', lambda client, rssd: cu_geo)
        rows = [{'year': 2025, 'loan_purpose': '1', 'geoid5': g, 'tract_minority_population_percent': 35.0,
                 'total_originations': 10, 'total_loan_amount': 2000000, 'mmct_originations': 1,
                 'hispanic_originations': 1, 'loans_with_demographic_data': 10, 'avg_loan_amount': 200000.0,
                 'avg_property_value': 300000.0, 'avg_interest_rate': 6.5, 'avg_total_loan_costs': 5000.0,
                 'avg_origination_charges': 1000.0} for g in GEOIDS]

        def fake_run_query(client, sql, params, label='query', timeout=0):
            data = {'peer selection volumes': [{'lei': 'SUBJECT', 'purpose_name': 'purchase', 'total_volume': 100.0, 'loans': 10, 'type_name': 'Bank'},
                                               {'lei': 'P1', 'purpose_name': 'purchase', 'total_volume': 110.0, 'loans': 10, 'type_name': 'Bank'}],
                    'all metros': [{k: v for k, v in r.items()} for r in rows],
                    'subject lender': rows,
                    'peers': [{k: v for k, v in r.items() if k != 'geoid5'} for r in rows]}[label]
            return data, {'label': label}
        monkeypatch.setattr(core.pushdown, 'run_query', fake_run_query)
        tracker = Tracker()
        wizard = {'lender': dict(lender, name='L', lei='SUBJECT'), 'geography_scope': 'branch_cbsas',
                  'comparison_group': 'peers', 'years': [2025], 'filters': {}}
        return core.run_lender_analysis(wizard, None, tracker), tracker
    return go


def test_forced_branch_request_for_a_mortgage_company_gets_the_plain_reason(run):
    result, tracker = run({'type_name': 'Mortgage Company', 'rssd': '123'})
    assert result == {'success': False, 'error': nb.REASON_MORTGAGE}
    assert tracker.done == (False, nb.REASON_MORTGAGE)


def test_forced_branch_request_for_a_credit_union_without_a_match_gets_the_plain_reason(run):
    result, _ = run({'type_name': 'Credit Union', 'rssd': '123'},
                    cu_geo={'available': False, 'reason': nb.REASON_CREDIT_UNION})
    assert result == {'success': False, 'error': 'No NCUA branch record was found for this lender.'}
    result, _ = run({'type_name': 'Credit Union'})
    assert result['error'] == 'No NCUA branch record was found for this lender.'


def test_forced_branch_request_for_a_bank_with_no_sod_gets_the_plain_reason_not_the_debug_string(run):
    def execute(client, sql, *a, **k):
        if 'COUNT(*) as total_branches' in sql and 'MIN(' not in sql:
            return [{'total_branches': 0}]
        if 'SELECT DISTINCT CAST(year AS STRING) as year_str' in sql and 'rssd' not in sql:
            return [{'year_str': '2025'}]
        return []
    result, _ = run({'type_name': 'Bank or Affiliate', 'rssd': '123'}, execute=execute)
    assert result == {'success': False, 'error': 'No FDIC branch record was found for this lender.'}
    result, _ = run({'type_name': 'Bank or Affiliate'}, execute=execute)
    assert result['error'] == 'No FDIC branch record was found for this lender.'


def test_credit_union_branch_run_succeeds_and_records_its_source(run):
    geo = {'available': True, 'kind': 'credit_union', 'cu_number': 7, 'cycle_date': NEW, 'total_offices': 20,
           'offices_in_metros': {'A': 20}, 'cbsa_codes': ['A'], 'county_geoids': GEOIDS,
           'source': nb.credit_union_source_text(NEW)}
    result, _ = run({'type_name': 'Credit Union', 'rssd': '617677'}, cu_geo=geo)
    assert result['success'] is True
    md = result['metadata']
    assert md['branch_data_kind'] == 'credit_union'
    assert md['branch_source'] == 'NCUA call report branch data, as of June 30, 2026'
    assert md['geography'] == '2 counties'


def test_bank_path_is_unchanged_and_never_touches_the_credit_union_code(run, monkeypatch):
    def boom(*a, **k):
        raise AssertionError('credit union path used for a bank')
    monkeypatch.setattr(nb, 'credit_union_branch_geography', boom)
    seen = []

    def execute(client, sql, *a, **k):
        seen.append(sql)
        if 'COUNT(*) as total_branches' in sql and 'MIN(' not in sql:
            return [{'total_branches': 40}]
        if 'MIN(' in sql:
            return [{'total_branches': 40}]
        if 'SELECT DISTINCT CAST(year AS STRING) as year_str' in sql:
            return [{'year_str': '2025'}]
        if 'HAVING (COUNT(*) / 40) > 0.01' in sql:
            return [{'cbsa_code': '12060'}]
        if 'FROM `justdata-ncrc.shared.cbsa_to_county`' in sql and 'IN (\'12060\')' in sql:
            return [{'geoid5': g} for g in GEOIDS]
        if 'county_state' in sql:
            return [{'geoid5': g, 'county_state': f'County {g}'} for g in GEOIDS]
        return []
    result, _ = run({'type_name': 'Bank or Affiliate', 'rssd': '852218'}, execute=execute)
    assert result['success'] is True
    md = result['metadata']
    assert md['branch_data_kind'] == 'bank' and md['branch_source'] == 'FDIC Summary of Deposits, as of June 30, 2025'
    assert md['geography'] == '2 counties'
    assert any('branchsight.sod' in q and 'HAVING' in q for q in seen)


# ---- wording and Section 1 labels (Excel notes, builder flags) -------------------------------

def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def _notes(meta, rd):
    return _node(f"""
      const E = require({json.dumps(str(EXPORT_JS))});
      const rows = E.notesRows({json.dumps(meta)}, {json.dumps(rd)}, 'now');
      const text = (k) => (rows.find(r => r[0] === k) || [])[1];
      console.log(JSON.stringify({{
        branchData: text('Branch Data:'),
        method: rows.find(r => String(r[0]).indexOf('more than 1%') !== -1)[1],
        s1: text('Section 1 Scope:'),
        contents: E.contentsRows([], 'X', 'now', E.scopeLine(E.section1Scope({json.dumps(rd)}, {json.dumps(meta)})))[3]
      }}));""")


def test_excel_notes_name_the_right_branch_source_for_each_lender_type():
    bank = _notes({'lender': {'name': 'B', 'type_name': 'Bank or Affiliate'}, 'branch_source': 'FDIC Summary of Deposits, as of June 30, 2025', 'hmda_filters': {}}, {'years': [2025]})
    assert 'FDIC Summary of Deposits' in bank['branchData'] and 'June 30' in bank['branchData']
    assert 'based on FDIC Summary of Deposits, as of June 30, 2025' in bank['method'] and 'total branches' in bank['method']
    cu = _notes({'lender': {'name': 'C', 'type_name': 'Credit Union'}, 'branch_source': 'NCUA call report branch data, as of June 30, 2026', 'hmda_filters': {}}, {'years': [2025]})
    assert 'NCUA' in cu['branchData'] and 'FDIC' not in cu['branchData'] and 'FDIC' not in cu['method']
    assert 'based on NCUA call report branch data, as of June 30, 2026' in cu['method'] and 'total offices' in cu['method']
    # a credit union run with another geography still gets NCUA wording (from the lender type)
    other = _notes({'lender': {'name': 'C', 'type_name': 'Credit Union'}, 'hmda_filters': {}}, {'years': [2025]})
    assert 'NCUA' in other['branchData'] and 'FDIC' not in other['method']


def test_section1_scope_is_labeled_only_where_it_is_true():
    nat = _notes({'lender': {'name': 'B'}, 'hmda_filters': {}},
                 {'years': [2025], 'section1_scope': {'loan_purpose': 'nationwide', 'loan_amounts': 'selected_geography', 'all_metros': 'nationwide'}})
    assert 'S1-Loan Purpose and S1-Metros are nationwide' in nat['s1']
    assert 'S1-Loan Amounts covers the selected geography only' in nat['s1']
    assert 'BG sheets' in nat['s1']
    assert 'Section 1 sheets marked nationwide' in nat['contents'][0]
    # no nationwide rows: nothing is called nationwide
    sel = _notes({'lender': {'name': 'B'}, 'hmda_filters': {}},
                 {'years': [2025], 'section1_scope': {'loan_purpose': 'selected_geography', 'loan_amounts': 'selected_geography', 'all_metros': None}})
    assert 'S1-Loan Purpose and' not in sel['s1'] and 'cover the selected geography only' in sel['s1']
    assert 'nationwide' not in sel['s1'] and 'S1-All Metros' not in sel['s1']
    assert 'selected geography only' in sel['contents'][0] and 'describe the lender as a whole' in sel['contents'][0]


def test_sheet_notes_say_nationwide_or_selected_geography():
    out = _node(f"""
      const E = require({json.dumps(str(EXPORT_JS))});
      const nat = E.section1Scope({{section1_scope: {{loan_purpose: 'nationwide', loan_amounts: 'selected_geography', all_metros: 'nationwide'}}}}, {{}});
      const none = E.section1Scope({{section1_scope: {{loan_purpose: 'selected_geography', loan_amounts: 'selected_geography', all_metros: null}}}}, {{}});
      const old = E.section1Scope({{}}, {{national_data_unavailable: true}});
      console.log(JSON.stringify({{nat, none, old, note: E.NATIONWIDE_NOTE}}));""")
    assert out['nat'] == {'purpose': True, 'amounts': False, 'metros': True}
    assert out['none'] == {'purpose': False, 'amounts': False, 'metros': False}
    assert out['old']['purpose'] is False
    assert out['note'] == 'Nationwide: this lender’s loans across the US under the report’s filters, not limited to the selected geography.'


def _builder_rows():
    return [{'year': 2025, 'loan_purpose': '1', 'geoid5': '01001', 'tract_minority_population_percent': 35.0,
             'total_originations': 10, 'total_loan_amount': 2000000, 'mmct_originations': 1,
             'hispanic_originations': 1, 'loans_with_demographic_data': 10, 'avg_loan_amount': 200000.0,
             'avg_property_value': 300000.0, 'avg_interest_rate': 6.5, 'avg_total_loan_costs': 5000.0,
             'avg_origination_charges': 1000.0}]


@pytest.mark.parametrize('with_national, purpose, metros', [(True, 'nationwide', 'nationwide'), (False, 'selected_geography', None)])
def test_builder_records_which_section1_tables_are_nationwide(monkeypatch, with_national, purpose, metros):
    from justdata.apps.dataexplorer.lender_report_builder import build_lender_report
    rows = _builder_rows()
    rd = build_lender_report(subject_hmda_data=rows, peer_hmda_data=[{k: v for k, v in r.items() if k != 'geoid5'} for r in rows],
                             lender_info={'name': 'L', 'lei': 'SUBJECT'}, years=[2025], census_data={}, historical_census_data={},
                             hud_data={}, progress_tracker=None, action_taken=['1'],
                             all_metros_data=rows if with_national else [], geography_scope='all_cbsas')
    assert rd['section1_scope'] == {'loan_purpose': purpose, 'loan_amounts': 'selected_geography', 'all_metros': metros}


@pytest.mark.parametrize('md, has, lacks', [
    ({'branch_data_kind': 'credit_union', 'branch_source': 'NCUA call report branch data, as of June 30, 2026'},
     ['NCUA call report branch data (the latest cycle)', 'based on NCUA call report branch data, as of June 30, 2026', 'total offices'], ['Summary of Deposits']),
    ({'branch_data_kind': 'bank', 'branch_source': 'FDIC Summary of Deposits, as of June 30, 2025'},
     ['FDIC Summary of Deposits (SOD) data, as of June 30', 'based on FDIC Summary of Deposits, as of June 30, 2025', 'total branches'], ['NCUA']),
    ({}, ['based on FDIC Summary of Deposits, as of June 30 of the latest year'], ['NCUA']),
])
def test_methods_partial_names_the_source_for_the_lender_type(md, has, lacks):
    from flask import render_template
    from justdata.main.app import create_app
    app = create_app()
    with app.test_request_context('/'):
        html = render_template('partials/_lender_report_methodology.html', metadata=md)
    for t in has:
        assert t in html
    for t in lacks:
        assert t not in html


# ---- review follow-ups ------------------------------------------------------------------------

def test_mortgage_company_wording_in_the_excel_notes_and_the_methods_partial():
    m = _notes({'lender': {'name': 'M', 'type_name': 'Mortgage Company'}, 'hmda_filters': {}}, {'years': [2025]})
    assert 'Mortgage companies don’t report branch offices' in m['branchData']
    assert 'Not available for this lender' in m['method'] and 'based on' not in m['method']
    assert 'FDIC' not in m['method'] and 'NCUA' not in m['method'] and '()' not in m['method']
    from flask import render_template
    from justdata.main.app import create_app
    with create_app().test_request_context('/'):
        html = render_template('partials/_lender_report_methodology.html',
                               metadata={'branch_data_kind': 'mortgage'})
    assert 'Not available for this lender. Mortgage companies don’t report branch offices.' in html
    assert 'Summary of Deposits' not in html and 'NCUA' not in html


def test_the_panel_never_submits_a_disabled_choice_and_waits_for_the_check():
    js = (DE / 'static' / 'js' / 'de_panel.js').read_text(encoding='utf-8')
    # The radio helper moved to de_panel_util.js (formHelpers); it skips disabled choices.
    util = (DE / 'static' / 'js' / 'de_panel_util.js').read_text(encoding='utf-8')
    assert ':checked:not(:disabled)' in util
    assert "S.branch === null) return 'Checking branch records…'" in js
    assert "The geography was changed to metros with at least 1% of the lender’s loans." in js
    html = (DE / 'templates' / 'report_panel.html').read_text(encoding='utf-8')
    assert 'id="dePBranchReason" aria-live="polite"' in html


def test_credit_union_request_without_an_rssd_gets_it_from_lenders18(run, monkeypatch):
    seen = {}

    def fake_geo(client, rssd):
        seen['rssd'] = rssd
        return {'available': True, 'kind': 'credit_union', 'cu_number': 7, 'cycle_date': NEW, 'total_offices': 20,
                'offices_in_metros': {'A': 20}, 'cbsa_codes': ['A'], 'county_geoids': GEOIDS,
                'source': nb.credit_union_source_text(NEW)}
    monkeypatch.setattr(nb, 'credit_union_branch_geography', fake_geo)
    result, _ = run({'type_name': 'Credit Union'}, details={'type_name': 'Credit Union', 'rssd': '617677'})
    assert result['success'] is True and seen['rssd'] == '617677'


@pytest.mark.parametrize('lei', ['', 'bad', 'A' * 19])
def test_branch_option_endpoint_rejects_a_missing_or_malformed_lei(lei):
    from justdata.main.app import create_app
    app = create_app()
    app.config['TESTING'] = True
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['firebase_user'] = {'uid': 'test', 'email': 'test@example.org', 'email_verified': True}
        sess['user_type'] = 'admin'
    resp = client.get('/dataexplorer/api/lender-branch-option?lei=' + lei)
    assert resp.status_code == 400 and resp.get_json()['success'] is False
    from justdata.apps.dataexplorer import panel_data
    with pytest.raises(ValueError):
        panel_data.lender_branch_option(lei, client=object())
