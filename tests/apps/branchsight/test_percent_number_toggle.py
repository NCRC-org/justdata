"""Percent | Number toggle for the BranchSight tables (Jay, 2026-12-13)."""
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
    const buttons = [];
    const host = { className: '', innerHTML: '', listeners: {},
      addEventListener(t, f) { this.listeners[t] = f; },
      querySelectorAll() { return buttons; } };
    const win = { AppReport: { esc: s => String(s) } };
    global.window = win;
    new Function('window', fs.readFileSync(process.argv[1], 'utf8'))(win);
    const seen = [];
    const t = win.AppReport.viewToggle(host, { onChange: v => seen.push(v) });
    const click = v => host.listeners.click({ target: { closest: () => ({ getAttribute: () => v }) } });
    const start = t.get();
    click('number'); click('number'); click('percent');
    console.log(JSON.stringify({ start, seen, end: t.get(), html: host.innerHTML }));
""")


@pytest.mark.skipif(NODE is None, reason='node not installed')
def test_toggle_defaults_to_percent_and_reports_each_change_once():
    out = subprocess.run([NODE, '-e', HARNESS, str(JS / 'app_view_toggle.js')], capture_output=True, text=True, check=True).stdout
    got = json.loads(out)
    assert got['start'] == 'percent'
    assert got['seen'] == ['number', 'percent']      # a click on the view already shown does nothing
    assert got['end'] == 'percent'
    assert 'data-view="percent"' in got['html'] and 'data-view="number"' in got['html']


def test_branchsight_tables_use_the_toggle_and_drop_the_two_columns():
    js = (JS / 'branchsight/br_report.js').read_text()
    assert "R.viewToggle($('brSummaryViewToggle')" in js and "R.viewToggle($('brBankViewToggle')" in js
    assert "'Acquired'" not in js and "'Transferred Out'" not in js
    tpl = (pathlib.Path(__file__).parents[3] / 'justdata/apps/branchsight/templates/partials/branchsight_report_template.html').read_text(encoding='utf-8')
    assert 'id="brSummaryViewToggle"' in tpl and 'id="brBankViewToggle"' in tpl
