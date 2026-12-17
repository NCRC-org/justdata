"""The ranked, sortable report tables (AppReport.sortableTable in app_report.js).

Regression (Jay, 2026-12-11, from the first info session): with a top-10 lender table, clicking a column header sorted
the entire lender list and then showed the first 10, so a 33-loan lender appeared in a top-10 table. The view is now
fixed first (the biggest rows by the default ranking, sized by the Show menu: top 10, top 50 or all) and a click on a
header reorders only those rows. Run under node with small fakes for the DOM."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[2] / "justdata" / "shared" / "web" / "static" / "js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")


def _node(script: str):
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True, timeout=30)
    return json.loads(out.stdout)


HARNESS = """
require(%(path)s);
var R = globalThis.AppReport;
function fakeTable() {
  var t = { tBodies: [{ innerHTML: '' }], handlers: {} };
  t.tHead = { innerHTML: '', addEventListener: function (type, fn) { t.handlers[type] = fn; }, querySelectorAll: function () { return []; } };
  return t;
}
function clickHeader(t, idx) { t.handlers.click({ target: { closest: function () { return { getAttribute: function () { return String(idx); } }; } } }); }
function names(t) { var m = t.tBodies[0].innerHTML.match(/<th scope="row">(.*?)<\\/th>/g) || []; return m.map(function (x) { return x.replace(/<[^>]*>/g, ''); }); }
// Rows: Lender 1..N with loans falling from N*10 down, and an 'Asian' share that RISES with the lender number,
// so the highest Asian share belongs to the smallest lender (the one that must never jump into a top-10 view).
function makeRows(n) { var r = []; for (var i = 1; i <= n; i++) r.push({ name: 'Lender ' + i, loans: (n - i + 1) * 10, asian: i }); return r; }
var columns = [{ key: 'name', label: 'Lender' }, { key: 'loans', label: 'Total', numeric: true }, { key: 'asian', label: 'Asian', numeric: true }];
var byLoans = function (a, b) { return b.loans - a.loans; };
function fakeDoc() {
  globalThis.document = { createElement: function () {
    var sel = { innerHTML: '', value: '', handlers: {}, addEventListener: function (t, f) { this.handlers[t] = f; } };
    return { className: '', innerHTML: '', hidden: false, querySelector: function () { return sel; }, _select: sel };
  } };
}
function fakeButton() { var made = []; return { hidden: true, textContent: '', attrs: {}, setAttribute: function (k, v) { this.attrs[k] = v; }, addEventListener: function (t, f) { this.click = f; },
  parentNode: { insertBefore: function (el) { made.push(el); } }, made: made }; }
function options(sel) { return (sel.innerHTML.match(/<option value="(.*?)">(.*?)<\\/option>/g) || []).map(function (o) { return o.replace(/<[^>]*>/g, ''); }); }
"""


def run(body: str):
    return _node(f"{HARNESS % {'path': json.dumps(str(JS / 'app_report.js'))}}\n{body}")


def test_sorting_a_top_10_view_reorders_only_those_ten_rows():
    out = run("""
      fakeDoc(); var t = fakeTable(), btn = fakeButton();
      R.sortableTable(t, makeRows(120), columns, { topN: 10, expandButton: btn, defaultSort: byLoans });
      var out = { start: names(t) };
      clickHeader(t, 2);                       // Asian, ascending
      out.asc = names(t);
      clickHeader(t, 2);                       // Asian, descending: the biggest Asian share among the ten, not among all 120
      out.desc = names(t);
      process.stdout.write(JSON.stringify(out));
    """)
    top10 = [f"Lender {i}" for i in range(1, 11)]
    assert out["start"] == top10
    assert sorted(out["asc"]) == sorted(top10) and sorted(out["desc"]) == sorted(top10)   # same ten rows, only reordered
    assert out["desc"][0] == "Lender 10" and out["asc"][0] == "Lender 1"                    # never Lender 120


def test_show_menu_offers_top_10_top_50_and_all_and_sorting_stays_inside_the_choice():
    out = run("""
      fakeDoc(); var t = fakeTable(), btn = fakeButton();
      R.sortableTable(t, makeRows(120), columns, { topN: 10, expandButton: btn, defaultSort: byLoans });
      var wrap = btn.made[0], sel = wrap._select, out = {};
      out.options = options(sel); out.value = sel.value; out.menuHidden = wrap.hidden; out.toggleHidden = btn.hidden;
      sel.value = '50'; sel.handlers.change();
      out.n50 = names(t).length;
      clickHeader(t, 2); clickHeader(t, 2);
      out.top50sorted = names(t).slice(0, 2);
      sel.value = 'all'; sel.handlers.change();
      out.nAll = names(t).length; out.allSorted = names(t)[0];
      out.valueAfterAll = sel.value;
      process.stdout.write(JSON.stringify(out));
    """)
    assert out["options"] == ["Top 10 lenders", "Top 50 lenders", "All lenders (120)"]
    assert out["value"] == "10" and out["menuHidden"] is False and out["toggleHidden"] is True
    assert out["n50"] == 50 and out["top50sorted"] == ["Lender 50", "Lender 49"]
    assert out["nAll"] == 120 and out["allSorted"] == "Lender 120"        # all rows: now the real maximum shows
    assert out["valueAfterAll"] == "all"


def test_menu_only_offers_sizes_smaller_than_the_list_and_hides_when_ten_or_fewer():
    out = run("""
      fakeDoc(); var out = {};
      var t1 = fakeTable(), b1 = fakeButton();
      R.sortableTable(t1, makeRows(30), columns, { topN: 10, expandButton: b1, defaultSort: byLoans });
      out.thirty = options(b1.made[0]._select); out.thirtyHidden = b1.made[0].hidden;
      var t2 = fakeTable(), b2 = fakeButton();
      R.sortableTable(t2, makeRows(8), columns, { topN: 10, expandButton: b2, defaultSort: byLoans });
      out.eight = names(t2).length; out.eightHidden = b2.made[0].hidden;
      process.stdout.write(JSON.stringify(out));
    """)
    assert out["thirty"] == ["Top 10 lenders", "All lenders (30)"] and out["thirtyHidden"] is False
    assert out["eight"] == 8 and out["eightHidden"] is True


def test_the_view_is_fixed_before_a_filter_and_a_filter_change_resets_the_sort():
    out = run("""
      fakeDoc(); var t = fakeTable(), btn = fakeButton(), type = 'all';
      var rows = makeRows(40).map(function (r, i) { r.type = i % 2 ? 'Credit Union' : 'Bank'; return r; });
      var view = R.sortableTable(t, rows, columns, { topN: 10, expandButton: btn, defaultSort: byLoans,
        filter: function (r) { return type === 'all' || r.type === type; } });
      var out = { all: names(t).slice(0, 3) };
      clickHeader(t, 2);
      type = 'Credit Union'; view.render();
      out.cu = names(t); out.cuOptions = options(btn.made[0]._select);
      process.stdout.write(JSON.stringify(out));
    """)
    assert out["all"] == ["Lender 1", "Lender 2", "Lender 3"]
    assert out["cu"][0] == "Lender 2" and len(out["cu"]) == 10                 # the filter's own top 10, sort reset
    assert out["cuOptions"] == ["Top 10 lenders", "All lenders (20)"]


def test_without_a_document_the_old_toggle_still_works_and_still_sorts_inside_the_view():
    out = run("""
      delete globalThis.document; var t = fakeTable(), btn = fakeButton();
      R.sortableTable(t, makeRows(60), columns, { topN: 10, expandButton: btn, defaultSort: byLoans, labels: { noun: 'banks' } });
      var out = { n: names(t).length, label: btn.textContent, hidden: btn.hidden };
      clickHeader(t, 2); clickHeader(t, 2);
      out.sorted = names(t)[0];
      btn.click();
      out.nAfter = names(t).length; out.labelAfter = btn.textContent;
      process.stdout.write(JSON.stringify(out));
    """)
    assert out["n"] == 10 and out["label"] == "Show all banks" and out["hidden"] is False
    assert out["sorted"] == "Lender 10"
    assert out["nAfter"] == 60 and out["labelAfter"] == "Show top 10 only"


def test_tables_without_a_top_n_are_unchanged():
    out = run("""
      fakeDoc(); var t = fakeTable();
      R.sortableTable(t, makeRows(25), columns, { defaultSort: byLoans });
      var out = { n: names(t).length };
      clickHeader(t, 2); clickHeader(t, 2);
      out.first = names(t)[0];
      process.stdout.write(JSON.stringify(out));
    """)
    assert out == {"n": 25, "first": "Lender 25"}
