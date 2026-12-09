"""Credit union version of the Lender Background (NCUA call report data).

BigQuery is replaced by a fake client that answers by query shape, so these run offline.
The live check against the real tables is described in the pull request, not here.
"""
import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from justdata.apps.dataexplorer import lender_background as lb
from justdata.apps.dataexplorer.lender_background import ncua, records

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
BG_JS = (DE / 'static' / 'js' / 'de_lender_background.js').as_posix()
PROFILE_JS = (DE / 'static' / 'js' / 'de_lender_profile.js').as_posix()  # Table A, loaded first on the page
EXPORT_JS = (DE / 'static' / 'js' / 'de_lender_export.js').as_posix()

LEI = '5493003GQDUH26DNNH17'
YEARS = [2023, 2024, 2025]


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def _param(job_config, name):
    return next(p for p in job_config.query_parameters if p.name == name)


class FakeClient:
    """Answers by query shape. `fail` names routes that raise, to test that each part fails on its own."""

    def __init__(self, cu_rows=None, fin_rows=None, office_rows=None, market_rows=None,
                 census=(2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026), fail=()):
        self.cu_rows = cu_rows if cu_rows is not None else [_cu_row()]
        self.fin_rows = fin_rows if fin_rows is not None else []
        self.office_rows = office_rows if office_rows is not None else []
        self.market_rows = market_rows if market_rows is not None else []
        self.census = census
        self.fail = set(fail)
        self.calls = []

    def query(self, sql, job_config=None):
        self.calls.append((sql, job_config))
        if 'quarter = 4 AND year IN UNNEST(@years)' in sql and 'cu_financials' in sql:
            route, rows = 'financials', self.fin_rows
        elif 'WITH census AS' in sql:
            route, rows = 'offices', self.office_rows
        elif 'office_markets AS' in sql:
            route, rows = 'markets', self.market_rows
        elif 'SELECT DISTINCT CAST(year AS INT64) AS year FROM `justdata-ncrc.shared.census_legacy`' in sql:
            route, rows = 'census', [{'year': y} for y in self.census]
        elif 'latest_cycle_all' in sql:
            route, rows = 'find', self.cu_rows
        else:
            raise AssertionError('unexpected query: ' + sql[:120])
        if route in self.fail:
            raise RuntimeError(f'{route} down')
        client = self

        class Job:
            def result(self_inner):
                return rows
        return Job()


def _cu_row(**kw):
    row = {'cu_number': 5536, 'rssd': 617677, 'cycle_date': dt.date(2026, 6, 30), 'cu_name': 'NAVY FEDERAL CREDIT UNION',
           'cu_type': '1', 'cu_type_label': 'Federal credit union (federally insured)', 'year_opened': 1947,
           'low_income_designation': False, 'minority_depository_institution': False, 'city': 'VIENNA', 'state': 'VA',
           'members': 15517448, 'total_assets': 204364276193, 'latest_cycle_all': dt.date(2026, 6, 30)}
    row.update(kw)
    return row


def _fin(date, **kw):
    row = {'cycle_date': dt.date.fromisoformat(date), 'year': int(date[:4]), 'quarter': 4,
           'total_assets': 197166186107, 'total_shares_deposits': 166562741221, 'total_loans_leases': 142618432764,
           'first_lien_1_4_family': 56609804153, 'junior_lien_1_4_family': 8607906106,
           'loans_to_shares_pct': 85.62, 'net_worth_ratio_pct': 11.36}
    row.update(kw)
    return row


def _office(date, offices=100, no_tract=10, lmi_known=80, lmi=20, min_known=85, minority=30, abroad=2):
    return {'cycle_date': dt.date.fromisoformat(date), 'year': int(date[:4]), 'offices': offices,
            'offices_outside_us': abroad, 'offices_no_tract': no_tract, 'lmi_known': lmi_known, 'lmi_offices': lmi,
            'minority_known': min_known, 'minority_offices': minority}


CU_INFO = {'lei': LEI, 'rssd': '0000617677', 'type_name': 'Credit Union', 'name': 'Navy Federal Credit Union'}


@pytest.fixture(autouse=True)
def _no_loan_feature_queries(monkeypatch):
    monkeypatch.setattr(records, 'loan_features', lambda client, lei, year: {'available': True, 'has_data': True, 'year': year})
    monkeypatch.setattr(records, 'purpose_mix', lambda client, lei, year: [{'label': 'Home purchase'}])
    # The shared Lender profile's HMDA volume and rank (lender_background/profile.py) is tested on its own.
    from justdata.apps.dataexplorer.lender_background import profile as _profile
    monkeypatch.setattr(_profile, 'hmda_activity', lambda client, lei, year: None)


# ---- 1. Profile --------------------------------------------------------------------------------------

def test_profile_for_each_charter_type_says_who_charters_and_insures():
    fed = ncua.find_credit_union(FakeClient(cu_rows=[_cu_row(cu_type='1')]), '0000617677')
    state_ins = ncua.find_credit_union(FakeClient(cu_rows=[_cu_row(cu_type='2', cu_type_label='State credit union, federally insured')]), '617677')
    state_not = ncua.find_credit_union(FakeClient(cu_rows=[_cu_row(cu_type='3', cu_type_label='State credit union, not federally insured')]), '617677')
    assert 'Chartered and supervised by the National Credit Union Administration' in fed['regulation_text']
    assert 'insured by NCUA' in fed['regulation_text']
    assert 'State charter' in state_ins['regulation_text'] and 'federally insured by NCUA' in state_ins['regulation_text']
    assert 'chartered and supervised by' not in state_ins['regulation_text'].lower()
    assert 'Not federally insured' in state_not['regulation_text'] and 'not insured by NCUA' in state_not['regulation_text']
    assert fed['cu_number'] == 5536 and fed['rssd'] == 617677 and fed['year_opened'] == 1947
    assert fed['city'] == 'Vienna' and fed['state'] == 'VA' and fed['members'] == 15517448
    assert fed['total_assets_dollars'] == 204364276193 and fed['as_of'] == '2026-06-30'


def test_profile_leaves_unknown_minority_status_unknown():
    cu = ncua.find_credit_union(FakeClient(cu_rows=[_cu_row(minority_depository_institution=None, cycle_date=dt.date(2021, 12, 31))]), '617677')
    assert cu['minority_depository_institution'] is None
    assert cu['not_latest_cycle'] is True   # last record is older than the latest data loaded


def test_profile_matches_on_a_parameterized_rssd():
    client = FakeClient()
    ncua.find_credit_union(client, '0000617677')
    sql, cfg = client.calls[0]
    assert '617677' not in sql and _param(cfg, 'rssd').value == 617677
    assert ncua.find_credit_union(FakeClient(cu_rows=[]), '617677') is None
    assert ncua.find_credit_union(FakeClient(), None) is None
    assert ncua.find_credit_union(FakeClient(), '0000000000') is None


# ---- 2. Financials: shape and units ----------------------------------------------------------------

def test_financials_are_whole_dollars_with_first_lien_share():
    client = FakeClient(fin_rows=[_fin('2024-12-31', total_loans_leases=1000, first_lien_1_4_family=400, junior_lien_1_4_family=100),
                                  _fin('2025-12-31')])
    rows = ncua.year_end_financials(client, 617677, YEARS)
    assert [r['report_date'] for r in rows] == ['2024-12-31', '2025-12-31']
    first = rows[0]
    assert first['residential_share_of_loans_pct'] == 40.0     # first lien only: 400 / 1000, junior liens left out
    assert first['junior_lien_1_4_family_dollars'] == 100
    assert rows[1]['total_assets_dollars'] == 197166186107     # not divided into thousands
    assert not any(k.endswith('_000s') for r in rows for k in r)
    sql, cfg = client.calls[0]
    assert '5536' not in sql and '617677' not in sql and _param(cfg, 'rssd').value == 617677
    assert 'ROW_NUMBER() OVER (PARTITION BY cycle_date' in sql      # one charter number per cycle
    assert list(_param(cfg, 'years').values) == YEARS


def test_financials_handle_zero_loans():
    rows = ncua.year_end_financials(FakeClient(fin_rows=[_fin('2025-12-31', total_loans_leases=0, first_lien_1_4_family=0)]), 617677, YEARS)
    assert rows[0]['residential_share_of_loans_pct'] is None


# ---- 3. Offices: known-tract base and the small-number rule ---------------------------------------------

def test_office_shares_use_known_tract_base():
    rows = ncua.finish_office_rows([_office('2025-12-31', offices=100, no_tract=10, lmi_known=80, lmi=20, min_known=85, minority=30)],
                                   [2025])
    r = rows[0]
    assert r['lmi_pct'] == 25.0                      # 20 of 80 offices with a known tract and income class, not of 100
    assert r['minority_pct'] == round(30 / 85 * 100, 1)
    assert r['offices'] == 100 and r['offices_no_tract'] == 10 and r['offices_outside_us'] == 2
    assert r['tract_data_available'] is True and r['cycle_date'] == '2025-12-31'


def test_office_shares_hidden_under_the_branch_minimum():
    just_under = records.MIN_BRANCHES_FOR_PCT - 1
    rows = ncua.finish_office_rows([_office('2025-12-31', offices=30, no_tract=21, lmi_known=just_under, lmi=3,
                                            min_known=records.MIN_BRANCHES_FOR_PCT, minority=5)], [2025])
    assert rows[0]['lmi_pct'] is None and rows[0]['lmi_offices'] == 3     # counts stay, no percentage
    assert rows[0]['minority_pct'] == 50.0                                 # exactly at the minimum is shown


def test_year_without_tract_data_shows_counts_only():
    client = FakeClient(office_rows=[_office('2018-12-31'), _office('2025-12-31')], census=(2025, 2026))
    rows = ncua.office_trend(client, 617677, [2018, 2025], '2025-12-31')
    old, new = rows
    assert old['tract_data_available'] is False
    assert old['offices'] == 100 and old['offices_no_tract'] == 10
    assert old['lmi_pct'] is None and old['lmi_known'] is None and old['lmi_offices'] is None and old['minority_pct'] is None
    assert new['lmi_pct'] == 25.0


def test_office_query_is_parameterized_and_defines_tracts_like_the_bank_table():
    client = FakeClient(office_rows=[])
    ncua.office_trend(client, 617677, YEARS, '2026-06-30')
    sql, cfg = next(c for c in client.calls if 'WITH census AS' in c[0])
    assert '617677' not in sql and '2026-06-30' not in sql and _param(cfg, 'rssd').value == 617677
    assert list(_param(cfg, 'lmi_levels').values) == [1, 2]
    assert _param(cfg, 'minority_min').value == 50
    assert _param(cfg, 'latest_cycle').value.isoformat() == '2026-06-30'
    assert "country = 'United States'" in sql


# ---- 4. Offices versus lending ------------------------------------------------------------------------

def test_market_rules_hide_small_bases():
    rows = [{'market': 'A', 'offices': 3, 'office_share_pct': 60.0, 'originations': 10, 'origination_share_pct': 50.0,
             'total_originations': 20, 'total_offices': 5}]
    out = ncua.apply_market_rules([dict(rows[0])])[0]
    assert out['office_share_pct'] is None and out['origination_share_pct'] is None
    ok = ncua.apply_market_rules([dict(rows[0], total_originations=30, total_offices=10)])[0]
    assert ok['office_share_pct'] == 60.0 and ok['origination_share_pct'] == 50.0


def test_market_query_is_parameterized_and_counts_offices_not_deposits():
    client = FakeClient(market_rows=[])
    ncua.offices_vs_lending(client, 617677, LEI, '2026-06-30', 2025)
    sql, cfg = client.calls[0]
    assert LEI not in sql and '617677' not in sql
    assert _param(cfg, 'rssd').value == 617677 and _param(cfg, 'lei').value == LEI and _param(cfg, 'hmda_year').value == 2025
    assert 'deposits' not in sql.lower() and "action_taken = '1'" in sql


def test_build_ties_markets_to_latest_cycle_and_hmda_year():
    client = FakeClient(fin_rows=[_fin('2025-12-31')], office_rows=[_office('2025-12-31'), _office('2026-06-30')],
                        market_rows=[{'market': 'Washington-Arlington-Alexandria, DC-VA-MD-WV', 'offices': 48, 'office_share_pct': 13.3,
                                      'originations': 7219, 'origination_share_pct': 9.0, 'total_originations': 80547, 'total_offices': 362}])
    out = lb.build_lender_background(client, CU_INFO, YEARS)
    assert out['cu_markets']['cycle_date'] == '2026-06-30'
    assert out['cu_markets']['hmda_year'] == 2025      # the latest analysis year, not the 2026 cycle
    assert out['cu_markets']['rows'][0]['offices'] == 48


# ---- 5. Not-available notes, notices and independence of parts -----------------------------------------

def test_credit_union_output_carries_not_available_notes_instead_of_bank_tables():
    out = lb.build_lender_background(FakeClient(fin_rows=[_fin('2025-12-31')], office_rows=[_office('2025-12-31')]), CU_INFO, YEARS)
    assert out['lender_kind'] == 'credit_union' and out['units'] == 'dollars'
    topics = {n['topic']: n['text'] for n in out['not_available']}
    assert 'Community Reinvestment Act' in topics['CRA exam ratings']
    assert 'NCUA call report files do not record mergers' in topics['Structural history and mergers']
    assert out['institution'] is None and out['history'] == [] and out['cra_ratings'] == [] and out['branches'] == []
    assert 'not_fdic_insured' not in out
    assert out['loan_features']['available'] is True and out['purpose_mix']
    assert out['credit_union']['name'] == 'Navy Federal Credit Union'


def test_each_credit_union_part_fails_on_its_own():
    out = lb.build_lender_background(FakeClient(fin_rows=[_fin('2025-12-31')], office_rows=[_office('2025-12-31')],
                                                fail={'offices'}), CU_INFO, YEARS)
    assert out['cu_financials'] and out['cu_offices'] == []
    assert any('NCUA office data could not be retrieved' in n for n in out['notes'])
    assert out['loan_features']['available'] is True
    out = lb.build_lender_background(FakeClient(office_rows=[_office('2025-12-31')], fail={'financials'}), CU_INFO, YEARS)
    assert out['cu_financials'] == [] and out['cu_offices']
    assert any('financials could not be retrieved' in n for n in out['notes'])


def test_missing_years_and_missing_tract_data_are_noted():
    client = FakeClient(fin_rows=[_fin('2025-12-31')], office_rows=[_office('2023-12-31'), _office('2025-12-31')], census=(2025, 2026))
    out = lb.build_lender_background(client, CU_INFO, YEARS)
    joined = ' '.join(out['notes'])
    assert 'no year-end record for this credit union for 2023, 2024' in joined
    assert 'not available in NCRC' in joined and '2023' in joined


def test_stale_record_is_flagged():
    client = FakeClient(cu_rows=[_cu_row(cycle_date=dt.date(2024, 12, 31))])
    out = lb.build_lender_background(client, CU_INFO, YEARS)
    assert any('may have merged or closed' in n for n in out['notes'])


# ---- 6. No match and mortgage companies ------------------------------------------------------------------

def test_credit_union_with_no_ncua_match_gets_a_note_and_loan_features():
    out = lb.build_lender_background(FakeClient(cu_rows=[]), CU_INFO, YEARS)
    assert out['lender_kind'] == 'credit_union_no_match' and out['no_match_reason'] == 'not_found'
    assert 'No NCUA call report record was found' in out['kind_note'] and 'RSSD' in out['kind_note']
    assert 'service organization' not in out['kind_note'] and 'do not file' not in out['kind_note']   # no inferred cause
    assert 'cu_financials' not in out and out['financials'] == [] and out['institution'] is None
    assert out['loan_features']['available'] is True


def test_credit_union_without_an_rssd_or_with_ncua_down():
    out = lb.build_lender_background(FakeClient(), dict(CU_INFO, rssd=None), YEARS)
    assert out['no_match_reason'] == 'no_rssd' and 'No RSSD ID' in out['kind_note']
    client = FakeClient()
    out = lb.build_lender_background(client, dict(CU_INFO, rssd='-1'), YEARS)
    assert out['no_match_reason'] == 'no_rssd' and client.calls == []     # HMDA's -1 is "none on file"
    out = lb.build_lender_background(FakeClient(fail={'find'}), CU_INFO, YEARS)
    assert out['no_match_reason'] == 'error' and 'could not be retrieved' in out['kind_note']
    assert out['notes'] == []      # the one kind note says it; no second warning


def test_mortgage_company_gets_a_note_and_no_fdic_or_ncua_lookup(monkeypatch):
    def boom(*a, **k):
        raise AssertionError('should not be called for a mortgage company')
    monkeypatch.setattr(lb.fdic, 'find_institution', boom)
    client = FakeClient()
    out = lb.build_lender_background(client, {'lei': LEI, 'rssd': '0000123456', 'type_name': 'Mortgage Company'}, YEARS)
    assert out['lender_kind'] == 'mortgage_company'
    assert 'mortgage company' in out['kind_note'] and 'HMDA' in out['kind_note']
    assert client.calls == []
    assert out['loan_features']['available'] is True


# ---- 7. Bank output unchanged -------------------------------------------------------------------------------

@pytest.mark.parametrize('type_name', ['Bank or Affiliate', None, 'Something else'])
def test_bank_path_is_unchanged(monkeypatch, type_name):
    inst = {'name': 'Test Bank', 'cert': 123, 'occ_charter': None}
    monkeypatch.setattr(lb.fdic, 'find_institution', lambda rssd: inst)
    monkeypatch.setattr(lb.fdic, 'structural_history', lambda cert: [])
    monkeypatch.setattr(lb.fdic, 'year_end_financials', lambda cert, years: [{'report_date': '2025-12-31'}])
    monkeypatch.setattr(records, 'branch_trend', lambda client, rssd, years: [{'year': 2025, 'branches': 12}])
    monkeypatch.setattr(records, 'deposits_vs_lending', lambda *a: [{'market': 'X'}])
    monkeypatch.setattr(records, 'cra_ratings', lambda *a: [{'rating_name': 'Outstanding'}])
    client = FakeClient()
    out = lb.build_lender_background(client, {'lei': LEI, 'rssd': '0000376273', 'type_name': type_name}, YEARS)
    assert client.calls == []        # no NCUA query for banks
    assert 'lender_kind' not in out and 'kind_note' not in out and 'credit_union' not in out
    assert out['institution'] is inst and out['financials'] == [{'report_date': '2025-12-31'}]
    assert out['branches'] == [{'year': 2025, 'branches': 12}] and out['markets']['rows'] == [{'market': 'X'}]
    assert out['cra_ratings'] == [{'rating_name': 'Outstanding'}] and out['loan_features']['available'] is True
    assert set(out) == {'years', 'years_label', 'notes', 'profile', 'institution', 'history', 'acquisitions_in_window', 'financials',
                        'branches', 'markets', 'cra_ratings', 'loan_features', 'purpose_mix'}


def test_bank_without_fdic_record_keeps_its_note(monkeypatch):
    monkeypatch.setattr(lb.fdic, 'find_institution', lambda rssd: None)
    out = lb.build_lender_background(FakeClient(), {'lei': LEI, 'rssd': '0000376273', 'type_name': 'Bank or Affiliate'}, YEARS)
    assert out['not_fdic_insured'] is True and out['institution'] is None


# ---- 8. Page script and Excel export (run in node) -------------------------------------------------------------

BG_FIXTURE = {
    'lender_kind': 'credit_union', 'years': [2025], 'years_label': '2025', 'notes': [], 'units': 'dollars',
    'credit_union': {'name': 'TEST CU', 'cu_number': 5536, 'rssd': 617677, 'charter_label': 'Federal credit union (federally insured)',
                     'regulation_text': 'Federal charter.', 'year_opened': 1947, 'city': 'Vienna', 'state': 'VA',
                     'low_income_designation': False, 'minority_depository_institution': None, 'members': 1500,
                     'total_assets_dollars': 48378024, 'as_of': '2026-06-30'},
    'cu_financials': [{'report_date': '2025-12-31', 'total_assets_dollars': 197166186107, 'total_shares_deposits_dollars': 166562741221,
                       'total_loans_dollars': 142618432764, 'first_lien_1_4_family_dollars': 56609804153,
                       'junior_lien_1_4_family_dollars': 8607906106, 'loans_to_shares_pct': 85.62,
                       'residential_share_of_loans_pct': 39.7, 'net_worth_ratio_pct': 11.36}],
    'cu_offices': [{'cycle_date': '2025-12-31', 'year': 2025, 'offices': 358, 'offices_outside_us': 25, 'offices_no_tract': 67,
                    'lmi_known': 285, 'lmi_offices': 75, 'lmi_pct': 26.3, 'minority_known': 291, 'minority_offices': 151,
                    'minority_pct': 51.9, 'tract_data_available': True},
                   {'cycle_date': '2018-12-31', 'year': 2018, 'offices': 8, 'offices_outside_us': 0, 'offices_no_tract': 1,
                    'lmi_known': 7, 'lmi_offices': 2, 'lmi_pct': None, 'minority_known': 7, 'minority_offices': 3,
                    'minority_pct': None, 'tract_data_available': True}],
    'cu_markets': {'cycle_date': '2025-12-31', 'hmda_year': 2025, 'rows': [
        {'market': 'Jacksonville, FL', 'offices': 11, 'office_share_pct': 3.0, 'originations': 1631, 'origination_share_pct': 2.0}]},
    'not_available': [{'topic': 'CRA exam ratings', 'text': 'Credit unions are not covered.'}],
    'loan_features': {'available': True, 'has_data': False, 'year': 2025},
}


def test_credit_union_excel_sheets_carry_the_page_labels():
    out = _node(f"""
      global.window = global;
      require('{PROFILE_JS}');
      global.DELenderBackground = require('{BG_JS}');
      const E = require('{EXPORT_JS}');
      const wb = {{ sheets: [] }};
      E.backgroundSheets(wb, {json.dumps(BG_FIXTURE)});
      console.log(JSON.stringify(wb.sheets.map(s => [s.name, s.aoa])));
    """)
    names = [n for n, _ in out]
    assert names == ['BG-Profile', 'BG-CU Financials', 'BG-CU Offices', 'BG-CU Offices vs Lending', 'BG-Not Available']
    sheets = dict(out)
    # Financials follow page Table B: measures down, dates across, dollars in $M with a number format, percents as numbers.
    fin = {r[0]: r[1] for r in sheets['BG-CU Financials'] if len(r) > 1 and isinstance(r[0], str)}
    assert fin['Total assets ($M)'] == {'t': 'n', 'v': 197166.186107, 'z': '$#,##0'}
    assert 'Shares and deposits ($M)' in fin and 'Junior-lien 1-4 family real estate loans ($M)' in fin
    assert fin['Net worth ratio'] == {'t': 'n', 'v': 11.36, 'z': '0.0"%"'} and 'First-lien 1-4 family share of loans' in fin
    assert not any('($)' in k or '(%)' in k for k in fin)
    assert sheets['BG-CU Financials'][0][1] == {'t': 'n', 'v': 46022, 'z': 'mmm d, yyyy'}      # real date, Dec. 31, 2025
    # Table A in Excel is the page's Lender profile (de_lender_profile.js): same rows and wording.
    prof = dict((r[0], r[1]) for r in sheets['BG-Profile'][1:])
    assert prof['Legal name'] and prof['Main office'] and prof['Members'] == '1,500' and prof['Total assets'].endswith('million')
    assert prof['NCUA charter number'] == '5536' and prof['RSSD ID'] == '617677' and 'Primary federal regulator' not in prof
    offices = sheets['BG-CU Offices']
    assert offices[0][:3] == ['Cycle date', 'US offices', 'Offices with no tract'] and 'Share in LMI tracts' in offices[0]
    assert offices[1][5] == {'t': 'n', 'v': 26.3, 'z': '0.0"%"'} and offices[2][5] is None          # suppressed share is an empty cell
    assert sheets['BG-CU Offices vs Lending'][0] == ['Market', 'Offices', 'Share of offices', 'HMDA originations', 'Share of originations']


def test_credit_union_page_renders_credit_union_labels_and_known_tract_base():
    out = _node(f"""
      global.window = global;
      const els = {{}};
      function el(id) {{ return els[id] || (els[id] = {{ id: id, innerHTML: '', textContent: '', hidden: true, dataset: {{}},
        tHead: {{ innerHTML: '' }}, tBodies: [{{ innerHTML: '' }}] }}); }}
      global.document = {{ getElementById: el, querySelector: function (sel) {{ return el(sel.replace(/^#/, '').split(' ')[0]).tbody || (el(sel.replace(/^#/, '').split(' ')[0]).tbody = {{ innerHTML: '' }}); }} }};
      require('{PROFILE_JS}');
      const B = require('{BG_JS}');
      B.render({json.dumps(BG_FIXTURE)}, {{}});
      console.log(JSON.stringify({{
        hidden: ['bgBlockHistory', 'bgBlockCra'].map(i => els[i].hidden),
        shown: ['bgBlockProfile', 'bgBlockFinancials', 'bgBlockBranches', 'bgBlockMarkets'].map(i => els[i].hidden),
        titles: [els.bgTitleProfile.textContent, els.bgTitleFinancials.textContent, els.bgTitleBranches.textContent, els.bgTitleMarkets.textContent, els.bgFeaturesHeader.textContent],
        fin: els.bgFinancialsTable.tBodies[0].innerHTML, finHead: els.bgFinancialsTable.tHead.innerHTML,
        offices: els.bgBranchesTable.tbody.innerHTML, officeHead: els.bgBranchesHead.innerHTML,
        markets: els.bgMarketsTable.tbody.innerHTML, marketCaption: els.bgMarketsCaption.innerHTML,
        profile: els.bgProfileTable.tbody.innerHTML, unavailable: els.bgCuUnavailable.innerHTML,
        finCaption: els.bgFinancialsCaption.innerHTML, officeCaption: els.bgBranchesCaption.innerHTML
      }}));
    """)
    assert out['hidden'] == [True, True] and out['shown'] == [False] * 4
    assert out['titles'][:4] == ['Table A: Lender profile', 'Table B: Financial condition', 'Table C: Offices',
                                 'Table D: Offices and lending by market']
    assert out['titles'][4].startswith('Table E: Loan features')
    assert 'Shares and deposits ($M)' in out['fin'] and 'Net worth ratio' in out['fin'] and '$197,166' in out['fin']
    assert 'Tier 1' not in out['fin'] and 'Total deposits' not in out['fin']
    assert 'Dec. 31, 2025' in out['finHead']
    assert '75 of 285 (26.3%)' in out['offices'] and '2 of 7' in out['offices'] and '2 of 7 (' not in out['offices']
    assert 'Offices with no tract' in out['officeHead']
    assert 'Jacksonville, FL' in out['markets'] and '3.0%' in out['markets']
    assert 'offices, not deposits' in out['marketCaption'] and 'NCUA call report office data (Dec. 31, 2025)' in out['marketCaption']
    assert 'Not reported by NCUA' in out['profile'] and '$48.4 million' in out['profile'] and 'Jun. 30' not in out['profile']
    assert 'June 30, 2026' in out['profile'] and 'Not available for credit unions' in out['unavailable']
    assert 'NCUA call report data' in out['finCaption'] and 'Junior liens' in out['finCaption']
    cap = out['officeCaption']
    assert 'Offices with no tract' in cap
    assert 'LMI shares are among offices in tracts with a known income class' in cap
    assert 'majority-minority shares are among offices with a known tract' in cap
    assert 'FFIEC census tract file' in cap and 'Summary of Deposits' in cap and 'may not classify every tract identically' in cap
    assert 'same definitions as the bank table' not in cap and '12%' not in cap


def test_no_table_lenders_hide_every_bank_block_and_show_the_note():
    bg = {'lender_kind': 'mortgage_company', 'kind_note': 'This lender is a mortgage company.', 'years': [2025], 'years_label': '2025',
          'notes': [], 'loan_features': {'available': True, 'has_data': False, 'year': 2025}}
    out = _node(f"""
      global.window = global;
      const els = {{}};
      function el(id) {{ return els[id] || (els[id] = {{ innerHTML: '', textContent: '', hidden: true, dataset: {{}}, tHead: {{ innerHTML: '' }}, tBodies: [{{ innerHTML: '' }}] }}); }}
      global.document = {{ getElementById: el, querySelector: function () {{ return {{ innerHTML: '' }}; }} }};
      require('{PROFILE_JS}');
      require('{BG_JS}').render({json.dumps(bg)}, {{}});
      console.log(JSON.stringify({{ blocks: ['bgBlockProfile','bgBlockHistory','bgBlockFinancials','bgBlockBranches','bgBlockMarkets','bgBlockCra'].map(i => els[i].hidden),
        notices: els.bgNotices.innerHTML, header: els.bgFeaturesHeader.textContent }}));
    """)
    # The shared Lender profile is shown for every type; every bank block stays hidden.
    assert out['blocks'] == [False] + [True] * 5
    assert 'This lender is a mortgage company.' in out['notices']
    assert out['header'].startswith('Table B: Loan features')


# ---- 9. Review follow-ups ----------------------------------------------------------------------------------

def test_stale_fdic_sentence_is_gone_and_true_for_a_bank_without_a_record():
    bg = {'years': [2025], 'years_label': '2025', 'notes': [], 'not_fdic_insured': True, 'institution': None,
          'loan_features': {'available': True, 'has_data': False, 'year': 2025}}
    out = _node(f"""
      global.window = global;
      {_STUB}
      require('{BG_JS}').render({json.dumps(bg)}, {{ rssd: '123' }});
      console.log(JSON.stringify({{ notices: els.bgNotices.innerHTML }}));
    """)
    assert 'No FDIC institution record was found for this lender' in out['notices']
    assert 'credit unions' not in out['notices'] and 'Mortgage companies' not in out['notices']


def _two_charter_fake(**kw):
    fin = [_fin('2023-12-31', cu_number=111), _fin('2024-12-31', cu_number=111), _fin('2025-12-31', cu_number=222),
           _fin('2026-06-30', cu_number=222)]
    return FakeClient(cu_rows=[_cu_row(cu_number=222)], fin_rows=fin, **kw)


def test_charter_number_change_keeps_earlier_years_and_notes_the_change():
    client = _two_charter_fake(office_rows=[_office('2025-12-31')])
    out = lb.build_lender_background(client, CU_INFO, YEARS)
    assert [f['report_date'][:4] for f in out['cu_financials']] == ['2023', '2024', '2025', '2026']
    assert out['credit_union']['cu_number'] == 222                       # profile shows the latest charter number
    joined = ' '.join(out['notes'])
    assert 'Reported under charter number 111 through 2024 and 222 after.' in joined
    assert 'no year-end record' not in joined
    # every NCUA series query is keyed on the RSSD, so the earlier charter number is found
    for sql, cfg in [c for c in client.calls[1:] if 'shared.census_legacy' not in c[0] or 'WITH census' in c[0]]:
        assert 'rssd = @rssd' in sql or 'o.rssd = @rssd' in sql
        assert not any(p.name == 'cu_number' for p in cfg.query_parameters)


def test_charter_change_note_needs_a_real_change():
    assert ncua.charter_change_note([{'cu_number': 5, 'report_date': '2024-12-31'}, {'cu_number': 5, 'report_date': '2025-12-31'}]) is None
    assert ncua.charter_change_note([]) is None


def test_office_counts_survive_a_census_lookup_failure():
    client = FakeClient(fin_rows=[_fin('2025-12-31')], office_rows=[_office('2025-12-31')], fail={'census'})
    out = lb.build_lender_background(client, CU_INFO, YEARS)
    row = out['cu_offices'][0]
    assert row['offices'] == 100 and row['offices_no_tract'] == 10          # counts still there
    assert row['tract_data_available'] is False and row['lmi_pct'] is None and row['minority_pct'] is None
    assert any('Census tract income data could not be retrieved' in n and 'without LMI' in n for n in out['notes'])
    assert not any('not available in NCRC' in n for n in out['notes'])       # no second, misleading note
    sql = next(c[0] for c in client.calls if 'WITH census AS' in c[0])
    assert 'shared.census' not in sql                                         # the office query does not touch census


def test_markets_table_does_not_depend_on_the_office_trend():
    market = {'market': 'Jacksonville, FL', 'offices': 11, 'office_share_pct': 3.0, 'originations': 1631,
              'origination_share_pct': 2.0, 'total_originations': 80547, 'total_offices': 362}
    out = lb.build_lender_background(FakeClient(fin_rows=[_fin('2025-12-31')], market_rows=[market], fail={'offices'}), CU_INFO, YEARS)
    assert out['cu_offices'] == []
    assert out['cu_markets']['rows'] == [market]
    assert out['cu_markets']['cycle_date'] == '2026-06-30' and out['cu_markets']['hmda_year'] == 2025
    # and the other way round: a markets failure leaves the office counts alone
    out = lb.build_lender_background(FakeClient(office_rows=[_office('2025-12-31')], fail={'markets'}), CU_INFO, YEARS)
    assert out['cu_offices'] and out['cu_markets']['rows'] == []
    assert any('Offices and lending by market could not be retrieved' in n for n in out['notes'])


_STUB = """
      const els = {};
      function el(id) { return els[id] || (els[id] = { innerHTML: '', textContent: '', hidden: true, dataset: {},
        tHead: { innerHTML: '' }, tBodies: [{ innerHTML: '' }], addEventListener: function () {} }); }
      global.document = { getElementById: el, querySelector: function (sel) { var e = el(sel.replace(/^#/, '').split(' ')[0]); return e.tbody || (e.tbody = { innerHTML: '' }); } };
"""

BANK_FIXTURE = {
    'years': [2025], 'years_label': '2025', 'notes': [], 'acquisitions_in_window': [],
    'institution': {'name': 'Test Bank', 'city': 'Austin', 'state': 'TX', 'established': '1900-01-01', 'cert': 1, 'rssd': '2',
                    'active': True, 'bank_class_label': 'National bank (OCC charter)', 'regulator_label': 'OCC', 'total_assets_000s': 5000},
    'history': [{'date': '2020-01-01', 'event': 'Became a member', 'code': 310}],
    'financials': [{'report_date': '2025-12-31', 'total_assets_000s': 5000}],
    'branches': [{'year': 2025, 'branches': 12, 'deposits_000s': 100, 'lmi_tract_branches': 3, 'minority_tract_branches': 4,
                  'lmi_tract_pct': 25.0, 'minority_tract_pct': 33.3}],
    'markets': {'sod_year': 2025, 'hmda_year': 2025, 'rows': [{'market': 'Austin, TX', 'branches': 5, 'deposit_share_pct': 40.0,
                                                               'originations': 50, 'origination_share_pct': 60.0}]},
    'cra_ratings': [{'exam_date': '2022-01-01', 'agency_name': 'OCC', 'rating_name': 'Outstanding', 'exam_method_name': 'Large Bank'}],
    'loan_features': {'available': True, 'has_data': True, 'year': 2025, 'features': [{'group': 'Loan type', 'label': 'FHA', 'count': 5}], 'outcomes': [], 'originations': 100,
                      'applications': 120, 'peer_count': 3, 'peer_min_originations': 100, 'min_base_for_share': 30,
                      'min_count_for_percentile': 10, 'lender_type': 'Bank or Affiliate'},
}


def test_bank_page_keeps_dom_ids_table_order_titles_and_sheet_names():
    import re
    html = (DE / 'templates' / 'partials' / '_de_lender_background.html').read_text(encoding='utf-8')
    ids = ['bgSection', 'bgNotices', 'bgProfileTable', 'bgProfileAsOf', 'bgHistoryTable', 'bgFinancialsTable', 'bgBranchesTable',
           'bgMarketsTable', 'bgMarketsCaption', 'bgCraTable', 'bgFeaturesHeader', 'bgFeaturesBody', 'bgFeaturesCaption']
    positions = [html.index(f'id="{i}"') for i in ids]
    assert positions == sorted(positions)                                    # same ids, same order
    titles = re.findall(r'<h4 class="app-table-title"[^>]*>([^<]*)</h4>', html)
    assert titles == ['Table A: Lender profile', 'Table B: Corporate history', 'Table C: Financial condition',
                      'Table D: Branch network', 'Table E: Deposits and lending by market', 'Table F: CRA exam ratings',
                      'Table G: Loan features and application outcomes']
    assert 'style=' not in html.replace('<col style="width:16%"><col style="width:34%"><col style="width:50%">', '')
    out = _node(f"""
      global.window = global;
      {_STUB}
      require('{PROFILE_JS}');
      global.DELenderBackground = require('{BG_JS}');
      const E = require('{EXPORT_JS}');
      DELenderBackground.render({json.dumps(BANK_FIXTURE)}, {{}});
      const wb = {{ sheets: [] }};
      E.backgroundSheets(wb, {json.dumps(BANK_FIXTURE)});
      console.log(JSON.stringify({{
        hidden: ['bgBlockProfile','bgBlockHistory','bgBlockFinancials','bgBlockBranches','bgBlockMarkets','bgBlockCra'].map(i => els[i].hidden),
        header: els.bgFeaturesHeader.textContent, intro: els.bgIntro.innerHTML === els.bgIntro.dataset.bank || els.bgIntro.dataset.bank === undefined,
        profile: els.bgProfileTable.tbody.innerHTML, branches: els.bgBranchesTable.tbody.innerHTML, cu: els.bgCuUnavailable.innerHTML,
        sheets: wb.sheets.map(s => s.name) }}));
    """)
    assert out['hidden'] == [False] * 6 and out['header'].startswith('Table G: Loan features')
    assert 'Legal name' in out['profile'] and 'Primary federal regulator' in out['profile'] and '3 (25.0%)' in out['branches'] and out['cu'] == ''
    assert out['sheets'] == ['BG-Profile', 'BG-History', 'BG-Financials', 'BG-Branches', 'BG-Markets', 'BG-CRA Ratings',
                             'BG-Loan Features 2025']
