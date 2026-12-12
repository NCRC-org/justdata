"""Race and ethnicity data disclosure (Jay Richardson, 2026-12-12).

Shares are of loans with race and ethnicity data. Loans with none are left out
of the base and never shown as a row. Every report says so under its race
tables with the real count, has a methods heading "Race and ethnicity data",
and the Excel workbooks hold the count by year and every group, however small.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

from justdata.shared.utils import race_disclosure as rd

ROOT = Path(__file__).resolve().parents[2]
DE = ROOT / 'justdata' / 'apps' / 'dataexplorer'
LS = ROOT / 'justdata' / 'apps' / 'lendsight'
YEARS = [2023, 2024]
RACE_COLS = [c for _, _, c in rd.GROUPS]
ANCHOR = '#' + rd.METHODS_ANCHOR


def _text(*parts) -> str:
    return Path(ROOT, *parts).read_text(encoding='utf-8')


def _flat(s: str) -> str:
    return re.sub(r'\s+', ' ', s)


def _df(with_data=965):
    """Two years of 1,000 loans. Native American (0.5%), Hawaiian/Pacific Islander (0.3%) and
    Multi-Racial (0.7%) are each under 1% of loans, so the web table hides them."""
    rows = []
    for y in YEARS:
        rows.append({'year': y, 'lender_name': 'FIRST BANK', 'lei': 'LEI0000000000000001', 'lender_type': 'Bank',
                     'geoid5': '48301', 'county_state': 'Loving County, Texas', 'total_originations': 1000,
                     'loans_with_demographic_data': with_data, 'white_originations': 600, 'hispanic_originations': 200,
                     'black_originations': 100, 'asian_originations': 50, 'native_american_originations': 5,
                     'hopi_originations': 3, 'multi_racial_originations': 7, 'lmib_originations': 0,
                     'lmict_originations': 0, 'mmct_originations': 0, 'total_loan_amount': 1000000})
    return pd.DataFrame(rows)


# ---- The sentence ------------------------------------------------------------------------------

def test_sentence_has_the_real_figure_to_one_decimal_with_commas():
    assert rd.disclosure_sentence(18600, 16406) == (
        'Shares are of loans with race and ethnicity data. 11.8% of loans (2,194) in this report have none '
        'and are excluded.')


def test_sentence_under_a_tenth_of_a_percent_says_fewer_than():
    s = rd.disclosure_sentence(100000, 99950)
    assert 'fewer than 0.1% of loans (50)' in s.lower() and '0.0%' not in s
    assert rd.disclosure_sentence(10000, 9999).lower().count('fewer than 0.1%') == 1
    assert '0.1% of loans (1)' in rd.disclosure_sentence(1000, 999)       # exactly 0.1% is a figure
    assert rd.disclosure_sentence(1000, 990).startswith(rd.RULE + ' 1.0% of loans (10)')


def test_sentence_with_zero_excluded_says_so_without_a_percent():
    s = rd.disclosure_sentence(500, 500)
    assert s == rd.RULE + ' No loans in this report lack race and ethnicity data.'
    assert '%' not in s.split(rd.RULE)[1]
    assert "None of the lender's loans" in rd.disclosure_sentence(500, 500, "the lender's loans")


def test_sentence_without_a_figure_states_the_rule_and_no_number():
    no_figure = rd.RULE + ' ' + rd.NO_FIGURE
    for total, with_data in ((None, None), (100, None), (None, 100), (0, 0), (100, 101), (100, -1), ('x', 'y')):
        s = rd.disclosure_sentence(total, with_data)
        assert s == no_figure, (total, with_data)
        assert not re.search(r'\d', s)


def test_scope_words_follow_what_was_counted():
    s = rd.disclosure_sentence(1000, 900, "the lender's loans", 'in this report')
    assert '10.0% of the lender\'s loans (100) in this report have none and are excluded.' in s
    assert rd.disclosure_sentence(1000, 900, "these lenders' loans", 'in this table').count('in this table') == 1


def test_year_rows_come_from_the_same_data_the_table_uses():
    rows = rd.year_rows(_df(), YEARS)
    assert [r['year'] for r in rows] == YEARS
    r = rows[0]
    assert (r['total_loans'], r['loans_with_race_data'], r['loans_without_race_data']) == (1000, 965, 35)
    assert r['pct_without_race_data'] == 3.5 and r['available'] is True
    assert r['native_american'] == 5 and r['multi_racial'] == 7
    assert rd.totals(rows) == (2000, 1930)
    assert rd.report_sentence(rows) == rd.disclosure_sentence(2000, 1930)
    assert rd.latest_year_sentence(rows).endswith('(35) in 2024 have none and are excluded.')
    # A year with no rows is no data, never zero; only the years asked for are counted.
    assert [r['year'] for r in rd.year_rows(_df(), [2024, 2030])] == [2024]


def test_a_data_path_without_the_count_gives_no_figure():
    no_column = _df().drop(columns=['loans_with_demographic_data'])
    placeholder = _df(with_data=0)               # the tract summary table carries a placeholder 0
    for df in (no_column, placeholder):
        rows = rd.year_rows(df, YEARS)
        assert all(r['available'] is False and r['loans_without_race_data'] is None for r in rows)
        assert rd.totals(rows) == (None, None)
        assert rd.report_sentence(rows) == rd.RULE + ' ' + rd.NO_FIGURE
    # One year without a count means no combined figure, not a partial one.
    mixed = rd.year_rows(_df(), YEARS)
    mixed[1]['available'] = False
    assert rd.totals(mixed) == (None, None)


def test_lender_table_rows_carry_the_count_flag():
    from justdata.apps.dataexplorer.report_builder.sections.lender_race_ethnicity import create_lender_race_ethnicity_table
    table = create_lender_race_ethnicity_table(_df(), YEARS)
    assert rd.rows_from_lender_table(table.to_dict('records')) == {'total': 2000, 'with_data': 1930}
    bare = create_lender_race_ethnicity_table(_df().drop(columns=['loans_with_demographic_data']), YEARS)
    assert rd.rows_from_lender_table(bare.to_dict('records')) is None


# ---- Methods heading, contents entry and the link rows ------------------------------------------

METHODS = {
    'lendsight': ('apps/lendsight/templates/partials/lendsight_methods.html',
                  ['apps/lendsight/templates/partials/lendsight_report_template.html']),
    'dataexplorer-area': ('apps/dataexplorer/templates/partials/_de_area_methods.html',
                          ['apps/dataexplorer/templates/area_report.html']),
    'dataexplorer-lender': ('apps/dataexplorer/templates/partials/_lender_report_methodology.html',
                            ['apps/dataexplorer/templates/lender_report.html']),
}


@pytest.mark.parametrize('name', sorted(METHODS))
def test_methods_heading_has_an_id_a_contents_entry_and_the_text(name):
    methods_rel, report_rels = METHODS[name]
    html = _text('justdata', *methods_rel.split('/'))
    assert re.search(r'<h[456][^>]*id="%s"[^>]*>%s</h[456]>' % (rd.METHODS_ANCHOR, rd.METHODS_HEADING), html) or \
        re.search(r'id="%s">\s*<h4>%s</h4>' % (rd.METHODS_ANCHOR, rd.METHODS_HEADING), html)
    toc = re.search(r'<nav class="app-methods-toc".*?</nav>', html, re.S).group(0)
    assert 'href="%s">%s</a>' % (ANCHOR, rd.METHODS_HEADING) in toc
    flat = _flat(html)
    for paragraph in rd.METHODS_PARAGRAPHS:
        assert paragraph in flat
    # What is counted and excluded, why, and the one caveat.
    assert 'lower for every group and cannot be compared with the population' in flat
    assert 'varies by lender and by year' in flat and 'less reliable' in flat
    for vendor in ('Anthropic', 'Claude', 'OpenAI', 'Google'):
        assert vendor not in ' '.join(rd.METHODS_PARAGRAPHS)
    # The "Methods:" link rows under the report's race tables point at it.
    for rel in report_rels:
        report = _text('justdata', *rel.split('/'))
        rows = re.findall(r'<p class="app-methods-link">.*?</p>', report)
        assert any('href="%s">%s</a>' % (ANCHOR, rd.METHODS_HEADING) in r for r in rows), rel
    assert 'id="%s"' % rd.METHODS_ANCHOR in html


def test_the_pages_say_the_web_hides_small_groups_and_excel_has_every_group():
    area = _flat(_text('justdata', 'apps', 'dataexplorer', 'templates', 'partials', '_de_area_methods.html'))
    assert 'The web page hides groups under 1% of loans. The Excel download includes every group.' in area


def test_excel_methods_sheet_has_the_race_data_section(tmp_path):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    out = tmp_path / 'ls.xlsx'
    rows = rd.year_rows(_df(), YEARS)
    save_mortgage_excel_report({'raw_data': _df(), 'race_disclosure': rd.disclosure(rows)}, str(out),
                               {'years': YEARS, 'counties': ['Loving County, Texas']})
    ws = load_workbook(out)['Methods and Definitions']
    cells = [(c.value, ws.cell(row=c.row, column=2).value) for c in ws['A'] if c.value]
    assert (rd.METHODS_HEADING, '') in [(a, b or '') for a, b in cells]
    text = '\n'.join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
    for paragraph in rd.METHODS_PARAGRAPHS:
        assert paragraph in text
    assert '3.5% of loans (70) in this report have none and are excluded.' in text


# ---- LendSight Excel ---------------------------------------------------------------------------

def _lendsight_wb(tmp_path, report):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    out = tmp_path / 'ls.xlsx'
    save_mortgage_excel_report(report, str(out), {'years': YEARS, 'counties': ['Loving County, Texas']})
    return load_workbook(out)


def _sheet(wb, prefix):
    return wb[[n for n in wb.sheetnames if n.startswith(prefix)][0]]


def test_a_group_under_one_percent_is_in_the_excel_and_not_in_the_web_table():
    from justdata.apps.lendsight.report_builder.sections.demographics import create_demographic_overview_table
    from justdata.apps.lendsight.report_builder.excel_export.demographic import create_demographic_overview_table_for_excel
    web = create_demographic_overview_table(_df(), YEARS)
    excel = create_demographic_overview_table_for_excel(_df(), YEARS)
    hidden = {'Native American', 'Hawaiian/Pacific Islander', 'Multi-Racial'}
    assert not hidden & set(web['Metric'])
    assert {'White', 'Hispanic', 'Black', 'Asian'} <= set(web['Metric'])
    assert hidden <= set(excel['Metric'])
    # Every group the HMDA classification produces, once each.
    groups = [m for m in excel['Metric'] if m != 'Total Loans']
    assert sorted(groups) == sorted(label for _, label, _ in rd.GROUPS) and len(groups) == len(set(groups))
    # The same table with all_groups on is the Excel's list of groups, on the web's rule for shares.
    from_web = create_demographic_overview_table(_df(), YEARS, all_groups=True)
    assert sorted(m for m in from_web['Metric'] if m != 'Total Loans') == sorted(groups)
    # Shares are of loans with race and ethnicity data (965), counts as they are.
    native = excel[excel['Metric'] == 'Native American'].iloc[0]
    assert native['2024'] == pytest.approx(5 / 965 * 100)


def test_lendsight_excel_has_every_group_and_the_count_block_as_numbers(tmp_path):
    rows = rd.year_rows(_df(), YEARS)
    wb = _lendsight_wb(tmp_path, {'raw_data': _df(), 'race_disclosure': rd.disclosure(rows)})
    s1 = _sheet(wb, 'Section 1 - ')
    metrics = [r[0] for r in s1.iter_rows(min_row=2, values_only=True)]
    for label in ('Native American', 'Hawaiian/Pacific Islander', 'Multi-Racial'):
        assert label in metrics
    share = [c.value for c in s1[1]].index('2024')
    native = [r for r in s1.iter_rows(min_row=2, values_only=True) if r[0] == 'Native American'][0]
    assert isinstance(native[share], float) and native[share] == pytest.approx(5 / 965 * 100)
    notes = '\n'.join(str(r[0]) for r in s1.iter_rows(min_row=2, values_only=True) if r[0] and str(r[0]).startswith('Note'))
    assert rd.EXCEL_HIDE_NOTE in notes and rd.disclosure_sentence(2000, 1930) in notes

    block = _sheet(wb, 'Section 1b')
    header = [c.value for c in block[1]]
    assert header == ['Year', 'Total loans', 'Loans with race and ethnicity data',
                      'Loans without race and ethnicity data', 'Percent of all loans without race and ethnicity data (%)']
    data = [r for r in block.iter_rows(min_row=2, max_row=4)]
    assert [c.value for c in data[0]] == [2023, 1000, 965, 35, 3.5]
    assert [c.value for c in data[2]] == ['All years', 2000, 1930, 70, 3.5]
    for row in data:
        for cell in row[1:]:
            assert cell.data_type == 'n' and isinstance(cell.value, (int, float)), cell.coordinate
        assert row[4].number_format == '0.0"%"' and row[1].number_format == '#,##0'
    text = '\n'.join(str(c.value) for r in block.iter_rows() for c in r if c.value)
    assert rd.EXCEL_BLOCK_TITLE in text


def test_a_stored_report_without_raw_rows_still_writes_every_group(tmp_path):
    rows = rd.year_rows(_df(), YEARS)
    page_table = pd.DataFrame([{'Metric': 'Total Loans', '2023': '1,000', '2024': '1,000'},
                               {'Metric': 'White', '2023': '62.2%', '2024': '62.2%'}])
    wb = _lendsight_wb(tmp_path, {'demographic_overview': page_table, 'race_disclosure': rd.disclosure(rows)})
    s1 = _sheet(wb, 'Section 1 - ')
    metrics = [r[0] for r in s1.iter_rows(min_row=2, values_only=True)]
    assert 'Multi-Racial' in metrics and 'Hawaiian/Pacific Islander' in metrics
    assert _sheet(wb, 'Section 1b')['D2'].value == 35


def test_an_older_stored_report_does_not_claim_every_group(tmp_path):
    page_table = pd.DataFrame([{'Metric': 'Total Loans', '2023': '1,000', '2024': '1,000'},
                               {'Metric': 'White', '2023': '62.2%', '2024': '62.2%'}])
    wb = _lendsight_wb(tmp_path, {'demographic_overview': page_table})
    s1 = _sheet(wb, 'Section 1 - ')
    notes = '\n'.join(str(r[0]) for r in s1.iter_rows(min_row=2, values_only=True) if r[0] and str(r[0]).startswith('Note'))
    assert rd.EXCEL_HIDE_NOTE not in notes and 'hides groups under 1% of loans' in notes
    assert not [n for n in wb.sheetnames if n.startswith('Section 1b')]
    assert rd.RULE in notes and not re.search(r'\d+ in this report', notes)    # no figure, no invention


# ---- Section 1 to 2 text cells become numbers ----------------------------------------------------

def test_section_2_cells_are_numbers_with_the_page_formats(tmp_path):
    from justdata.shared.utils.no_data import NO_DATA
    borrowers = pd.DataFrame([
        {'Metric': 'Total Loans', '2023': '14,754', '2024': '15,001', 'Population Share (%)': '', 'Change': '+1.7%'},
        {'Metric': 'Low Income Borrowers', '2023': '47.3%', '2024': NO_DATA, 'Population Share (%)': '12.5%', 'Change': '+1.2pp'},
        {'Metric': 'Moderate Income Borrowers', '2023': '5.0%', '2024': '4.0%', 'Population Share (%)': 'N/A', 'Change': '-1.0pp'},
    ])
    wb = _lendsight_wb(tmp_path, {'income_borrowers': borrowers, 'income_tracts': borrowers.copy(),
                                  'minority_tracts': borrowers.copy()})
    for prefix in ('Section 2a', 'Section 2b', 'Section 2c'):
        ws = _sheet(wb, prefix)
        head = [c.value for c in ws[1]]
        cell = lambda row, col: ws.cell(row=row, column=head.index(col) + 1)   # noqa: E731
        assert cell(2, '2023').value == 14754 and cell(2, '2023').data_type == 'n' and cell(2, '2023').number_format == '#,##0'
        assert cell(3, '2023').value == 47.3 and cell(3, '2023').data_type == 'n' and cell(3, '2023').number_format == '0.0"%"'
        assert cell(3, 'Population Share (%)').value == 12.5 and cell(3, 'Population Share (%)').number_format == '0.0"%"'
        assert cell(2, 'Change').value == 1.7 and cell(2, 'Change').number_format == '+0.0"%";-0.0"%";0.0"%"'
        assert cell(3, 'Change').value == 1.2 and cell(3, 'Change').number_format == '+0.0"pp";-0.0"pp";0.0"pp"'
        assert cell(4, 'Change').value == -1.0 and cell(4, 'Change').data_type == 'n'
        # Dashes and N/A stay text.
        assert cell(3, '2024').value == NO_DATA and cell(3, '2024').data_type == 's'
        assert cell(4, 'Population Share (%)').value == 'N/A' and cell(4, 'Population Share (%)').data_type == 's'
        assert cell(2, 'Metric').value == 'Total Loans'


def test_text_numbers_helper_handles_percent_signed_and_dash_cells():
    from justdata.shared.utils.no_data import NO_DATA, text_numbers_to_numbers
    df = pd.DataFrame({'A': ['47.3%', '0.0%', '-2.5%', NO_DATA, 'N/A'], 'B': ['+1.2pp', '-0.4pp', '0.0pp', '+3.0%', '12']})
    out = text_numbers_to_numbers(df)
    assert list(out['A'][:3]) == [47.3, 0.0, -2.5] and out['A'][3] == NO_DATA and out['A'][4] == 'N/A'
    assert list(out['B'][:4]) == [1.2, -0.4, 0.0, 3.0] and out['B'][4] == 12
    formats = out.attrs['number_formats']
    assert formats[(0, 'A')] == '0.0"%"' and formats[(2, 'A')] == '0.0"%"'
    assert formats[(0, 'B')] == '+0.0"pp";-0.0"pp";0.0"pp"' and formats[(2, 'B')] == '0.0"pp"'
    assert (3, 'A') not in formats and (4, 'B') not in formats


# ---- PDF and PowerPoint ----------------------------------------------------------------------------

def test_pdf_says_the_rule_with_the_count_and_has_the_methods_heading(monkeypatch):
    from reportlab.platypus import paragraph
    from justdata.apps.lendsight.pdf_report import generate_lendsight_pdf
    printed = []
    wrap = paragraph.Paragraph.wrap

    def record(self, *args):
        printed.append(self.getPlainText())
        return wrap(self, *args)
    monkeypatch.setattr(paragraph.Paragraph, 'wrap', record)
    rows = rd.year_rows(_df(), YEARS)
    info = dict(rd.disclosure(rows), latest_text=rd.latest_year_sentence(rows))
    demo = [{'Metric': 'Total Loans', '2023': '1,000', '2024': '1,000', 'Population Share (%)': '', 'Change Over Time (2023-2024)': '0.0%'},
            {'Metric': 'White', '2023': '62.2%', '2024': '62.2%', 'Population Share (%)': '60.0%', 'Change Over Time (2023-2024)': '0.0pp'}]
    pdf = generate_lendsight_pdf({'demographic_overview': demo, 'race_disclosure': info},
                                 {'counties': ['Loving County, Texas'], 'years': YEARS}, {})
    assert pdf.getvalue().startswith(b'%PDF')
    text = '\n'.join(printed)
    assert info['text'] in text
    assert 'Race and Ethnicity Data' in printed or rd.METHODS_HEADING in printed
    for paragraph_text in rd.METHODS_PARAGRAPHS:
        assert paragraph_text in text


def test_powerpoint_race_slide_notes_carry_the_count():
    from justdata.apps.lendsight.pptx_slides import _Builder
    rows = rd.year_rows(_df(), YEARS)
    builder = _Builder.__new__(_Builder)
    builder.rd = {'race_disclosure': rd.disclosure(rows)}

    class Ctx:
        last = 2024
    builder.ctx = Ctx()
    assert builder.race_note() == rd.disclosure_sentence(1000, 965, 'loans', 'in 2024')
    builder.rd = {}
    assert builder.race_note() == rd.RULE + ' ' + rd.NO_FIGURE


# ---- Web: where the page reads the sentence ---------------------------------------------------------

def test_lendsight_web_report_stores_and_shows_the_sentence():
    from justdata.apps.lendsight.report_builder.coordinator import build_mortgage_report
    js = _text('justdata', 'shared', 'web', 'static', 'js', 'lendsight', 'ls_report.js')
    assert "raceText(data)" in js and "raceText(data, true)" in js and 'race_disclosure' in js
    source = _text('justdata', 'apps', 'lendsight', 'report_builder', 'coordinator.py')
    assert "report_data['race_disclosure']" in source and 'race_latest_sentence' in source
    assert build_mortgage_report is not None


def test_dataexplorer_area_tables_carry_the_sentence_for_race_tables_only():
    src = _text('justdata', 'apps', 'dataexplorer', 'static', 'js', 'de_area_tables.js')
    assert 'raceText || RACE_RULE' in src and "race: true" in src
    assert "(p.race_disclosure || {}).text" in src
    lender = _text('justdata', 'apps', 'dataexplorer', 'static', 'js', 'de_lender_tables.js')
    assert "(data.race_disclosure || {}).text" in lender


def test_area_report_data_holds_the_sentence_and_every_group_table():
    """Section 2 per loan purpose: the page table hides groups under 1% of loans, the stored all-groups table
    does not, and race_disclosure carries the count from the same rows."""
    from justdata.apps.dataexplorer.report_builder.sections.section2 import build_section2_tables
    df = _df()
    df['lender_name'] = 'FIRST BANK'
    df['loan_purpose'] = '1'
    tables = build_section2_tables(df, YEARS, ['all'])['all']
    page = list(tables['loans_by_race_ethnicity']['Metric'])
    full = list(tables['loans_by_race_ethnicity_all']['Metric'])
    assert 'Multi-Racial' not in page and 'Multi-Racial' in full
    assert sorted(m for m in full if m != 'Total Loans') == sorted(label for _, label, _ in rd.GROUPS)
    note = tables['race_disclosure']
    assert note['text'] == rd.disclosure_sentence(2000, 1930)
    assert [r['loans_without_race_data'] for r in note['rows']] == [35, 35]


def test_lender_tables_hide_small_groups_on_the_page_but_the_all_groups_table_keeps_them():
    from justdata.apps.dataexplorer.report_builder.sections.lender_race_ethnicity import create_lender_race_ethnicity_table
    page = create_lender_race_ethnicity_table(_df(), YEARS)
    full = create_lender_race_ethnicity_table(_df(), YEARS, all_groups=True)
    small = [c for c in full.columns if c.startswith(('Native American', 'Hawaiian', 'Multi-Racial'))]
    assert len(small) == 3 and not [c for c in page.columns if c in small]


def test_lender_report_stores_subject_and_peer_counts():
    from justdata.apps.dataexplorer import lender_report_builder as lrb
    src = _text('justdata', 'apps', 'dataexplorer', 'lender_report_builder.py')
    assert "'race_disclosure': race_note" in src and "race_note['peer_rows']" in src
    assert lrb.race_disclosure is rd.disclosure


# ---- DataExplorer Excel (JavaScript) -----------------------------------------------------------------

JS = DE / 'static' / 'js'


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, timeout=30, cwd=str(JS))
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_excel_block_rows_are_real_numbers_for_area_and_lender():
    info = json.dumps(dict(rd.disclosure(rd.year_rows(_df(), YEARS)), peer_rows=rd.year_rows(_df(with_data=900), YEARS)))
    out = _node("""
      var RD = require('./de_race_disclosure.js'); var info = %s;
      var area = RD.block(info, function (s) { return s; });
      var lender = RD.block(info, function (s) { return s; }, [['Lender', info.rows], ['Peers', info.peer_rows]]);
      var num = function (c) { return c && c.t === 'n' ? [c.v, c.z] : c; };
      console.log(JSON.stringify({ area: area.map(function (r) { return r.map(num); }), lender: lender.map(function (r) { return r.map(num); }) }));
    """ % info)
    area, lender = out['area'], out['lender']
    assert area[0] == ['Year', 'Total loans', 'Loans with race and ethnicity data', 'Loans without race and ethnicity data',
                       'Percent of all loans without race and ethnicity data (%)']
    assert area[1] == [2023, [1000, '#,##0'], [965, '#,##0'], [35, '#,##0'], [3.5, '0.0"%"']]
    assert area[3] == ['All years', [2000, '#,##0'], [1930, '#,##0'], [70, '#,##0'], [3.5, '0.0"%"']]
    assert area[-1] == ['Loans without race and ethnicity data. ' + rd.disclosure_sentence(2000, 1930)]
    assert lender[0][0] == 'Group' and lender[1][0] == 'Lender' and lender[4][0] == 'Peers'
    assert lender[4][4] == [100, '#,##0'] and lender[4][5] == [10.0, '0.0"%"']


def test_excel_block_leaves_a_year_without_a_count_blank():
    rows = rd.year_rows(_df(with_data=0), YEARS)
    out = _node("""
      var RD = require('./de_race_disclosure.js'); var info = %s;
      console.log(JSON.stringify(RD.block(info, function (s) { return s; })));
    """ % json.dumps(rd.disclosure(rows)))
    assert out[1] == [2023, {'t': 'n', 'v': 1000, 'z': '#,##0'}, None, None, None]
    assert not any(isinstance(r[0], str) and r[0] == 'All years' for r in out if r)
    assert out[-1] == ['Loans without race and ethnicity data. ' + rd.RULE + ' ' + rd.NO_FIGURE]


def test_area_notes_say_the_web_hides_small_groups_and_the_workbook_has_every_group():
    out = _node("""
      global.window = global; require('./de_area_export.js');
      var E = window.DEAreaExport;
      var all = E.notesAoa({years: [2023, 2024], filters: {}}, 'Area', {}, 'Section 3 scope.',
        'The web report and PDF hide groups under 1% of loans. This workbook includes every group.');
      var none = E.notesAoa({years: [2023, 2024], filters: {}}, 'Area', {}, 'Section 3 scope.');
      console.log(JSON.stringify({ all: all.map(function (r) { return r.join(' | '); }), none: none.map(function (r) { return r.join(' | '); }) }));
    """)
    joined = '\n'.join(out['all'])
    assert 'Groups shown | ' + rd.EXCEL_HIDE_NOTE in joined
    assert 'Race and ethnicity data | ' + ' '.join(rd.METHODS_PARAGRAPHS) in joined
    assert 'Groups under 1% of loans are not shown' not in joined
    assert not any(r.startswith('Groups shown') for r in out['none'])


def test_area_race_table_caption_starts_with_the_sentence_and_other_tables_do_not():
    sentence = rd.disclosure_sentence(18600, 16406)
    out = _node("""
      global.window = global; window.AppReport = { esc: function (x) { return String(x); }, charts: {} };
      require('./de_area_tables.js');
      var T = window.DEAreaTables, U = require('./de_units.js');
      var rows = [{ Metric: 'Total Loans', '2024': '1,000' }, { Metric: 'White', '2024': '60.0%', 'Population Share (%)': '50.0%' }];
      var def = function (k) { return { key: k, title: 'T', pop: 'Population share', note: 'Note.', race: k === 'loans_by_race_ethnicity' }; };
      var bases = { 2024: 1000 };
      console.log(JSON.stringify({
        race: T.s2Table(def('loans_by_race_ethnicity'), rows, [2024], bases, false, 1, null, SENTENCE),
        raceNone: T.s2Table(def('loans_by_race_ethnicity'), rows, [2024], bases, false, 1, null, undefined),
        income: T.s2Table(def('loans_by_borrower_income'), rows, [2024], bases, false, 2, null, SENTENCE)
      }));
    """.replace('SENTENCE', json.dumps(sentence)))
    assert '<p class="app-caption">' + sentence + ' <strong>Source:</strong>' in out['race']
    assert '<p class="app-caption">' + rd.RULE + ' ' + rd.NO_FIGURE + ' <strong>Source:</strong>' in out['raceNone']
    assert sentence not in out['income']
