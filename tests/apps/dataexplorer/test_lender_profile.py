"""Table A, the shared Lender profile (2026-12-09): same layout for every lender type, only real data."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from justdata.apps.dataexplorer.lender_background import profile as P

JS = (Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer' / 'static' / 'js' / 'de_lender_profile.js').as_posix()


def test_same_lender_accepts_renames_and_run_together_names():
    assert P.same_lender('Regions Bank', 'Regions Bank')
    assert P.same_lender('Commerceonebank', 'Commerceone Bank')
    assert P.same_lender('Movement Mortgage', 'Movement Mortgage, LLC')


def test_same_lender_rejects_an_lei_registered_to_another_entity():
    # Allentown FCU reported Goldtech Fortune Consultancy's LEI to HMDA in 2024 and 2025.
    assert not P.same_lender('Allentown Federal Credit Union', 'Goldtech Fortune Consultancy Limited')


def test_mismatched_gleif_record_is_not_used():
    info = {'name': 'Allentown Federal Credit Union', 'lei': '254900FMHABGSWFKHL19', 'type_name': 'Credit Union',
            'city': 'Allentown', 'state': 'PA', 'rssd': '-1',
            'gleif_data': {'gleif_legal_name': 'Goldtech Fortune Consultancy Limited',
                           'headquarters_address': {'city': 'Road Town', 'state': ''},
                           'direct_parent': {'name': 'Someone Else'}, 'ultimate_parent': {}}}
    p = P.shared_profile(info, None)
    assert p['legal_name'] is None and p['hq_city'] is None and p['parent_name'] is None
    assert p['gleif_mismatch'] and p['gleif_other_name'] == 'Goldtech Fortune Consultancy Limited'
    assert p['hmda_city'] == 'Allentown' and p['rssd'] is None       # -1 is "none on file"


def test_matched_gleif_record_supplies_name_headquarters_and_parents():
    info = {'name': 'Regions Bank', 'lei': 'X', 'type_name': 'Bank or Affiliate', 'rssd': '0000233031',
            'gleif_data': {'gleif_legal_name': 'REGIONS BANK', 'headquarters_address': {'city': 'BIRMINGHAM', 'state': 'US-AL'},
                           'direct_parent': {'name': 'Regions Financial Corporation'},
                           'ultimate_parent': {'name': 'Regions Financial Corporation'}}}
    p = P.shared_profile(info, {'year': 2025, 'originations': 30269, 'applications': 68710, 'national_rank': 32, 'lenders_ranked': 4762})
    assert p['legal_name'] == 'Regions Bank' and p['hq_city'] == 'Birmingham' and p['hq_state'] == 'AL'
    assert p['parent_name'] == 'Regions Financial Corporation' and p['ultimate_parent_name'] is None   # same as direct
    assert p['rssd'] == '233031' and p['hmda']['national_rank'] == 32


def test_volume_query_is_parameterized_and_never_counts_loan_purpose_5():
    assert '@lei' in P.ACTIVITY_SQL and '@year' in P.ACTIVITY_SQL
    assert "loan_purpose IN ('1', '31', '32', '2', '4')" in P.ACTIVITY_SQL


def _rows(bg, lender=None):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    script = f"""
      global.window = global;
      const P = require('{JS}');
      const h = {{ esc: s => String(s), DASH: '—',
        fmt: {{ num: v => v == null ? '—' : Number(v).toLocaleString('en-US'), date: v => v ? String(v) : '—',
               millions: k => '$' + Math.round(k / 1000).toLocaleString('en-US'), dollarsM: d => '$' + (d / 1e6).toFixed(1),
               yesNo: v => v === true ? 'Yes' : v === false ? 'No' : null }} }};
      console.log(JSON.stringify(P.rows({json.dumps(bg)}, {json.dumps(lender or {})}, h).map(r => [r[0], r[1]])));
    """
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


SHARED = ['Legal name', 'Lender type', 'Parent company', 'HMDA originations, 2025', 'HMDA applications, 2025', 'LEI']
ACT = {'year': 2025, 'originations': 57781, 'applications': 81084, 'national_rank': 20, 'lenders_ranked': 4762}


def test_mortgage_company_gets_the_shared_rows_and_nothing_invented():
    bg = {'lender_kind': 'mortgage_company', 'profile': {'legal_name': 'Movement Mortgage, LLC', 'type_name': 'Mortgage Company',
          'hq_city': 'Lancaster', 'hq_state': 'SC', 'lei': 'L', 'hmda': ACT, 'gleif_matched': True}}
    rows = dict(_rows(bg))
    for label in SHARED + ['Headquarters']:
        assert label in rows
    assert rows['Headquarters'] == 'Lancaster, SC' and rows['Lender type'] == 'Mortgage company'
    assert '20th of 4,762 lenders nationally' in rows['HMDA originations, 2025']
    for bank_or_cu in ('Total assets', 'Primary federal regulator', 'Charter', 'Charter type', 'Members', 'RSSD ID'):
        assert bank_or_cu not in rows


def test_bank_and_credit_union_share_the_top_rows_then_add_their_own():
    bank = {'lender_kind': 'bank', 'profile': {'lei': 'L', 'hmda': ACT, 'type_name': 'Bank or Affiliate'},
            'institution': {'name': 'Regions Bank', 'city': 'Birmingham', 'state': 'AL', 'holding_company': 'Regions Financial Corp',
                            'regulator_label': 'Federal Reserve', 'total_assets_000s': 161166000, 'cert': 12368, 'rssd': '233031', 'active': True}}
    cu = {'lender_kind': 'credit_union', 'profile': {'lei': 'L', 'hmda': ACT, 'type_name': 'Credit Union'},
          'credit_union': {'name': 'Navy Federal Credit Union', 'city': 'Vienna', 'state': 'VA', 'charter_label': 'Federal credit union',
                           'members': 15517448, 'total_assets_dollars': 204364276193, 'cu_number': 5536, 'rssd': 617677}}
    b, c = _rows(bank), _rows(cu)
    assert [r[0] for r in b][:3] == ['Legal name', 'Lender type', 'Headquarters']
    assert [r[0] for r in c][:3] == ['Legal name', 'Lender type', 'Main office']
    bd, cd = dict(b), dict(c)
    assert bd['Legal name'] == 'Regions Bank' and bd['Parent company'] == 'Regions Financial Corp'   # FDIC holding company
    assert 'Primary federal regulator' in bd and 'Members' not in bd
    assert cd['Legal name'] == 'Navy Federal Credit Union' and cd['Parent company'] == 'None reported'
    assert 'Members' in cd and 'Primary federal regulator' not in cd and 'Total deposits' not in cd


def test_mismatch_is_stated_and_the_hmda_name_is_used():
    bg = {'lender_kind': 'credit_union_no_match', 'profile': {'hmda_name': 'Allentown Federal Credit Union', 'gleif_mismatch': True,
          'gleif_other_name': 'Goldtech Fortune Consultancy Limited', 'hmda_city': 'Allentown', 'hmda_state': 'PA', 'lei': 'L'}}
    rows = dict(_rows(bg))
    assert rows['Legal name'].startswith('Allentown Federal Credit Union')
    assert 'registered in GLEIF to a different entity (Goldtech Fortune Consultancy Limited)' in rows['Legal name']
    assert rows['Headquarters'] == 'Allentown, PA'
