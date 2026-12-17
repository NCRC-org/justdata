"""Fixes from the 2026-12-07 DataExplorer live check: loan purpose in the filters line and Notes,
Table D year mapping, LEIs as text in the peer sheet, dash cells, the Contents tab and lender search."""
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
EXPORT_JS = (DE / 'static' / 'js' / 'de_lender_export.js').as_posix()
PICKER_JS = (DE / 'static' / 'js' / 'de_picker.js').as_posix()
REPORT_JS = DE / 'static' / 'js' / 'de_lender_report.js'

LEI = '2549005ABCDEFGHIJK12'


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


# ---- 1. Loan purpose in the filters line and the Excel Notes ------------------------------

def test_selected_loan_purposes_defaults_to_all_three():
    from justdata.apps.dataexplorer.lender_analysis.filters import selected_loan_purposes
    assert selected_loan_purposes({'loanPurpose': ['home-purchase']}) == ['purchase']
    assert selected_loan_purposes({'loanPurpose': ['refinance', 'home-equity']}) == ['refinance', 'equity']
    assert selected_loan_purposes({}) == ['purchase', 'refinance', 'equity']
    assert selected_loan_purposes(None) == ['purchase', 'refinance', 'equity']


def test_add_loan_purpose_to_metadata_keeps_existing_value():
    from justdata.apps.dataexplorer.lender_analysis.filters import add_loan_purpose_to_metadata
    result = {'metadata': {'hmda_filters': {'action_taken': ['1']}}}
    add_loan_purpose_to_metadata(result, {'loanPurpose': ['home-purchase']})
    assert result['metadata']['hmda_filters']['loan_purpose'] == ['purchase']
    add_loan_purpose_to_metadata(result, {'loanPurpose': ['refinance']})
    assert result['metadata']['hmda_filters']['loan_purpose'] == ['purchase']
    add_loan_purpose_to_metadata({'success': False}, {})  # no metadata: no error


def test_page_filters_line_states_loan_purpose():
    src = REPORT_JS.read_text(encoding='utf-8').replace('\r\n', '\n')
    codes = src[src.index('  var CODES = {'):src.index('  function $(id)')]
    fn_codes = src[src.index('  function codes('):src.index('  function filtersText')]
    fn = src[src.index('  function filtersText'):src.index('  // Plain-language description')]
    out = _node("var DASH = '-';" + codes + fn_codes + fn +
                "console.log(JSON.stringify([filtersText({action_taken:['1'], loan_purpose:['purchase']}),"
                "filtersText({loan_purpose:['purchase','refinance','equity']})]));")
    assert 'Loan purpose: Home purchase' in out[0] and 'Refinance' not in out[0]
    assert 'Loan purpose: Home purchase, Refinance, Home equity' in out[1]


def test_excel_notes_state_loan_purpose():
    out = _node(f"""
      global.window = global; const E = require('{EXPORT_JS}');
      const rows = E.notesRows({{lender: {{name: 'X'}}, hmda_filters: {{action_taken: ['1'], loan_purpose: ['purchase']}}}}, {{years: [2023]}}, 'now');
      const rows2 = E.notesRows({{lender: {{name: 'X'}}, hmda_filters: {{action_taken: ['1']}}}}, {{years: [2023]}}, 'now');
      console.log(JSON.stringify([rows, rows2]));
    """)
    assert ['loan purpose:', 'Home purchase'] in out[0]
    assert ['loan purpose:', 'Not recorded for this report'] in out[1]


# ---- 2. Table D (branch network) year mapping ----------------------------------------------

def test_sod_table_follows_latest_year():
    from justdata.apps.dataexplorer.lender_background import records
    from justdata.shared.core.sod_years import SOD_LATEST_YEAR
    assert records.sod_table_for_year(SOD_LATEST_YEAR) == records.SOD_CURRENT
    assert records.sod_table_for_year(SOD_LATEST_YEAR - 1) == records.SOD_LEGACY
    assert records.sod_table_for_year(2023) == records.SOD_LEGACY


def test_branch_trend_reads_both_tables_by_year():
    from justdata.apps.dataexplorer.lender_background import records
    client = MagicMock()
    client.query.return_value.result.return_value = [
        {'year': 2023, 'branches': 44, 'deposits_000s': 2059093, 'lmi_tract_branches': 10, 'minority_tract_branches': 5},
        {'year': 2024, 'branches': 44, 'deposits_000s': 2059092, 'lmi_tract_branches': 10, 'minority_tract_branches': 5},
    ]
    rows = records.branch_trend(client, '376273', [2023, 2024])
    sql = client.query.call_args[0][0]
    assert records.SOD_CURRENT in sql and records.SOD_LEGACY in sql and 'GROUP BY year' in sql
    assert [r['year'] for r in rows] == [2023, 2024]
    assert rows[0]['deposits_000s'] != rows[1]['deposits_000s']  # one dollar-thousand apart in the real data, not merged


# ---- 3. LEIs stay text in the peer sheet ----------------------------------------------------

def test_peer_sheet_keeps_lei_as_text():
    from justdata.apps.dataexplorer.lender_analysis import formatters
    rows = [{'cbsa_code': '10180', 'cbsa_name': 'Abilene', 'year': 2024, 'lender_name': 'PEER', 'lei': LEI, 'applications': 12}]
    with patch.object(formatters, 'execute_query', return_value=rows), patch.object(formatters, 'load_sql', return_value='{PROJECT_ID}{action_taken_clause}{construction_clause}{counties_list}{loan_type_clause}{occupancy_clause}{peer_leis_str}{purpose_clause}{reverse_clause}{total_units_clause}{years_int_str}'):
        out = formatters._generate_peer_data_sheet_for_excel('S' * 20, [LEI], [2024], ['01001'], {}, 'p', MagicMock())
    assert out[0]['LEI'] == LEI and isinstance(out[0]['LEI'], str)


def test_excel_cell_keeps_lei_text_and_converts_plain_numbers():
    out = _node(f"""
      global.window = global; const E = require('{EXPORT_JS}');
      console.log(JSON.stringify([E.cell('LEI', '{LEI}'), E.cell('Other', '{LEI}'), E.cell('LEI', '12345678901234567890'),
        E.toNumber('1,234'), E.toNumber('12.5%'), E.toNumber('+1.2pp'), E.toNumber('2549005X')]));
    """)
    assert out[0] == LEI and out[1] == LEI and out[2] == '12345678901234567890'
    assert out[3] == 1234 and out[4] == 12.5 and out[5] == '+1.2pp' and out[6] == '2549005X'


# ---- 4. Dash cells ---------------------------------------------------------------------------

def test_total_loans_diff_is_an_em_dash_all_the_way_to_excel():
    out = _node(f"""
      global.window = global; const E = require('{EXPORT_JS}');
      console.log(JSON.stringify([E.cell('2023_Diff', '\\u2014'), E.cell('2023_Diff', '\\ufffd'), E.cell('2023_Diff', 'N/A')]));
    """)
    em_dash = chr(0x2014)
    assert out == [em_dash, em_dash, 'N/A']
    src = (DE / 'lender_report_builder.py').read_text(encoding='utf-8')
    assert "_Diff'] = '" + em_dash + "'" in src and chr(0xFFFD) not in src


# ---- 5. Contents tab -------------------------------------------------------------------------

def test_contents_lists_notes_then_every_sheet():
    out = _node(f"""
      global.window = global; const E = require('{EXPORT_JS}');
      console.log(JSON.stringify(E.contentsRows([{{name: 'S1-Loan Purpose', desc: 'a'}}, {{name: 'Peers by CBSA & Year', desc: 'b'}}], 'Lender', 'now')));
    """)
    links = [r[0]['text'] for r in out if r and isinstance(r[0], dict)]
    assert links == ['Notes & Methodology', 'S1-Loan Purpose', 'Peers by CBSA & Year']
    assert out[0] == ['CONTENTS']


# ---- 6. Lender search -------------------------------------------------------------------------

def test_aliases_add_legal_name_and_expansions():
    from justdata.apps.dataexplorer.lender_search import aliases_for, expand_abbreviations, with_aliases
    assert expand_abbreviations('NAVY FCU') == 'NAVY Federal Credit Union'
    assert aliases_for('NAVY FCU', 'NAVY FEDERAL CREDIT UNION') == ['NAVY FEDERAL CREDIT UNION', 'NAVY Federal Credit Union'][:1]
    assert aliases_for('JPMORGAN CHASE BANK', 'JPMORGAN CHASE BANK') == []
    lenders = [{'name': 'NAVY FCU', 'lei': 'A'}, {'name': 'TD BANK', 'lei': 'B'}]
    out = with_aliases(lenders, {'A': 'NAVY FEDERAL CREDIT UNION'})
    assert out[0]['aliases'] == ['NAVY FEDERAL CREDIT UNION'] and 'aliases' not in out[1]
    assert 'aliases' not in lenders[0]  # the cached list is not changed


def test_picker_finds_navy_federal_through_aliases():
    out = _node(f"""
      const P = require('{PICKER_JS}');
      const all = [{{name: 'NAVY FCU', lei: 'A', aliases: ['NAVY FEDERAL CREDIT UNION']}}, {{name: 'TD BANK', lei: 'B'}}];
      const f = function (l) {{ return [l.name, l.lei].concat(l.aliases || []); }};
      console.log(JSON.stringify([P.rank('navy federal', all, f, 12, true).map(x => x.lei), P.rank('navy federal', all.map(l => ({{name: l.name, lei: l.lei}})), f, 12, true).length]));
    """)
    assert out == [['A'], 0]


@pytest.fixture
def app():
    from justdata.main.app import create_app
    a = create_app()
    a.config['TESTING'] = True
    return a


def test_lenders_route_adds_aliases(app, monkeypatch):
    from justdata.apps.dataexplorer import data_utils, lender_search
    lender_search.reset_caches()
    monkeypatch.setattr(data_utils, 'load_all_lenders18', lambda: [{'name': 'NAVY FCU', 'lei': 'A'}])
    monkeypatch.setattr(lender_search, 'load_legal_names', lambda: {'A': 'NAVY FEDERAL CREDIT UNION'})
    client = app.test_client()
    with client.session_transaction() as s:
        s['firebase_user'] = {'uid': 'test', 'email': 'test@example.org', 'email_verified': True}
        s['user_type'] = 'admin'
    body = client.get('/dataexplorer/api/lenders').get_json()
    assert body['lenders'][0]['aliases'] == ['NAVY FEDERAL CREDIT UNION']
    lender_search.reset_caches()


# ---- Review follow-ups -------------------------------------------------------------------------

def _real_export_headers():
    """Every column header the lender Excel can write, taken from the code that builds them."""
    import inspect
    import re
    from justdata.apps.dataexplorer.lender_analysis import formatters
    from justdata.apps.dataexplorer.lender_background import fdic, records
    headers = set()
    # Server-side row builders: the dict keys they emit.
    for fn in (fdic.structural_history, fdic.year_end_financials, records.feature_profile):
        headers |= set(re.findall(r"'([a-z][a-z0-9_]*)':", inspect.getsource(fn)))
    # SQL column aliases and the percentages added in Python.
    client = MagicMock()
    client.query.return_value.result.return_value = []
    records.branch_trend(client, '1', [2024])
    records.deposits_vs_lending(client, '1', 'L', 2024, 2024)
    for call in client.query.call_args_list:
        headers |= set(re.findall(r'\bAS (\w+)', call[0][0], flags=re.I))
        headers |= set(re.findall(r'SELECT (?:year|CAST\(year AS INT64\) AS year)', call[0][0]))
    headers |= {'year', 'lmi_tract_pct', 'minority_tract_pct'}
    # Peer, All Metros and Section 2 sheets.
    src = inspect.getsource(formatters)
    headers |= set(re.findall(r"'([A-Z][A-Za-z ]+)':", src))
    headers |= {'Metric', '2024_Subject', '2024_Peer', '2024_Diff', 'Home Purchase', 'Refinance', 'Home Equity',
                'Field', 'Value', 'Date', 'Event', 'Other institution', 'Other cert', 'Detail'}
    return sorted(headers)


# Headers that hold identifiers and must stay text. Everything else must keep numbers as numbers.
ID_HEADERS = {'lei', 'rssd', 'cert', 'other_cert', 'holding_company_rssd', 'occ_charter', 'code', 'LEI', 'CBSA Code',
              'Other cert', 'cbsa_code', 'geoid5', 'geoid', 'market_id'}


def test_every_lender_export_header_is_text_or_numeric_as_intended():
    headers = _real_export_headers()
    assert len(headers) > 40, headers  # the collection found the real builders
    out = _node(f"""
      global.window = global; const E = require('{EXPORT_JS}');
      const h = {json.dumps(headers)};
      console.log(JSON.stringify(h.map(x => [x, typeof E.cell(x, 17)])));
    """)
    as_text = {h for h, t in out if t == 'string'}
    # No header outside the identifier list is turned into text (the 2026-12-08 regression: *_tract_* columns).
    assert as_text <= ID_HEADERS, sorted(as_text - ID_HEADERS)
    for h in ('lmi_tract_branches', 'minority_tract_branches', 'lmi_tract_pct', 'minority_tract_pct', 'branches',
              'deposits_000s', 'year', 'originations', 'count', 'pct'):
        assert h in headers and h not in as_text, h
    # The identifier columns that really exist are text.
    for h in ('lei', 'other_cert', 'CBSA Code', 'LEI', 'Other cert'):
        assert h in as_text or h not in headers, h


def test_zero_padded_values_stay_text_in_any_column():
    out = _node(f"""
      global.window = global; const E = require('{EXPORT_JS}');
      console.log(JSON.stringify([E.cell('Detail', '0123'), E.cell('Value', '007'), E.cell('Value', '0'), E.cell('Value', '0.5'), E.cell('Value', '10')]));
    """)
    assert out == ['0123', '007', 0, 0.5, 10]


def test_spell_out_is_whole_word_only():
    out = _node(f"""
      const P = require('{PICKER_JS}');
      console.log(JSON.stringify([P.spellOut('navy fcu'), P.spellOut('customers bank'), P.spellOut('cu of texas'), P.spellOut('Cucumber CU')]));
    """)
    assert out == ['navy federal credit union', 'customers bank', 'credit union of texas', 'Cucumber credit union']


def test_export_times_are_eastern_ap_style():
    time_js = (DE / 'static' / 'js' / 'de_time.js').as_posix()
    out = _node(f"""
      const T = require('{time_js}');
      console.log(JSON.stringify([T.etStamp('2026-11-20T19:15:00'), T.etStamp('2026-12-07T14:00:00Z'), T.etStamp('2026-07-04T16:00:00+00:00'),
        T.etStamp('2026-12-07T17:00:00Z'), T.etStamp('2026-12-07T05:00:00Z'), T.etDate('2026-09-15T12:00:00Z'), /ET$/.test(T.etStamp(null))]));
    """)
    assert out == ['Nov. 20, 2026, 2:15 pm ET', 'Dec. 7, 2026, 9 am ET', 'July 4, 2026, 12 pm ET'.replace('12 pm', 'noon'),
                   'Dec. 7, 2026, noon ET', 'Dec. 7, 2026, midnight ET', 'Sept. 15, 2026', True]


@pytest.fixture
def clean_search_caches():
    from justdata.apps.dataexplorer import lender_search
    lender_search.reset_caches()
    yield lender_search
    lender_search.reset_caches()


def test_concurrent_list_requests_run_one_load(clean_search_caches, monkeypatch):
    import threading
    import time
    from justdata.apps.dataexplorer import data_utils
    calls = []

    def slow_load():
        calls.append(1)
        time.sleep(0.2)
        return [{'name': 'NAVY FCU', 'lei': 'A'}]

    monkeypatch.setattr(data_utils, 'load_all_lenders18', slow_load)
    monkeypatch.setattr(clean_search_caches, 'load_legal_names', lambda: {'A': 'NAVY FEDERAL CREDIT UNION'})
    results = []
    threads = [threading.Thread(target=lambda: results.append(clean_search_caches.get_lenders_with_aliases())) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(calls) == 1 and len(results) == 5
    assert all(r[0]['aliases'] == ['NAVY FEDERAL CREDIT UNION'] for r in results)
    clean_search_caches.get_lenders_with_aliases()
    assert len(calls) == 1  # served from the list cache


def test_failed_gleif_load_is_not_retried_within_five_minutes(clean_search_caches, monkeypatch):
    import justdata.shared.utils.bigquery_client as bq
    attempts = []

    def failing_client(*a, **k):
        attempts.append(1)
        raise RuntimeError('BigQuery unavailable')

    monkeypatch.setattr(bq, 'get_bigquery_client', failing_client)
    assert clean_search_caches.load_legal_names() == {}
    assert clean_search_caches.load_legal_names() == {}
    assert len(attempts) == 1
    clean_search_caches._cache['at'] -= clean_search_caches._FAILURE_TTL_SECONDS + 1  # the window ends
    clean_search_caches.load_legal_names()
    assert len(attempts) == 2


def test_list_still_has_display_names_when_gleif_is_unavailable(clean_search_caches, monkeypatch):
    from justdata.apps.dataexplorer import data_utils
    import justdata.shared.utils.bigquery_client as bq
    loads = []
    monkeypatch.setattr(data_utils, 'load_all_lenders18', lambda: loads.append(1) or [{'name': 'NAVY FCU', 'lei': 'A'}])
    monkeypatch.setattr(bq, 'get_bigquery_client', MagicMock(side_effect=RuntimeError('down')))
    first = clean_search_caches.get_lenders_with_aliases()
    assert first[0]['name'] == 'NAVY FCU'
    # The expansion of the display name still works without GLEIF.
    assert first[0]['aliases'] == ['NAVY Federal Credit Union']
    assert clean_search_caches._list_cache['ttl'] == clean_search_caches._FAILURE_TTL_SECONDS  # retried after 5 minutes, not an hour
