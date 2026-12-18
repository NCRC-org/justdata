"""The minority share cutoffs behind the Lender Report's neighborhood demographics groups go in the Excel
download (Jay, 2026-12-17): in a mostly White area "high minority" can mean 30%, and readers should see it."""
import json

from justdata.apps.dataexplorer.excel_years import EXCEL_MERGE_KEYS
from justdata.apps.dataexplorer.lender_analysis import pushdown
from tests.apps.dataexplorer.test_deck_fixes_dec8 import LENDER_DATA, XLSX_STUB, _node

ROWS = [
    {'area': '39580', 'year': 2025, 'tracts': 298, 'q25': 27.04, 'q50': 35.96, 'q75': 51.21,
     'cbsa_name': 'Raleigh-Cary, NC', 'cbsa_code': '39580', 'state': 'North Carolina'},
    {'area': '35614', 'year': 2025, 'tracts': 2100, 'q25': 30.0, 'q50': 55.0, 'q75': 80.0,
     'cbsa_name': 'New York-Newark-Jersey City, NY-NJ', 'cbsa_code': '35620', 'state': 'New York'},
    {'area': '09-99999', 'year': 2025, 'tracts': 63, 'q25': 9.2, 'q50': 11.7, 'q75': 15.2,
     'cbsa_name': None, 'cbsa_code': None, 'state': 'Connecticut'},
]


def test_each_area_is_labeled_and_its_cutoffs_rounded():
    out = pushdown.minority_cutoff_rows(ROWS)
    assert [r['Area'] for r in out] == ['Raleigh-Cary, NC', "FFIEC area 35614, in today's New York-Newark-Jersey City, NY-NJ metro",
                                        'Connecticut nonmetropolitan area']
    assert out[0] == {'Area': 'Raleigh-Cary, NC', 'Area code': '39580', 'Year': 2025, 'Populated tracts': 298,
                      '25th percentile minority share (%)': 27, '50th percentile minority share (%)': 36,
                      '75th percentile minority share (%)': 51}   # whole percents (Jay)


def test_the_cutoffs_query_uses_the_same_cutoffs_as_the_groups():
    sql = pushdown.minority_cutoffs_sql('justdata-ncrc')
    assert pushdown.quartile_ctes() in sql            # the very CTEs that assign the groups
    assert 'SUBSTR(geoid, 1, 5) IN UNNEST(@geoids) OR geoid IN UNNEST(@connecticut_tracts)' in sql and '@years' in sql
    assert '@loan_purpose' not in sql


def test_connecticut_is_matched_tract_by_tract_in_both_codings():
    from justdata.shared.utils import ct_geography as ct
    counties, tracts = pushdown.report_geoids_for_cutoffs(['37183', '09110'])
    assert counties == ['37183']                                   # no whole Connecticut county
    assert set(tracts) == {t for t in ct.tracts_in('09110') if t.isdigit() and len(t) == 11}
    assert {t[:5] for t in tracts} >= {'09110', '09003'}           # the region's tracts in both codings
    old_counties, old_tracts = pushdown.report_geoids_for_cutoffs(['09003'])
    assert old_counties == [] and {t[:5] for t in old_tracts} & {'09110', '09140', '09160'}   # an old county gains its regions
    assert pushdown.report_geoids_for_cutoffs(['37183']) == (['37183'], [])


def test_the_download_carries_the_cutoffs():
    assert 'minority_cutoffs' in EXCEL_MERGE_KEYS


def test_the_excel_file_has_a_minority_cutoffs_sheet():
    rows = pushdown.minority_cutoff_rows(ROWS)
    script = (r"""
      global.window = global; window.AppReport = {esc: String};
      var L = require('./de_lender_export.js');
      """ + XLSX_STUB + LENDER_DATA + r"""
      global.document = {getElementById: function () { return {hidden: false, classList: {toggle: function () {}}}; }};
      global.fetch = function () { return Promise.resolve({ok: true, json: function () {
        return Promise.resolve({success: true, report_data: {years: [2024, 2025], data_type: 'originations', section2: {by_purpose: {purchase: tbls()}},
          loan_purpose_over_time: [{year: 2025, 'Home Purchase': 5}], loan_amount_purpose_over_time: [], minority_cutoffs: CUTS},
          all_metros_data: [], peer_data: []}); }}); };
      L.exportExcel({years: [2024, 2025], data_type: 'originations'}, {lender: {lei: 'X'.repeat(20), name: 'Test'}, hmda_filters: {loan_purpose: ['purchase']}, years: [2024, 2025]}, 'job');
      setTimeout(function () { console.log(JSON.stringify(book.sheets.map(function (s) { return {name: s.name, text: JSON.stringify(s.aoa)}; }))); }, 50);
    """).replace('CUTS', json.dumps(rows))
    sheets = {s['name']: s['text'] for s in _node(script)}
    assert 'S2-Minority Cutoffs' in sheets
    text = sheets['S2-Minority Cutoffs']
    assert 'Raleigh-Cary, NC' in text and '51' in text and '51.2' not in text and '75th percentile minority share' in text
    assert 'nearest whole percent' in ' '.join(sheets.values())
    assert 'FFIEC area 35614' in text


def test_the_label_metro_is_chosen_the_same_way_every_time():
    sql = pushdown.minority_cutoffs_sql('justdata-ncrc')
    assert 'ORDER BY n DESC, cbsa_code LIMIT 1' in sql and 'ANY_VALUE(c.cbsa)' not in sql



def _cut(area, code, tracts, q):
    return {'Area': area, 'Area code': code, 'Year': 2025, 'Populated tracts': tracts,
            '25th percentile minority share (%)': q[0], '50th percentile minority share (%)': q[1],
            '75th percentile minority share (%)': q[2]}


def test_the_page_note_gives_the_actual_cutoffs_largest_areas_first():
    rows = [_cut('Richmond, VA', '40060', 330, (18, 35, 58)), _cut('Virginia nonmetropolitan area', '51-99999', 400, (8, 16, 30))]
    note = pushdown.minority_cutoff_note(rows, 2025)
    assert note.startswith("In 2025, by minority share of a tract's population: Virginia nonmetropolitan area: low up to about 8%")
    assert 'Richmond, VA: low up to about 18%, moderate up to about 35%, middle up to about 58%, high above about 58%.' in note
    assert note.endswith('The other years are in the Excel download.')
    assert pushdown.minority_cutoff_note(rows, 2024) == ''


def test_past_three_areas_the_note_points_to_the_excel_file():
    rows = [_cut(f'Area {i}', str(i), 100 - i, (10, 20, 30)) for i in range(5)]
    note = pushdown.minority_cutoff_note(rows, 2025)
    assert note.count('low up to about') == 3 and 'Area 3' not in note
    assert 'The 2 other areas and the other years are in the Excel download.' in note


def test_the_note_is_shown_under_table_4_only_and_escaped():
    """Renders the tables in node as the page does: the note sits in Table 4's caption, escaped, and in no other
    table's; a report without a note (stored before, or the cutoffs query failed) renders as before."""
    script = r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x).replace(/&/g, '&amp;').replace(/</g, '&lt;'); }};
      require('./de_lender_tables.js');
      var T = window.DELenderTables;
      var rows = [{Metric: 'Total Loans', '2025_Subject': '10', '2025_Peer': '90', '2025_Diff': '-'},
                  {Metric: 'Low Minority (25th percentile or below in its area) (%)', '2025_Subject': '50.0%', '2025_Peer': '40.0%', '2025_Diff': '+10.0pp'}];
      var note = "In 2025, by minority share of a tract's population: A&B <x>: low up to about 8%.";
      console.log(JSON.stringify({
        demo: T.tableHtml({key: 'loans_by_neighborhood_demographics', title: 'Loans by neighborhood demographics'}, rows, 3, [2025], {}, '', '', note),
        income: T.tableHtml({key: 'loans_by_neighborhood_income', title: 'Loans by neighborhood income'}, rows, 2, [2025], {}, '', '', note),
        none: T.tableHtml({key: 'loans_by_neighborhood_demographics', title: 'Loans by neighborhood demographics'}, rows, 3, [2025], {}, '', '')}));
    """
    out = _node(script)
    assert 'A&amp;B &lt;x>: low up to about 8%' in out['demo'] and '<x>' not in out['demo']
    assert 'low up to about' not in out['income']
    assert 'low up to about' not in out['none'] and 'Table 4' in out['none']


def test_the_note_leads_with_the_areas_where_the_lender_lends_most():
    rows = [_cut('Los Angeles', '31084', 2900, (54, 83, 95)), _cut('Raleigh-Cary, NC', '39580', 298, (27, 36, 51))]
    raw = [{'area': '31084', 'year': 2025, 'counties': ['06037']}, {'area': '39580', 'year': 2025, 'counties': ['37183', '37101']}]
    loans = pushdown.loans_by_area(raw, [{'geoid5': '37183', 'year': 2025, 'total_originations': 400},
                                          {'geoid5': '37101', 'year': 2025, 'total_originations': 50},
                                          {'geoid5': '06037', 'year': 2025, 'total_originations': 3},
                                          {'geoid5': '37183', 'year': 2024, 'total_originations': 999}], 2025)
    assert loans == {'31084': 3, '39580': 450}
    note = pushdown.minority_cutoff_note(rows, 2025, loans)
    assert note.index('Raleigh-Cary, NC') < note.index('Los Angeles')


def test_the_data_download_has_a_cutoffs_file():
    import io, zipfile
    import pandas as pd
    from justdata.apps.dataexplorer import data_export as dx
    frame = dx.cutoffs_frame({'minority_cutoffs': pushdown.minority_cutoff_rows(ROWS)})
    assert list(frame.columns) == dx.CUTOFF_COLUMNS and len(frame) == 3
    assert frame.iloc[0]['area_code'] == '39580' and int(frame.iloc[0]['p75_minority_share']) == 51
    names = {r['file'] for r in dx.dictionary_rows('loans', 'lender')}
    assert 'minority_cutoffs.csv / minority_cutoffs.dta' in names
    assert dx.cutoffs_frame({}).empty      # reports stored before the cutoffs existed


def test_the_excel_cutoffs_sheet_starts_with_the_area():
    order = _node(r"""
      var U = require('./de_units.js');
      console.log(JSON.stringify(U.headerOrder(['Year', '25th percentile minority share (%)', 'Area', 'Area code', 'Populated tracts'])));
    """)
    assert order[:4] == ['Area', 'Area code', 'Year', 'Populated tracts']



def test_the_cutoffs_files_keep_whole_numbers_and_read_back_in_stata():
    import io
    import pandas as pd
    from justdata.apps.dataexplorer import data_export as dx
    frame = dx.cutoffs_frame({'minority_cutoffs': pushdown.minority_cutoff_rows(ROWS)})
    text = dx.csv_bytes(frame).decode('utf-8')
    assert '\n"Raleigh-Cary, NC",39580,2025,298,27,36,51\n' in text and '.0' not in text
    back = pd.read_stata(io.BytesIO(dx.stata_bytes(frame, {})))
    assert str(back['populated_tracts'].dtype).startswith('int') and str(back['p75_minority_share'].dtype).startswith('int')
    assert list(back['area_code']) == ['39580', '35614', '09-99999']


def test_an_older_report_without_cutoffs_does_not_describe_the_file():
    from justdata.apps.dataexplorer import data_export as dx
    import inspect
    src = inspect.getsource(dx.build_zip) + inspect.getsource(dx.readme_text)
    assert "ex['dictionary']['file'].str.startswith('minority_cutoffs')" in src
    assert "if 'minority_cutoffs.csv' in files" in src
