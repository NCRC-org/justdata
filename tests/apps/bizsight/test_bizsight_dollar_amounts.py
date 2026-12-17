"""BizSight dollar amounts (T6, 2026-12-01) and the LMI card (BZ-031).

Stored and exported amounts are whole dollars. Screen, PDF and narrative
format every figure at its own scale with one rule, in money.format_money and
its twin bs_money.js. Excel holds dollars as numbers with a dollar format
under "Total loan amount". The LMI header card is Table 2's "Amount to LMI
Tracts" row, with its basis in the label.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

from justdata.apps.bizsight.excel_export import DOLLAR_FORMAT, save_bizsight_excel_report
from justdata.apps.bizsight.money import (
    AMOUNT_LABEL, LMI_AMOUNT_LABEL, NO_DATA, format_money, narrative_rows, report_to_dollars,
)
from justdata.apps.bizsight.report_builder import create_comparison_table, create_county_summary_table
from tests.apps.bizsight.test_bizsight_denominator import ROW

ROOT = Path(__file__).resolve().parents[3]
JS = ROOT / "justdata/shared/web/static/js/bizsight"

CASES = [
    (0, "$0"),
    (400, "$400"),
    (25_000, "$25K"),
    (999_500, "$1.0M"),        # rounds up to the next scale
    (1_000_000, "$1.0M"),
    (26_250_000_000, "$26.3B"),  # halves round up
    (361_200_000, "$361.2M"),
    (1, "$1"),
    (1_000, "$1K"),
    (1_400, "$1K"),            # never $0K for a nonzero amount
    (None, NO_DATA),
    (float("nan"), NO_DATA),
]


@pytest.mark.parametrize("value,expected", CASES, ids=[str(c[0]) for c in CASES])
def test_one_formatter_at_every_scale(value, expected):
    assert format_money(value) == expected


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_page_formatter_matches_the_python_one():
    values = [v for v, _ in CASES if v is None or v == v]  # NaN has no JSON form
    script = (f"require({json.dumps(str(JS / 'bs_money.js'))});"
              f"console.log(JSON.stringify({json.dumps(values)}.map(globalThis.BizSightMoney.format)))")
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert out == [format_money(v) for v in values]


def _tables():
    df = pd.DataFrame([ROW])
    county = create_county_summary_table(df, [2024])
    comparison = create_comparison_table(df, {'total_amount': 5_000.0}, {'total_amount': 70_000.0})
    lenders = pd.DataFrame([{'Lender Name': 'A BANK', 'Num Total': 3, 'Amt Total': 25.0,
                             'Amt Under 100K %': 40.0}])
    summary = {'total_loans': 100, 'total_loan_amount': 1000.0, 'amtsb_under_1m': 500.0,
               'lmi_tract_amount': 300.0, 'pct_dollars_to_lmi_tracts': 37.5}
    return report_to_dollars(county, comparison, lenders, summary)


def test_stored_amounts_are_whole_dollars_and_shares_are_unchanged():
    county, comparison, lenders, summary, _ = _tables()
    c = county.set_index('Variable')['2024']
    assert c[AMOUNT_LABEL] == 1_000_000 and c[LMI_AMOUNT_LABEL] == 300_000
    assert c['Amount to LMI Tracts (% of Classified Amount)'] == pytest.approx(37.5)
    assert c['Total Loans'] == 100
    m = comparison.set_index('Metric')
    assert m.loc[AMOUNT_LABEL, 'County (2024)'] == 1_000_000
    assert m.loc[AMOUNT_LABEL, 'State (2024)'] == 5_000_000
    assert m.loc[AMOUNT_LABEL, 'National (2024)'] == 70_000_000
    assert lenders.loc[0, 'Amt Total'] == 25_000 and lenders.loc[0, 'Amt Under 100K %'] == 40.0
    assert summary['total_loan_amount'] == 1_000_000 and summary['amtsb_under_1m'] == 500_000
    assert summary['pct_dollars_to_lmi_tracts'] == 37.5


def test_lmi_card_reproduces_from_table_2():
    """BZ-031: the card's figure is Table 2's LMI dollar row, and the share in
    its label times the classified dollars gives the same figure."""
    county, *_ = _tables()
    c = county.set_index('Variable')['2024']
    classified = 800_000  # ROW: $1,000K total, $200K with no tract classification
    assert c[LMI_AMOUNT_LABEL] == pytest.approx(c['Amount to LMI Tracts (% of Classified Amount)'] / 100 * classified)
    # The summary card now shows the share of loans in LMI tracts (Table 1), with its basis
    # (four cards like the other apps, 2026-12-06).
    js = (JS / 'bs_report.js').read_text()
    assert "Loans to LMI Tracts (% of Classified Loans)" in js
    assert "Of loans with a tract income level" in js
    assert "Average loan amount" not in js


def test_narrative_gets_formatted_amounts():
    county, comparison, lenders, _, _ = _tables()
    rows = {r['Variable']: r for r in narrative_rows(county.to_dict('records'), 'Variable')}
    assert rows[AMOUNT_LABEL]['2024'] == '$1.0M' and rows[LMI_AMOUNT_LABEL]['2024'] == '$300K'
    assert rows['Amount to LMI Tracts (% of Classified Amount)']['2024'] == pytest.approx(37.5)
    m = {r['Metric']: r for r in narrative_rows(comparison.to_dict('records'), 'Metric')}
    assert m[AMOUNT_LABEL]['National (2024)'] == '$70.0M'
    assert narrative_rows(lenders.to_dict('records'))[0]['Amt Total'] == '$25K'
    # The narrative quotes dollars as the page shows them (format_money), from facts (2026-12-04).
    narrative = (ROOT / 'justdata/apps/bizsight/ai_analysis.py').read_text()
    assert 'format_money(' in narrative


def test_excel_holds_dollars_with_a_dollar_format(tmp_path):
    county, comparison, lenders, _, _ = _tables()
    out = tmp_path / 'bizsight.xlsx'
    save_bizsight_excel_report({'county_summary_table': county.to_dict('records'),
                                'comparison_table': comparison.to_dict('records'),
                                'top_lenders_table': lenders.to_dict('records')},
                               str(out), {'years': [2024]})
    wb = load_workbook(out)
    ws = wb['County Summary - Amount']
    row = next(r for r in ws.iter_rows(min_row=2) if r[0].value == AMOUNT_LABEL)
    assert row[1].value == 1_000_000 and row[1].number_format == DOLLAR_FORMAT
    pct = next(r for r in ws.iter_rows(min_row=2) if '%' in str(r[0].value))
    assert pct[1].number_format != DOLLAR_FORMAT
    lws = wb['Top Lenders - Amount (2024)']
    headers = [c.value for c in lws[1]]
    assert AMOUNT_LABEL in headers
    cell = lws.cell(row=2, column=headers.index(AMOUNT_LABEL) + 1)
    assert cell.value == 25_000 and cell.number_format == DOLLAR_FORMAT
    text = ' '.join(str(c.value) for s in wb.worksheets for r in s.iter_rows() for c in r if c.value)
    assert 'in millions' not in text and '$000s' not in text and 'thousands of dollars' not in text


def test_no_unit_suffix_or_thousands_wording_left():
    paths = [*(ROOT / 'justdata/apps/bizsight').rglob('*.py'), *(ROOT / 'justdata/apps/bizsight/templates').rglob('*.html'),
             *JS.glob('*.js')]
    for p in paths:
        if p.name == 'money.py':
            continue
        text = p.read_text()
        assert '(in millions)' not in text, p
        assert '$000s' not in text, p
    template = (ROOT / 'justdata/apps/bizsight/templates/bizsight_analysis.html').read_text()
    assert template.index('bs_money.js') < template.index('bs_report.js')


# ---- #289 merged with T6: LendSight's year-by-year table draws BizSight's ----
# county tables. Dollar cells are formatted at their own scale ("$25K",
# "$1.2M"), which the table cannot parse, so BizSight hands it the whole
# dollars for the trend line. LendSight passes no hook and is unchanged.

LS_TABLES = ROOT / "justdata/shared/web/static/js/lendsight/ls_tables.js"


def _unified(rows, with_trend):
    script = f"""
globalThis.window = globalThis;
window.AppReport = {{ esc: function (s) {{ return String(s); }} }};
require({json.dumps(str(LS_TABLES))});
function fakeTable() {{
  return {{ classList: {{ add: function () {{}} }}, tHead: {{ innerHTML: '' }}, tBodies: [{{ innerHTML: '' }}] }};
}}
var rows = {json.dumps(rows)};
var raw = {{ 'Total loan amount': [25000, 1200000] }};
var t = fakeTable();
window.LendSight.tables.unified(t, rows, {with_trend and "{ trend: function (row) { return raw[row.Metric] || null; } }" or "{}"});
console.log(JSON.stringify(t.tBodies[0].innerHTML));
"""
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_scaled_dollar_rows_keep_their_trend_line():
    rows = [{"Metric": "Total loan amount", "2023": "$25K", "2024": "$1.2M", "Change": "+4700.0%"}]
    assert "ls-spark" not in _unified(rows, with_trend=False)  # why the hook exists
    html = _unified(rows, with_trend=True)
    assert "ls-spark is-up" in html and "$25K" in html and "$1.2M" in html


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_lendsight_rows_without_the_hook_are_unchanged():
    rows = [{"Metric": "Total Loans", "2023": "5,789", "2024": "6,012", "Change": "+3.9%"}]
    assert "ls-spark is-up" in _unified(rows, with_trend=False)


def test_county_table_total_row_and_trend_use_the_new_label():
    js = (JS / "bs_report.js").read_text()
    assert "variable === 'Total loan amount'" in js
    assert "Total Loan Amount" not in js
    assert "trend: function (row)" in js


def test_table_2_split_keeps_the_total_loan_amount_row():
    """"Total loan amount" (lowercase, no "Loans") matched neither table filter, so Table 2 had no
    total row (Jay, 2026-12-13). The dollar rows are matched without regard to case."""
    import pathlib
    js = (pathlib.Path(__file__).parents[3] / 'justdata/shared/web/static/js/bizsight/bs_report.js').read_text(encoding='utf-8')
    assert "/amount/i.test(r.Variable" in js
    assert "indexOf('Amount') >= 0; });\n    countyTable" not in js
