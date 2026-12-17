"""Peek: a percentage shows its number while the pointer is over it (Jay, 2026-12-13). Excel splits and share block."""
import json
import pathlib
import shutil
import subprocess
import textwrap

import pandas as pd
import pytest

from justdata.shared.reporting.report_builder import split_bank_tract_columns, summary_share_block

JS = pathlib.Path(__file__).parents[3] / 'justdata/shared/web/static/js'
NODE = shutil.which('node')


def test_bank_tract_cells_split_into_count_and_share():
    bank = pd.DataFrame([{'Bank Name': 'A', 'LMI Only Branches': '1 (3.7%)', 'MMCT Only Branches': '9 (33.3%)',
                          'Both LMICT/MMCT Branches': '0 (0.0%)'},
                         {'Bank Name': 'B', 'LMI Only Branches': '1,204 (—)', 'MMCT Only Branches': '—',
                          'Both LMICT/MMCT Branches': '2 (5.0%)'}])
    out = split_bank_tract_columns(bank)
    assert out.loc[0, 'LMI Only Branches'] == 1 and out.loc[0, 'LMI Only Branches (% of bank branches)'] == 3.7
    assert out.loc[0, 'Both LMICT/MMCT Branches'] == 0 and out.loc[0, 'Both LMICT/MMCT Branches (% of bank branches)'] == 0.0
    assert out.loc[1, 'LMI Only Branches'] == 1204 and pd.isna(out.loc[1, 'LMI Only Branches (% of bank branches)'])
    assert pd.isna(out.loc[1, 'MMCT Only Branches'])


def test_section_1_share_block_is_percent_of_total_branches():
    summary = pd.DataFrame([{'Variable': 'Total Branches', '2022': 200, '2023': None, 'Net Change': 4},
                            {'Variable': 'LMI Only Branches', '2022': 10, '2023': None, 'Net Change': 1},
                            {'Variable': 'MMCT Only Branches', '2022': 50, '2023': None, 'Net Change': 0}])
    block = summary_share_block(summary)
    assert list(block['Variable']) == ['LMI Only Branches (% of total branches)', 'MMCT Only Branches (% of total branches)']
    assert list(block['2022']) == [5.0, 25.0]
    assert block['2023'].isna().all()          # no data stays no data, never 0


HARNESS = textwrap.dedent("""
    const fs = require('fs');
    const handlers = {};
    function mk(text, peek) {
      const c = { text, attrs: peek ? { 'data-peek': peek } : {}, classes: new Set(), cellIndex: 0, tbl: null,
        get textContent() { return this.text; }, set textContent(v) { this.text = v; },
        getAttribute(k) { return this.attrs[k]; }, setAttribute(k, v) { this.attrs[k] = v; },
        removeAttribute(k) { delete this.attrs[k]; } };
      c.classList = { add: k => c.classes.add(k), remove: k => c.classes.delete(k) };
      c.closest = sel => sel === 'table' ? c.tbl : c;
      return c;
    }
    // A two-column table: a name column with no peek and a percentage column with it.
    const head = [mk('Bank'), mk('LMI only')];
    const rows = [[mk('A'), mk('30.0%', '12 branches')], [mk('B'), mk('7.5%', '3 branches')], [mk('Total'), mk('100.0%')]];
    const table = { tHead: { rows: [{ cells: head }] },
      querySelectorAll: () => rows.map(r => ({ cells: r })) };
    [head, ...rows].forEach(r => r.forEach((c, i) => { c.cellIndex = i; c.tbl = table; }));
    const outside = { closest: () => null };
    const doc = { addEventListener: (t, f) => { handlers[t] = f; }, documentElement: { addEventListener: (t, f) => { handlers['html-' + t] = f; } } };
    global.window = { document: doc };
    global.setTimeout = () => 1; global.clearTimeout = () => {};
    new Function('window', fs.readFileSync(process.argv[1], 'utf8'))(global.window);
    const col = () => rows.map(r => r[1].text);
    const log = [];
    handlers.pointerover({ target: rows[0][1] }); log.push(col(), [...head[1].classes]);   // one cell turns the whole column
    handlers.pointerover({ target: rows[1][1] }); log.push(col());                        // moving down the column keeps it
    handlers.pointerover({ target: rows[0][0] }); log.push(col(), [...head[1].classes]);  // another column restores it
    handlers.pointerover({ target: head[1] }); log.push(col());                           // the header turns it too
    handlers.pointerover({ target: outside }); log.push(col());                           // off the table restores it
    handlers.pointerdown({ target: rows[1][1] }); handlers['html-mouseleave'](); log.push(col());
    handlers.pointerover({ target: rows[0][0] }); log.push(rows.map(r => r[0].text));     // a column with no peek is left alone
    console.log(JSON.stringify(log));
""")


@pytest.mark.skipif(NODE is None, reason='node not installed')
def test_peek_turns_the_hovered_column_into_numbers_and_back():
    out = subprocess.run([NODE, '-e', HARNESS, str(JS / 'app_peek.js')], capture_output=True, text=True, check=True).stdout
    log = json.loads(out)
    assert log[0] == ['12 branches', '3 branches', '100.0%'] and log[1] == ['is-peek-col']   # total row is left alone
    assert log[2] == ['12 branches', '3 branches', '100.0%']
    assert log[3] == ['30.0%', '7.5%', '100.0%'] and log[4] == []
    assert log[5] == ['12 branches', '3 branches', '100.0%']
    assert log[6] == ['30.0%', '7.5%', '100.0%']
    assert log[7] == ['30.0%', '7.5%', '100.0%']
    assert log[8] == ['A', 'B', 'Total']


def test_branchsight_tables_peek_and_drop_the_two_columns():
    js = (JS / 'branchsight/br_report.js').read_text()
    assert 'peek:' in js and 'viewToggle' not in js
    assert "'Acquired'" not in js and "'Transferred Out'" not in js
    page = (pathlib.Path(__file__).parents[3] / 'justdata/shared/web/templates/app_page.html').read_text(encoding='utf-8')
    assert 'js/app_peek.js' in page and 'app_view_toggle' not in page


def test_hover_shows_only_the_number_in_the_three_sight_apps_and_branchsight_cards_share_one_row():
    """Jay, 2026-12-13: hovering changes the number only, with no "loans" or "branches" beside it."""
    root = JS
    for name in ('branchsight/br_report.js', 'lendsight/ls_report.js', 'lendsight/ls_tables.js', 'bizsight/bs_report.js'):
        src = (root / name).read_text(encoding='utf-8')
        assert "? ' loan' : ' loans'" not in src and "? ' branch' : ' branches'" not in src, name
    tpl = (JS.parents[4] / 'justdata/apps/branchsight/templates/partials/branchsight_report_template.html').read_text(encoding='utf-8')
    assert 'app-summary app-summary--row' in tpl
    css = (JS.parent / 'css/app.css').read_text(encoding='utf-8')
    assert '.app-summary--row { grid-auto-flow: column;' in css
