"""Lender Report: peer list shown, and peers chosen by the user (1 to 50).

Covers the server checks (1 to 50, repeats, the subject, unknown LEIs), the run using exactly
the chosen peers with the database layer replaced, the stored report's identity, the Excel
Peers sheet and notes, the chip control (node) and the page's expandable peer list.
"""
import copy
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest
from flask import Flask

from justdata.apps.dataexplorer import blueprint as bp
from justdata.apps.dataexplorer import job_service as svc_mod
from justdata.apps.dataexplorer import job_store as js
from justdata.apps.dataexplorer.job_service import JobService, request_hash
from justdata.apps.dataexplorer.lender_analysis import core, custom_peers as cp, pushdown
from justdata.apps.dataexplorer.lender_analysis.peer_list import build_peer_list

HELPER = Path(__file__).with_name('peers_node_helper.js').as_posix()
SUBJECT = 'SUBJECT00000000000001'


def lei(i):
    return f'PEER{i:016d}'[:20]


KNOWN = {SUBJECT} | {lei(i) for i in range(1, 80)}


def _node(case):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, HELPER, case], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


# ---- 1. Server checks ---------------------------------------------------------------------

def test_one_to_fifty_distinct_peers_pass_and_are_sorted_upper_case():
    assert cp.normalize_custom_peers([lei(2).lower(), lei(1)], SUBJECT, KNOWN) == [lei(1), lei(2)]
    fifty = [lei(i) for i in range(1, 51)]
    assert len(cp.normalize_custom_peers(fifty, SUBJECT, KNOWN)) == 50
    assert cp.normalize_custom_peers([lei(1)], SUBJECT, KNOWN) == [lei(1)]


@pytest.mark.parametrize('raw, text', [
    ([], 'at least 1'),
    ([lei(i) for i in range(1, 52)], 'at most 50'),
    ('not a list', 'not understood'),
    ([lei(1), 5], 'not understood'),
    ([lei(1), '  '], 'not understood'),
])
def test_bad_lists_are_rejected_with_a_plain_400(raw, text):
    with pytest.raises(cp.CustomPeerError) as e:
        cp.normalize_custom_peers(raw, SUBJECT, KNOWN)
    assert e.value.status == 400 and text in str(e.value)


def test_repeats_are_ignored_not_counted():
    raw = [lei(i) for i in range(1, 51)] + [lei(1), lei(2).lower()]      # 52 entries, 50 distinct
    assert len(cp.normalize_custom_peers(raw, SUBJECT, KNOWN)) == 50
    assert cp.normalize_custom_peers([lei(1), lei(1), lei(1)], SUBJECT, KNOWN) == [lei(1)]


def test_the_subject_cannot_be_its_own_peer():
    with pytest.raises(cp.CustomPeerError) as e:
        cp.normalize_custom_peers([lei(1), SUBJECT.lower()], SUBJECT, KNOWN)
    assert 'own peer' in str(e.value) and e.value.status == 400


def test_unknown_leis_are_rejected_and_named():
    with pytest.raises(cp.CustomPeerError) as e:
        cp.normalize_custom_peers([lei(1), 'ZZZZ0000000000000000', 'bad'], SUBJECT, KNOWN)
    msg = str(e.value)
    assert e.value.status == 400 and 'not in the HMDA lender list' in msg and 'ZZZZ0000000000000000' in msg and 'BAD' in msg and lei(1) not in msg


def test_a_lender_list_that_cannot_be_read_is_a_503_never_a_pass(monkeypatch):
    def boom():
        raise RuntimeError('database down')
    monkeypatch.setattr(cp, 'known_lender_leis', boom)
    with pytest.raises(cp.CustomPeerError) as e:
        cp.normalize_custom_peers([lei(1)], SUBJECT)
    assert e.value.status == 503 and 'database' not in str(e.value)


def test_no_custom_peers_leaves_the_request_exactly_as_it_was():
    data = {'lender': {'lei': SUBJECT}, 'comparison_group': 'peers', 'years': [2025]}
    before = copy.deepcopy(data)
    assert cp.apply_custom_peers(data, KNOWN) is None and data == before
    data['custom_peers'] = None
    cp.apply_custom_peers(data, KNOWN)
    assert data == before                       # the empty key is dropped: same hash as before this feature


def test_custom_peers_set_the_group_and_clean_the_list():
    data = {'lender': {'lei': SUBJECT}, 'comparison_group': 'banks', 'custom_peers': [lei(3).lower(), lei(1)]}
    assert cp.apply_custom_peers(data, KNOWN) == [lei(1), lei(3)]
    assert data['comparison_group'] == 'custom' and data['custom_peers'] == [lei(1), lei(3)]


def test_the_custom_group_without_peers_is_rejected():
    with pytest.raises(cp.CustomPeerError):
        cp.apply_custom_peers({'lender': {'lei': SUBJECT}, 'comparison_group': 'custom'}, KNOWN)
    with pytest.raises(cp.CustomPeerError):
        cp.apply_custom_peers({'lender': {'lei': SUBJECT}, 'custom_peers': []}, KNOWN)


def _post(monkeypatch, body):
    """Call the generate-lender-report view with the lender list, data check and submit replaced."""
    from justdata.apps.dataexplorer import lender_analysis
    seen = []
    monkeypatch.setattr(cp, 'known_lender_leis', lambda: set(KNOWN))
    monkeypatch.setattr(lender_analysis, 'check_lender_has_data', lambda d: {'has_data': True})
    monkeypatch.setattr('justdata.backend.reports.identify_caller', lambda: object())
    monkeypatch.setattr(bp, '_submit_report', lambda t, data, caller: seen.append((t, data)) or ({'success': True}, 200))
    app = Flask(__name__)
    with app.test_request_context('/', method='POST', json=body):
        out = bp.api_generate_lender_report.__wrapped__()
    return out, seen


@pytest.mark.parametrize('peers, text', [
    ([], 'at least 1'),
    ([lei(i) for i in range(1, 52)], 'at most 50'),
    ([SUBJECT], 'own peer'),
    (['NOTALENDER0000000000'], 'not in the HMDA lender list'),
])
def test_the_route_answers_400_with_a_plain_message_and_starts_nothing(monkeypatch, peers, text):
    out, seen = _post(monkeypatch, {'lender': {'lei': SUBJECT}, 'comparison_group': 'peers', 'custom_peers': peers})
    resp, status = out
    assert status == 400 and not seen
    body = resp.get_json()
    assert body['success'] is False and text in body['error']


def test_the_route_passes_the_cleaned_list_on(monkeypatch):
    out, seen = _post(monkeypatch, {'lender': {'lei': SUBJECT}, 'comparison_group': 'peers', 'custom_peers': [lei(2).lower(), lei(1), lei(1)]})
    assert seen and seen[0][1]['custom_peers'] == [lei(1), lei(2)] and seen[0][1]['comparison_group'] == 'custom'


def test_the_route_leaves_a_default_request_alone(monkeypatch):
    body = {'lender': {'lei': SUBJECT}, 'comparison_group': 'peers', 'years': [2025]}
    _, seen = _post(monkeypatch, copy.deepcopy(body))
    assert seen[0][1] == body


# ---- 2. The run uses exactly the chosen peers ----------------------------------------------

GEOIDS = ['01001', '01003']
WIZARD = {'lender': {'name': 'Subject Bank', 'lei': SUBJECT}, 'geography_scope': 'custom',
          'lenderAnalysis': {'customCounties': GEOIDS}, 'comparison_group': 'peers', 'years': [2023, 2024, 2025], 'filters': {}}
# 100: in the default 50% to 200% band. 10 and 10000: far outside it. 'PEERNONE' has no loans in scope.
VOLUMES = [{'lei': SUBJECT, 'purpose_name': 'purchase', 'total_volume': 1000.0, 'loans': 10, 'type_name': 'Bank'},
           {'lei': lei(1), 'purpose_name': 'purchase', 'total_volume': 1100.0, 'loans': 12, 'type_name': 'Bank'},
           {'lei': lei(2), 'purpose_name': 'purchase', 'total_volume': 900.0, 'loans': 8, 'type_name': 'Credit Union'},
           {'lei': lei(3), 'purpose_name': 'purchase', 'total_volume': 10.0, 'loans': 1, 'type_name': 'Mortgage Company'},
           {'lei': lei(4), 'purpose_name': 'purchase', 'total_volume': 10000.0, 'loans': 90, 'type_name': 'Bank'}]
NAMES = [{'name': f'LENDER {i}', 'lei': lei(i), 'type_name': 'Bank'} for i in range(1, 6)]


class Tracker:
    def __init__(self):
        self.done = None

    def update_progress(self, *a, **k):
        pass

    def complete(self, success=True, error=None):
        self.done = (success, error)


def _rows(with_geo):
    rng = random.Random(1)
    out = []
    for year in (2023, 2024, 2025):
        for geo in GEOIDS if with_geo else [None]:
            n = rng.randint(5, 30)
            row = {'year': year, 'loan_purpose': '1', 'tract_minority_population_percent': 35.0, 'total_originations': n,
                   'total_loan_amount': n * 200000, 'mmct_originations': 1, 'hispanic_originations': 1, 'loans_with_demographic_data': n,
                   'avg_loan_amount': 200000.0, 'avg_property_value': 300000.0, 'avg_interest_rate': 6.5,
                   'avg_total_loan_costs': 5000.0, 'avg_origination_charges': 1000.0}
            if with_geo:
                row['geoid5'] = geo
            out.append(row)
    return out


@pytest.fixture
def run(monkeypatch):
    import justdata.apps.dataexplorer.data_utils as du
    import justdata.apps.dataexplorer.lender_background as lb
    calls = {}

    def go(wizard=None, known=None):
        class Client:
            def query(self, *a, **k):
                raise RuntimeError('not available in this test')
        monkeypatch.setattr(core, 'get_bigquery_client', lambda *a, **k: Client())
        monkeypatch.setattr(core, 'execute_query', lambda client, sql, *a, **k: [{'geoid5': g, 'county_state': f'County {g}'} for g in GEOIDS])
        monkeypatch.setattr(du, 'get_lender_details_by_lei', lambda *a, **k: None)
        monkeypatch.setattr(du, 'get_gleif_data_by_lei', lambda *a, **k: None)
        monkeypatch.setattr(lb, 'build_lender_background', lambda *a, **k: {})
        monkeypatch.setattr(core, '_generate_peer_data_sheet_for_excel', lambda *a, **k: [])
        monkeypatch.setattr(core, '_format_all_metros_for_excel', lambda *a, **k: [])
        monkeypatch.setattr(core, 'lenders_for_names', lambda: NAMES)
        monkeypatch.setattr(cp, 'known_lender_leis', lambda: set(known if known is not None else KNOWN))

        def fake_run_query(client, sql, params, label='query', timeout=0):
            calls[label] = {p.name: getattr(p, 'values', getattr(p, 'value', None)) for p in params}
            rows = {'peer selection volumes': [dict(r, year=y) for r in VOLUMES for y in (2021, 2022, 2023, 2024, 2025)], 'all metros': [{'geoid5': g, 'year': y, 'loan_purpose': '1', 'total_originations': 10}
                                                                       for g in GEOIDS for y in (2023, 2024, 2025)],
                    'subject lender': _rows(True), 'peers': _rows(False)}[label]
            return rows, {'label': label}
        monkeypatch.setattr(core.pushdown, 'run_query', fake_run_query)
        tracker = Tracker()
        return core.run_lender_analysis(copy.deepcopy(wizard or WIZARD), None, tracker), tracker, calls
    return go


def test_default_run_is_unchanged_and_lists_its_peers_as_rule_chosen(run):
    result, _, calls = run()
    md = result['metadata']
    assert sorted(calls['peers']['leis']) == sorted([lei(1), lei(2)])           # the 50% to 200% band
    assert md['peer_selection_method'] == '50% to 200% of subject lender volume' and md['peers_chosen_by_user'] is False
    assert 'custom_peers' not in md and md['comparison_group'] == 'peers'
    peers = result['peer_list']
    # One row per peer, purpose and year: peers are chosen for each year on its own.
    assert {(p['lei'], p['loans'], p['chosen_by']) for p in peers} == {(lei(1), 12, 'rule'), (lei(2), 8, 'rule')}
    assert {p['year'] for p in peers} == {2021, 2022, 2023, 2024, 2025}
    assert peers[0]['name'] == 'LENDER 1' and peers[1]['type'] == 'Bank'


def test_custom_run_queries_exactly_the_chosen_peers_whatever_their_volume_or_type(run):
    chosen = [lei(4), lei(3), lei(9)]                    # far outside the volume band; lei(9) has no loans in scope
    wizard = dict(WIZARD, comparison_group='custom', custom_peers=chosen)
    result, tracker, calls = run(wizard)
    assert result['success'] is True and tracker.done == (True, None)
    assert sorted(calls['peers']['leis']) == sorted(chosen)
    assert set(calls['peers']['geoids']) == set(GEOIDS) and {2023, 2024, 2025} <= set(calls['peers']['years'])   # the page years, plus the Excel years
    md = result['metadata']
    assert md['comparison_group'] == 'custom' and md['peers_chosen_by_user'] is True
    assert md['peer_selection_method'] == 'Peers chosen by the user (3 lenders)' and md['peer_selection_strategy'] == 'custom'
    assert md['peer_count'] == 3 and sorted(md['custom_peers']) == sorted(chosen)
    peers = {p['lei']: p for p in result['peer_list']}
    assert set(peers) == set(chosen) and all(p['chosen_by'] == 'user' for p in peers.values())
    assert peers[lei(4)]['loans'] == 450 and peers[lei(3)]['loans'] == 5 and peers[lei(9)]['loans'] == 0   # the fake volumes repeat in each of the five years
    assert peers[lei(9)]['name'] == lei(9)               # not in the name list: the LEI stands in
    assert result['report_data']['section2']['by_purpose']['purchase']['loans_by_race_ethnicity']


def test_a_custom_run_rechecks_the_list_and_refuses_bad_peers(run):
    result, tracker, calls = run(dict(WIZARD, comparison_group='custom', custom_peers=[SUBJECT]))
    assert result['success'] is False and result['status'] == 400 and 'own peer' in result['error']
    assert tracker.done == (False, result['error']) and 'peers' not in calls
    result, _, calls = run(dict(WIZARD, comparison_group='custom', custom_peers=[lei(1)]), known={SUBJECT})
    assert result['success'] is False and 'not in the HMDA lender list' in result['error'] and not calls


def test_the_peer_list_builder_sorts_largest_first_and_ignores_repeats():
    rows = build_peer_list(['A', 'B', 'a', 'C'], {'A': {'loans': 5}, 'B': {'loans': 50, 'type_name': 'Bank'}}, [{'lei': 'C', 'name': 'CEE'}], 'user')
    assert [(r['lei'], r['loans'], r['name'], r['type']) for r in rows] == [('B', 50, 'B', 'Bank'), ('A', 5, 'A', ''), ('C', 0, 'CEE', '')]


# ---- 3. The stored report's identity ---------------------------------------------------------

def _request(peers=None, group='peers'):
    data = {'lender': {'lei': SUBJECT, 'name': 'X'}, 'comparison_group': group, 'years': [2023, 2024, 2025], 'filters': {}}
    if peers is not None:
        data['custom_peers'] = peers
    cp.apply_custom_peers(data, KNOWN)
    return data


def test_different_peer_lists_never_share_a_request_hash():
    a, b = _request([lei(1), lei(2)]), _request([lei(1), lei(3)])
    default = _request()
    assert len({request_hash('lender', x) for x in (a, b, default)}) == 3
    # Order and case do not matter: the same peers are the same report.
    assert request_hash('lender', _request([lei(2).lower(), lei(1)])) == request_hash('lender', a)
    # The default request hashes as it did before this feature (no custom key, group unchanged).
    assert default == {'lender': {'lei': SUBJECT, 'name': 'X'}, 'comparison_group': 'peers', 'years': [2023, 2024, 2025], 'filters': {}}


def test_a_stored_report_is_found_only_for_the_same_peers():
    from datetime import datetime, timezone
    clock = lambda: datetime(2026, 12, 12, tzinfo=timezone.utc)  # noqa: E731
    service = JobService(js.InMemoryJobStore(), clock)
    rec = service.new_record('u1', 'staff', 'lender', _request([lei(1), lei(2)]), owner_email='u1@example.org')
    service.store.create(rec)
    found = lambda req: service.store.find_by_request('u1', request_hash('lender', req))  # noqa: E731
    assert [r['job_id'] for r in found(_request([lei(2), lei(1)]))] == [rec['job_id']]
    assert found(_request([lei(1), lei(3)])) == [] and found(_request()) == []


# ---- 4. Excel: Peers sheet and notes ----------------------------------------------------------

def test_the_peers_sheet_lists_name_lei_type_loans_and_who_chose():
    out = _node('sheet')
    assert out['header'] == ['Lender', 'LEI', 'Type', 'Loans in scope', 'Chosen by']
    assert out['first'] == ['A BANK', 'LEIA', 'Bank', 12, 'User'] and out['second'] == ['B CU', 'LEIB', 'Credit Union', 0, 'User']
    assert out['note'][0] == ['Peer selection: Peers chosen by the user (2 lenders)']
    assert 'A peer with 0 loans' in out['note'][1][0]
    assert out['ruleChosen'] == 'Default rule' and out['dataLen'] == 2 and out['emptyLen'] == 0   # older reports: no sheet


def test_the_notes_state_the_default_rule_and_the_custom_option():
    out = _node('sheet')
    assert out['customMethod'] == 'Peers chosen by the user (2 lenders)'
    assert 'Peers Chosen by the User:' in out['customLabels'] and 'Default Rule:' in out['customLabels']
    assert 'Volume-Based Peer Selection:' not in out['customLabels'] and 'exactly those lenders' in out['customRule']
    assert 'Volume-Based Peer Selection:' in out['defaultLabels'] and 'Custom Peers Option:' in out['defaultLabels']


def test_the_export_asks_for_the_peers_and_adds_the_sheet():
    src = (Path(bp.__file__).parent / 'static' / 'js' / 'de_lender_export.js').read_text(encoding='utf-8')
    assert "PE.peersSheet(d.peer_list, metadata)" in src and "'Peers'" in src and 'custom_peers: metadata.custom_peers' in src
    assert len(src.splitlines()) <= 500


# ---- 5. The chip control and the panel's payload (node) ---------------------------------------------

def test_chips_stop_at_50_and_add_works_again_after_a_remove():
    out = _node('limit')
    assert out['okCount'] == 50 and out['count'] == 50 and out['full'] is True and out['last'] == {'ok': False, 'reason': 'full'}
    assert out['text50'].startswith('50 of 50 peers chosen') and out['text0'] == '0 of 50 peers chosen. Choose at least 1.' and out['text3'] == '3 of 50 peers chosen.'
    again = _node('add_after_remove_at_50')
    assert again['blocked'] == {'ok': False, 'reason': 'full'} and again['allowed'] == {'ok': True} and again['count'] == 50


def test_chips_ignore_duplicates_refuse_the_subject_and_remove():
    out = _node('duplicates_subject_remove')
    assert out['a'] == {'ok': True} and out['dup'] == {'ok': False, 'reason': 'duplicate'}
    assert out['subj'] == {'ok': False, 'reason': 'subject'} and out['bad'] == {'ok': False, 'reason': 'invalid'}
    assert out['removed'] is True and out['removedAgain'] is False
    assert out['dropped'] is True and out['left'] == 0 and 'at least 1' in out['problem']     # naming the subject later drops it as a peer


def test_the_payload_carries_custom_peers_only_when_chosen():
    out = _node('payload')
    assert out['none'] == {'has': False, 'group': 'peers'}
    assert out['some'] == {'peers': ['B', 'A'], 'group': 'custom'}


# ---- 6. The page ----------------------------------------------------------------------------------

@pytest.fixture
def app():
    from justdata.main.app import create_app
    a = create_app()
    a.config['TESTING'] = True
    return a


def _render(app, peer_list, **meta):
    from flask import render_template
    from justdata.shared.web.app_page import find_app
    group_label, entry = find_app('dataexplorer')
    md = {'lender': {'name': 'TEST BANK', 'lei': 'X', 'rssd': '1'}, 'years': [2025], 'peer_count': 2, 'markets_analyzed': []}
    md.update(meta)
    with app.test_request_context('/dataexplorer/report/abc'):
        return render_template('lender_report.html', report_data={'years': [2025], 'section2': {'years': [2025], 'by_purpose': {}}},
                               metadata=md, job_id='abc', peer_list=peer_list, app=entry, group_label=group_label,
                               data_vintage='HMDA 2025', help_url=None)


def test_the_page_has_a_collapsed_peer_list_with_name_lei_and_loans(app):
    peers = {'rows': [{'name': 'ALPHA <b>', 'lei': 'LEIALPHA', 'loans': 1234, 'chosen_by': 'user'}], 'total': 1}
    html = _render(app, peers, peers_chosen_by_user=True, custom_peers=['LEIALPHA'], peer_selection_method='Peers chosen by the user (1 lender)')
    assert '<details class="app-details de-peers" id="dePeerList">' in html and 'id="dePeerList" open' not in html
    assert 'Who the peers are (1 lender, chosen by the user)' in html
    assert 'ALPHA &lt;b&gt;' in html and 'LEIALPHA' in html and '1,234' in html and 'You chose these peers.' in html
    assert 'de_lender_peers.js' in html
    # The methods state the user's choice and the default rule.
    assert 'Peers chosen by the user (1 lender):' in html and 'Default rule:' in html and 'Volume-Based Peer Selection' not in html


def test_the_page_without_chosen_peers_states_the_default_rule_and_the_option(app):
    peers = {'rows': [{'name': 'ALPHA', 'lei': 'LEIALPHA', 'loans': 5, 'chosen_by': 'rule'}], 'total': 600}
    html = _render(app, peers)
    assert 'Who the peers are (600 lenders)' in html and 'The 1 largest are shown. The Excel download lists all 600.' in html
    assert 'Volume-Based Peer Selection' in html and 'Choose your own peers' in html and 'You chose these peers.' not in html


def test_an_older_report_without_a_list_shows_no_peer_list(app):
    assert 'id="dePeerList"' not in _render(app, None)


def test_the_page_limit_and_export_list():
    big = [{'name': f'L{i}', 'lei': f'X{i}', 'loans': 1, 'chosen_by': 'rule'} for i in range(bp.PEER_LIST_PAGE_LIMIT + 5)]
    page = bp.peer_list_for_page({'peer_list': big})
    assert len(page['rows']) == bp.PEER_LIST_PAGE_LIMIT and page['total'] == len(big)
    assert bp.peer_list_for_page({}) is None


def test_the_setup_form_has_the_peer_control_and_loads_its_script(app):
    client = app.test_client()
    with client.session_transaction() as s:
        s['firebase_user'] = {'uid': 'test', 'email': 'test@example.org', 'email_verified': True}
        s['user_type'] = 'admin'
    html = client.get('/dataexplorer/').get_data(as_text=True)
    for marker in ('Choose your own peers', 'id="dePPeersSearch"', 'id="dePPeersChips"', 'js/de_peers.js', 'Pick 1 to 50 lenders'):
        assert marker in html


def test_page_peer_list_shows_the_page_years_and_counts_lenders_once():
    from justdata.apps.dataexplorer.blueprint import peer_list_for_page
    rows = [{'lei': 'L1', 'name': 'A', 'loans': 1, 'purpose': 'purchase', 'year': y} for y in (2021, 2022, 2023, 2024)]
    rows += [{'lei': 'L2', 'name': 'B', 'loans': 1, 'purpose': 'purchase', 'year': 2021}]
    page = peer_list_for_page({'peer_list': rows, 'metadata': {'years': [2023, 2024]}})
    assert page['by_year'] and [r['year'] for r in page['rows']] == [2023, 2024] and page['total'] == 1
    old = peer_list_for_page({'peer_list': [{'lei': 'L1', 'name': 'A', 'loans': 1}], 'metadata': {'years': [2023]}})
    assert old['by_year'] is False and old['total'] == 1 and len(old['rows']) == 1


def test_the_page_peer_list_keeps_every_year_and_purpose_when_it_is_cut():
    """A long per-year list was cut at 500 rows from the top, so later years or purposes showed no peers
    although their tables used them (Codex, 2026-12-17). Every (purpose, year) now keeps its share."""
    from justdata.apps.dataexplorer import blueprint as bp
    rows = [{'name': f'L{p}{y}{i}', 'lei': f'X{p}{y}{i}', 'loans': 1000 - i, 'chosen_by': 'rule',
             'purpose': p, 'year': y}
            for p in ('purchase', 'refinance', 'equity') for y in (2023, 2024, 2025) for i in range(300)]
    page = bp.peer_list_for_page({'peer_list': rows, 'metadata': {'years': [2023, 2024, 2025]}})
    kept = page['rows']
    assert len(kept) <= bp.PEER_LIST_PAGE_LIMIT
    groups = {(r['purpose'], r['year']) for r in kept}
    assert len(groups) == 9
    for g in groups:
        mine = [r for r in kept if (r['purpose'], r['year']) == g]
        assert [r['loans'] for r in mine] == sorted((r['loans'] for r in mine), reverse=True)
        assert mine[0]['loans'] == 1000          # the largest peers of each group are the ones kept


def test_a_small_group_leaves_its_unused_places_to_the_others():
    from justdata.apps.dataexplorer import blueprint as bp
    rows = [{'name': f'S{i}', 'lei': f'S{i}', 'loans': 10, 'chosen_by': 'rule', 'purpose': 'equity', 'year': 2025}
            for i in range(3)]
    rows += [{'name': f'B{i}', 'lei': f'B{i}', 'loans': 900 - i, 'chosen_by': 'rule', 'purpose': 'purchase', 'year': 2025}
             for i in range(800)]
    kept = bp.peer_list_for_page({'peer_list': rows, 'metadata': {'years': [2025]}})['rows']
    assert len(kept) == bp.PEER_LIST_PAGE_LIMIT
    assert sum(r['purpose'] == 'equity' for r in kept) == 3
    big = [r['loans'] for r in kept if r['purpose'] == 'purchase']
    assert big == sorted(big, reverse=True) and big[0] == 900
