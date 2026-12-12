"""Wording fixes from the retest of the deployed testing site (round 3, 2026-12-12)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
JD = ROOT / 'justdata'


def _read(*parts) -> str:
    return JD.joinpath(*parts).read_text(encoding='utf-8')


# ---- 2. loan purpose sentence ---------------------------------------------------------------

def test_no_loan_purpose_equals_literal_where_purposes_are_selectable():
    for rel in (('shared', 'web', 'static', 'js', 'lendsight', 'ls_report.js'),
                ('apps', 'lendsight', 'report_builder', 'excel_export', 'writer.py'),
                ('apps', 'lendsight', 'method_notes.py'),
                ('apps', 'lendsight', 'pdf_report.py'),
                ('apps', 'lendsight', 'templates', 'partials', 'lendsight_methods.html')):
        text = _read(*rel)
        assert 'loan purpose = 1' not in text and 'loan purpose IN' not in text, rel


def test_excel_methods_show_the_selected_purposes(tmp_path):
    from openpyxl import load_workbook
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    out = tmp_path / 'ls.xlsx'
    save_mortgage_excel_report({}, str(out), {'years': [2023, 2024], 'counties': ['Hamilton County, Ohio'],
                                              'loan_purpose': ['purchase', 'equity']})
    ws = load_workbook(out)['Methods and Definitions']
    text = '\n'.join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
    assert 'Loan Purpose: Home Purchase (code 1), Home Equity (codes 2 and 4)' in text
    assert 'loan purpose = 1' not in text


# ---- 3. static Key Findings use the HHI band names -------------------------------------------

def test_static_hhi_findings_say_low_moderate_high_concentration():
    from justdata.shared.analysis.narrative import templates as T
    low = T.hhi(2024, 1234.4, 'X County', 'mortgage lending')
    assert '1,234, which falls in the low concentration band' in low
    assert 'moderate concentration' in T.hhi(2024, 2000, 'X County', 'mortgage lending')
    assert 'high concentration' in T.hhi(2024, 4455.48, 'X County', 'deposits', show_value=False)
    change = T.hhi_change(2021, 2000, 2025, 900)
    assert 'moved from moderate concentration to low concentration' in change
    for text in (low, T.hhi_bands(), change):
        assert 'unconcentrated' not in text and 'DOJ/FTC bands' not in text
        assert 'moderately concentrated' not in text and 'highly concentrated' not in text


# ---- 4. BizSight static text has no parentheticals --------------------------------------------

def test_no_competitive_market_parenthetical_in_static_hhi_text():
    from justdata.shared.utils.hhi import hhi_concentration_label
    assert hhi_concentration_label(900) == 'Low concentration'
    for rel in (('apps', 'bizsight', 'excel_export.py'),
                ('apps', 'bizsight', 'pdf_report.py'),
                ('apps', 'bizsight', 'templates', 'partials', 'bizsight_methods.html'),
                ('shared', 'utils', 'hhi.py'),
                ('shared', 'reporting', 'report_builder.py')):
        text = _read(*rel)
        assert '(competitive market)' not in text and '(highly concentrated)' not in text, rel
    web = _read('apps', 'bizsight', 'templates', 'partials', 'bizsight_methods.html')
    assert 'more competitive markets' not in web


def test_bizsight_excel_hhi_sheet_and_methods_use_plain_labels(tmp_path):
    text = _read('apps', 'bizsight', 'excel_export.py')
    assert 'HHI < 1,500: Low concentration' in text and 'Low concentration (' not in text


# ---- 5. BizSight header names its real source ---------------------------------------------------

def test_bizsight_header_chip_is_ffiec_cra_not_census_acs():
    from justdata.shared.web.registry import NAV_GROUPS
    entry = next(i for g in NAV_GROUPS for i in g.items if i.key == 'bizsight')
    assert entry.sources == ('FFIEC CRA',)


# ---- 6. the Connecticut note in BizSight web methods is for Connecticut only --------------------

def test_bizsight_connecticut_methods_note_is_hidden_unless_connecticut():
    html = _read('apps', 'bizsight', 'templates', 'partials', 'bizsight_methods.html')
    assert re.search(r'<li id="bsMethodsCt" hidden><strong>Connecticut:</strong>', html)
    js = _read('shared', 'web', 'static', 'js', 'bizsight', 'bs_report.js')
    assert "/,\\s*Connecticut\\s*$/" in js and "indexOf('09') === 0" in js
    assert "$('bsMethodsCt')" in js and 'ctMethods.hidden = !ctArea' in js


def test_bizsight_connecticut_methods_rule_runs_as_written():
    import json
    import shutil
    import subprocess
    import pytest
    if not shutil.which('node'):
        pytest.skip('node not installed')
    js = _read('shared', 'web', 'static', 'js', 'bizsight', 'bs_report.js')
    m = re.search(r"var ctArea = (.*?);\r?\n", js)
    expr = m.group(1)
    script = ("function f(md){ return %s; }"
              "console.log(JSON.stringify([f({county_name:'Hamilton County, Ohio',geoid5:'39061'}),"
              "f({county_name:'Hartford County, Connecticut',geoid5:'09003'}),"
              "f({county_name:'Capitol Planning Region',geoid5:'09110'})]));") % expr
    out = subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True, timeout=30)
    assert json.loads(out.stdout) == [False, True, True]
