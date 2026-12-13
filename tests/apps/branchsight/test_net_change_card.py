"""BranchSight net change summary card, second after Total Branches: net change in branches over the study period (Jay, 2026-12-13)."""
import json
import pathlib
import shutil
import subprocess
import textwrap

import pytest

JS = pathlib.Path(__file__).parents[3] / 'justdata/shared/web/static/js/branchsight/br_report.js'
NODE = shutil.which('node')

HARNESS = textwrap.dedent("""
    const fs = require('fs');
    const html = {};
    const win = {
      AppReport: { esc: s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;'),
                   sortNumber: v => parseFloat(String(v).replace(/,/g, '')) },
      LendSight: {}, document: undefined
    };
    global.window = win;
    global.document = { getElementById: id => (html[id] = html[id] || {}), querySelectorAll: () => [] };
    new Function('window', 'document', fs.readFileSync(process.argv[1], 'utf8'))(win, global.document);
    const { rows, years } = JSON.parse(process.argv[2]);
    win.BranchSight.report.summary(rows, years);
    console.log(JSON.stringify(html.brSummary.innerHTML));
""")


def _cards(rows, years):
    out = subprocess.run([NODE, '-e', HARNESS, str(JS), json.dumps({'rows': rows, 'years': years})],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _rows(first, last):
    def r(name, a, b):
        return {'Variable': name, '2021': a, '2025': b, 'Net Change': b - a}
    return [r('Total Branches', first, last), r('LMI Only Branches', 3, 2),
            r('MMCT Only Branches', 4, 4), r('Both LMICT/MMCT Branches', 1, 1)]


@pytest.mark.skipif(NODE is None, reason='node not installed')
def test_card_shows_loss_over_the_study_period():
    html = _cards(_rows(120, 104), ['2021', '2025'])
    assert html.count('app-summary-figure') == 5
    assert '-16' in html and 'Net change in branches, 2021 to 2025' in html
    assert '120 in 2021, 104 in 2025' in html
    # Second card, right after Total Branches.
    assert html.index('Net change in branches') < html.index('LMI only') and html.index('Branches, 2025') < html.index('Net change in branches')


@pytest.mark.skipif(NODE is None, reason='node not installed')
def test_card_shows_gain_with_a_plus_sign():
    html = _cards(_rows(80, 95), ['2021', '2025'])
    assert '+15' in html and html.count('app-summary-figure') == 5


@pytest.mark.skipif(NODE is None, reason='node not installed')
def test_no_card_for_a_single_year_or_missing_year():
    assert _cards(_rows(80, 95), ['2025']).count('app-summary-figure') == 4
    rows = _rows(80, 95)
    rows[0]['2021'] = None
    assert _cards(rows, ['2021', '2025']).count('app-summary-figure') == 4
