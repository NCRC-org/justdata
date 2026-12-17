"""LendSight Section 2 tables get the population against lending bars Section 1 has (Jay, 2026-12-13)."""
import json
import pathlib
import shutil
import subprocess
import textwrap

import pytest

JS = pathlib.Path(__file__).parents[3] / 'justdata/shared/web/static/js/lendsight'
NODE = shutil.which('node')

HARNESS = textwrap.dedent("""
    const fs = require('fs');
    global.window = { AppReport: { esc: s => String(s) } };
    new Function('window', fs.readFileSync(process.argv[1], 'utf8'))(global.window);
    const table = { classList: { add() {} }, tHead: { innerHTML: '' }, tBodies: [{ innerHTML: '' }] };
    const data = [{ Metric: 'Total Loans', '2024': '1,000', '2025': '1,200', 'Population Share (%)': '', Change: '+20.0%' },
                  { Metric: 'Low to Moderate Income Borrowers', '2024': '40.0%', '2025': '42.5%', 'Population Share (%)': '38.0%', Change: '+2.5pp' },
                  { Metric: 'Low Income Borrowers', '2024': '15.0%', '2025': '16.0%', 'Population Share (%)': '', Change: '+1.0pp' }];
    const plain = { classList: { add() {} }, tHead: { innerHTML: '' }, tBodies: [{ innerHTML: '' }] };
    window.LendSight.tables.unified(table, data, { mode: 'shareBar', hidePopShare: true, metricLabel: 'Borrower Income' });
    window.LendSight.tables.unified(plain, data, { metricLabel: 'Borrower Income' });
    console.log(JSON.stringify({ head: table.tHead.innerHTML, body: table.tBodies[0].innerHTML, plainHead: plain.tHead.innerHTML }));
""")


@pytest.mark.skipif(NODE is None, reason='node not installed')
def test_bars_replace_the_population_share_column():
    out = json.loads(subprocess.run([NODE, '-e', HARNESS, str(JS / 'ls_tables.js')], capture_output=True, text=True,
                                    check=True, encoding='utf-8').stdout)
    assert 'Population</span> vs <span class="ls-head-lend">lending' in out['head']
    assert 'Pop. share' not in out['head'] and 'Pop. share' in out['plainHead']
    assert out['body'].count('class="ls-bars"') == 2                     # one per share row, none on the Total row
    assert 'ls-bar--population' in out['body'] and '>38.0<' in out['body'] and '>42.5<' in out['body']


def test_the_three_section_2_tables_ask_for_the_bars():
    src = (JS / 'ls_report.js').read_text(encoding='utf-8')
    assert src.count("mode: 'shareBar', hidePopShare: true") == 4        # race (Section 1) and the three Section 2 tables


def test_first_column_and_bars_heading_can_wrap_so_the_tables_do_not_scroll_sideways():
    css = (JS.parents[1] / 'css/lendsight.css').read_text(encoding='utf-8')
    assert '.ls-table th[scope="row"], .ls-table thead th:first-child, .ls-table thead th.ls-bars-col { white-space: normal; }' in css
    # Numbers and years still never wrap.
    assert '.ls-table th, .ls-table td { padding: 6px 6px; white-space: nowrap; }' in css
