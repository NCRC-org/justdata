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
                      '25th percentile minority share (%)': 27.04, '50th percentile minority share (%)': 35.96,
                      '75th percentile minority share (%)': 51.21}   # exact, as the groups use them


def test_the_cutoffs_query_uses_the_same_cutoffs_as_the_groups():
    sql = pushdown.minority_cutoffs_sql('justdata-ncrc')
    assert pushdown.quartile_ctes() in sql            # the very CTEs that assign the groups
    assert 'SUBSTR(geoid, 1, 5) IN UNNEST(@geoids)' in sql and '@years' in sql
    assert '@loan_purpose' not in sql


def test_connecticut_counties_bring_in_their_other_coding_only():
    geo = pushdown.report_geoids_for_cutoffs(['37183', '09110'])
    assert geo == ['09003', '09013', '09110', '37183']
    assert pushdown.report_geoids_for_cutoffs(['37183']) == ['37183']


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
    assert 'Raleigh-Cary, NC' in text and '51.21' in text and '75th percentile minority share' in text
    assert 'FFIEC area 35614' in text


def test_the_label_metro_is_chosen_the_same_way_every_time():
    sql = pushdown.minority_cutoffs_sql('justdata-ncrc')
    assert 'ORDER BY n DESC, cbsa_code LIMIT 1' in sql and 'ANY_VALUE(c.cbsa)' not in sql
