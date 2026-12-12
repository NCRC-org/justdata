"""Area Report changes (Jay, 2026-12-12): loan cost zeros, the Show menu on Section 3 lender tables, no LEI on the page.
Hand-made numbers, no network."""
import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from justdata.apps.dataexplorer.report_builder.sections.loan_costs import (
    create_lender_loan_costs_table, create_loan_costs_table)
from justdata.apps.dataexplorer.report_builder.top_lenders import (
    S3_MAX, add_rank, names_for_size, size_keys, top_lender_names)

ROOT = Path(__file__).resolve().parents[3]
DE = ROOT / 'justdata' / 'apps' / 'dataexplorer'
SHARED_JS = ROOT / 'justdata' / 'shared' / 'web' / 'static' / 'js'
SENTENCE = ('Averages count every loan that reports the value, including values of zero. '
            'Lenders that are exempt from reporting a cost leave it blank, and blank values are not counted.')


def _read(*parts):
    return Path(*parts).read_text(encoding='utf-8')


# ---- 1. Loan cost zeros ------------------------------------------------------------------------------

def _cost_row(lei, loans, avg_cost, count, year=2025):
    return {'year': year, 'lei': lei, 'lender_name': lei, 'total_originations': loans,
            'avg_property_value': 300000.0, 'avg_loan_amount': 200000.0, 'avg_interest_rate': 6.0,
            'avg_total_loan_costs': avg_cost, 'avg_origination_charges': avg_cost,
            'total_loan_costs_count': count, 'origination_charges_count': count}


def test_a_small_lenders_zeros_count_in_the_area_cost_average():
    # 10 loans: 2 report 0 and 8 report 100, so the average is 80 over 10 loans (not 100)
    t = create_loan_costs_table(pd.DataFrame([_cost_row('A', 10, 80.0, 10)]), [2025]).set_index('Metric')['2025']
    assert t['Closing Costs'] == '$80' and t['Origination Fees'] == '$80'


def test_a_lender_average_of_zero_is_counted_with_the_loans_that_report_it():
    rows = [_cost_row('SMALL', 10, 0.0, 10), _cost_row('BIG', 5000, 100.0, 10)]
    t = create_loan_costs_table(pd.DataFrame(rows), [2025]).set_index('Metric')['2025']
    assert t['Closing Costs'] == '$50'                      # was $100: the small lender's zero was dropped


def test_blank_costs_are_still_left_out_and_exempt_basis_years_change_nothing():
    rows = [_cost_row('X', 500, float('nan'), 0), _cost_row('Y', 500, 100.0, 500)]
    df = pd.DataFrame(rows)
    plain = create_loan_costs_table(df, [2025]).set_index('Metric')['2025']
    basis = create_loan_costs_table(df, [2025], exempt_basis_years=[2025]).set_index('Metric')['2025']
    assert plain['Closing Costs'] == '$100' and plain.equals(basis)


def test_the_lender_cost_table_counts_zeros_the_same_way():
    out = create_lender_loan_costs_table(pd.DataFrame([_cost_row('A', 10, 80.0, 10)]), 2025).iloc[0]
    assert out['Closing Costs'] == '$80'


def test_the_zero_wording_is_the_same_everywhere():
    for path in [DE / 'templates' / 'partials' / '_de_area_methods.html', DE / 'static' / 'js' / 'de_area_export.js',
                 DE / 'static' / 'js' / 'de_area_tables.js', DE / 'static' / 'js' / 'de_lender_export.js',
                 DE / 'templates' / 'partials' / '_lender_report_methodology.html']:
        text = _read(path)
        assert SENTENCE in text, path.name
        assert 'fewer than 1,000' not in text and 'small-lender rule' not in text, path.name


# ---- 2. Top lenders count control --------------------------------------------------------------------

def _many_lenders(n, year=2025):
    return pd.DataFrame([{'lei': f'L{i:04d}', 'lender_name': f'Lender {i:04d}', 'year': year,
                          'total_originations': 1000 - i // 2} for i in range(n)])


def test_ranked_list_is_capped_at_250_and_ordered_by_loans_then_lei():
    names = top_lender_names(_many_lenders(300), n=S3_MAX)
    assert len(names) == 250 and S3_MAX == 250
    assert names[:4] == ['Lender 0000', 'Lender 0001', 'Lender 0002', 'Lender 0003']   # ties by LEI
    assert names[:10] == top_lender_names(_many_lenders(300))                           # the default is its first 10


def test_menu_sizes_and_the_rank_column():
    assert size_keys(300) == ['10', '25', '50', 'all'] and size_keys(30) == ['10', '25', 'all'] and size_keys(8) == ['all']
    names = [f'N{i}' for i in range(40)]
    assert names_for_size(names, '25') == names[:25] and names_for_size(names, 'all') == names
    table = add_rank(pd.DataFrame({'Lender': ['N3', 'N0', 'N1']}), names)
    assert table['_rank'].tolist() == [3, 0, 1]


def test_section_three_payload_carries_the_ranked_lenders(monkeypatch):
    """The coordinator source keeps the top 10 as the default view and carries the ranked list and its totals."""
    src = _read(DE / 'report_builder' / 'coordinator.py')
    for key in ("'lender_total'", "'lender_cap'", "'costs_lender_total'", "'race_disclosure_by_size'", "'income_exclusion_note_by_size'"):
        assert key in src
    assert 'n=S3_MAX' in src and 'top_lender_names = ranked_names[:S3_DEFAULT]' in src


node = pytest.mark.skipif(not shutil.which('node'), reason='node not installed')

MENU = """
require(%s);
var R = globalThis.AppReport;
function fakeTable() { var t = { tBodies: [{ innerHTML: '' }], handlers: {} };
  t.tHead = { innerHTML: '', addEventListener: function (type, fn) { t.handlers[type] = fn; }, querySelectorAll: function () { return []; } }; return t; }
function names(t) { var m = t.tBodies[0].innerHTML.match(/<th scope="row">(.*?)<\\/th>/g) || []; return m.map(function (x) { return x.replace(/<[^>]*>/g, ''); }); }
function rows(n) { var r = []; for (var i = 1; i <= n; i++) r.push({ name: 'L' + i, _rank: i - 1, loans: n - i }); return r; }
globalThis.document = { createElement: function () {
  var sel = { innerHTML: '', value: '', handlers: {}, addEventListener: function (t, f) { this.handlers[t] = f; } };
  return { className: '', innerHTML: '', hidden: false, querySelector: function () { return sel; }, _select: sel }; } };
var btn = { hidden: true, parentNode: { insertBefore: function (el) { btn.menu = el; } }, setAttribute: function () {}, addEventListener: function () {} };
function options(sel) { return (sel.innerHTML.match(/<option value="(.*?)">(.*?)<\\/option>/g) || []).map(function (o) { return o.replace(/<[^>]*>/g, ''); }); }
var columns = [{ key: 'name', label: 'Lender' }, { key: 'loans', label: 'Loans', numeric: true }];
var byRank = function (a, b) { return a._rank - b._rank; };
"""


def _menu(body):
    script = MENU % json.dumps(str(SHARED_JS / 'app_report.js')) + body
    out = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', check=True, timeout=30)
    return json.loads(out.stdout)


@node
def test_show_menu_on_the_area_lender_table_offers_10_25_50_and_all_with_the_total():
    out = _menu("""
      var t = fakeTable(), seen = [];
      R.sortableTable(t, rows(250), columns, { topN: 10, sizes: [10, 25, 50], expandButton: btn, defaultSort: byRank,
        allLabel: function (n) { return 'Top ' + n + ' of 412 lenders'; }, onView: function (s, n) { seen.push([s, n]); } });
      var sel = btn.menu._select, o = { options: options(sel), start: names(t).length, hidden: btn.hidden };
      sel.value = '25'; sel.handlers.change(); o.n25 = names(t).length;
      sel.value = 'all'; sel.handlers.change(); o.nall = names(t).length; o.seen = seen;
      process.stdout.write(JSON.stringify(o));
    """)
    assert out['options'] == ['Top 10 lenders', 'Top 25 lenders', 'Top 50 lenders', 'Top 250 of 412 lenders']
    assert out['start'] == 10 and out['n25'] == 25 and out['nall'] == 250 and out['hidden'] is True
    assert out['seen'] == [[10, 250], [25, 250], [250, 250]]


@node
def test_show_menu_only_offers_smaller_sizes_and_sorting_stays_inside_the_view():
    out = _menu("""
      var t = fakeTable(); var o = {};
      R.sortableTable(t, rows(30), columns, { topN: 10, sizes: [10, 25, 50], expandButton: btn, defaultSort: byRank });
      o.options = options(btn.menu._select);
      t.handlers.click({ target: { closest: function () { return { getAttribute: function () { return '1'; } }; } } });  // Loans, ascending
      o.sorted = names(t);
      process.stdout.write(JSON.stringify(o));
    """)
    assert out['options'] == ['Top 10 lenders', 'Top 25 lenders', 'All lenders (30)']
    assert sorted(out['sorted']) == sorted(f'L{i}' for i in range(1, 11))      # only the ten in view move


def test_area_tables_use_the_shared_control_and_no_lei_column():
    js = _read(DE / 'static' / 'js' / 'de_area_tables.js')
    assert 'sizes: S3_SIZES' in js and 'S3_SIZES = [10, 25, 50]' in js and 'defaultSort: byRank' in js
    assert 'LEI' not in js
    assert len(js.splitlines()) <= 500 and len(_read(SHARED_JS / 'app_report.js').splitlines()) <= 500
    methods = _read(DE / 'templates' / 'partials' / '_de_area_methods.html')
    assert 'Show menu' in methods and 'at most 250 lenders per table' in methods


# ---- 3. LEI on the page --------------------------------------------------------------------------------

def test_same_named_lenders_are_numbered_not_shown_with_an_lei():
    from justdata.apps.dataexplorer.report_builder.lender_identity import canonicalize_lenders
    df = pd.DataFrame([
        {'lei': 'B' * 20, 'lender_name': 'First Bank', 'year': 2025, 'lender_type': 'Bank'},
        {'lei': 'A' * 20, 'lender_name': 'First Bank', 'year': 2025, 'lender_type': 'Bank'},
        {'lei': 'C' * 20, 'lender_name': 'Other Bank', 'year': 2025, 'lender_type': 'Bank'}])
    out = canonicalize_lenders(df)
    by_lei = dict(zip(out['lei'], out['lender_name']))
    assert by_lei['A' * 20] == 'First Bank (1)' and by_lei['B' * 20] == 'First Bank (2)' and by_lei['C' * 20] == 'Other Bank'
    assert not any('LEI' in n for n in out['lender_name'])
