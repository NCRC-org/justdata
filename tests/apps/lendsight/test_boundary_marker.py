"""The "New census boundaries" marker is only for tables about census tracts (Jay, 2026-12-13)."""
import json
import pathlib
import shutil
import subprocess
import textwrap

import pytest

JS = pathlib.Path(__file__).parents[3] / 'justdata/shared/web/static/js/lendsight/ls_tables.js'
NODE = shutil.which('node')

HARNESS = textwrap.dedent("""
    const fs = require('fs');
    global.window = { AppReport: { esc: s => String(s) } };
    new Function('window', fs.readFileSync(process.argv[1], 'utf8'))(global.window);
    function run(opts) {
      const table = { classList: { add() {} }, tHead: { innerHTML: '' }, tBodies: [{ innerHTML: '' }] };
      const data = [{ Metric: 'Total Loans', '2021': '100', '2022': '110', '2023': '120', Change: '+20.0%' },
                    { Metric: 'Low Income', '2021': '5.0%', '2022': '6.0%', '2023': '7.0%', Change: '+2.0pp' }];
      window.LendSight.tables.unified(table, data, opts);
      return [table.tHead.innerHTML.includes('New census boundaries'), table.tHead.innerHTML.includes('ls-boundary'),
              table.tBodies[0].innerHTML.includes('ls-boundary')];
    }
    console.log(JSON.stringify([run({}), run({ boundary: false })]));
""")


@pytest.mark.skipif(NODE is None, reason='node not installed')
def test_boundary_marker_only_on_tract_tables():
    out = subprocess.run([NODE, '-e', HARNESS, str(JS)], capture_output=True, text=True, check=True).stdout
    default, borrower = json.loads(out)
    assert default == [True, True, True]          # tract tables keep the marker, header and column line
    assert borrower == [False, False, False]      # borrower race and income tables have none


def test_race_and_borrower_income_tables_opt_out():
    page = (JS.parent / 'ls_report.js').read_text(encoding='utf-8')
    assert "metricLabel: 'Race / Ethnicity', boundary: false" in page
    assert "boundary: false, mode: 'shareBar', hidePopShare: true, peek: peekFor(data, 'income_borrowers'), metricLabel: 'Borrower Income'" in page
    assert page.count('boundary: false') == 2     # the two tract tables are not opted out
