"""DataExplorer Excel downloads cover the latest 5 HMDA years; the pages keep the latest 3
(Jay, 2026-12-08). See justdata/apps/dataexplorer/excel_years.py.

The page payload keeps 3 years, the export payload has 5 years for the same peer group and
the same page-year figures, and the Excel builders write 5 year columns.
"""
import json
import random
import re
from pathlib import Path

import pytest

from justdata.apps.dataexplorer import excel_years as xy
from justdata.apps.dataexplorer import lender_report_builder as lrb
from tests.apps.dataexplorer.test_pushdown import AVG_COLUMNS, COUNT_COLUMNS, GEOIDS, _same, fake_cbsa  # noqa: F401
from tests.apps.dataexplorer.test_deck_fixes_dec8 import XLSX_STUB, _node

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
PAGE = [2023, 2024, 2025]
FIVE = [2021, 2022, 2023, 2024, 2025]


def _rows(seed, n, lei='SUBJECT', name='Subject Bank'):
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        total = rng.randint(1, 40)
        row = {'lei': lei, 'lender_name': name, 'lender_type': 'Bank or Affiliate', 'year': rng.choice(FIVE),
               'county_code': '01001', 'county_state': 'A County, AL', 'geoid5': rng.choice(GEOIDS[:3]),
               'tract_code': f'01001{i % 40:06d}', 'tract_minority_population_percent': float(rng.choice([5, 25, 45, 60, 90])),
               'tract_to_msa_income_percentage': float(rng.choice([40, 70, 100, 150])),
               'loan_purpose': rng.choice(['1', '31', '32', '2', '4']),
               'total_originations': total, 'total_loan_amount': rng.randint(10000, 900000)}
        for c in COUNT_COLUMNS:
            row[c] = rng.randint(0, total)
        for c in AVG_COLUMNS:
            row[c] = rng.uniform(1000, 500000)
        rows.append(row)
    return rows


# ---- years -------------------------------------------------------------------------------

def test_export_years_are_the_latest_five_plus_the_page_years():
    assert xy.export_years_for(PAGE) == FIVE
    assert xy.export_years_for([2019, 2020]) == [2019, 2020] + FIVE
    rows = [{'year': y} for y in FIVE] + [{'year': '2024'}, {'year': None}]
    assert [r['year'] for r in xy.rows_for_years(rows, PAGE)] == [2023, 2024, 2025, '2024']


def test_report_revision_bumped_for_the_extra_years():
    from justdata.shared.utils.analysis_cache import REPORT_REVISIONS
    assert REPORT_REVISIONS['dataexplorer'] >= 4


# ---- Lender Report -------------------------------------------------------------------------

def _lender(subject, peers, years, **kw):
    return lrb.build_lender_report(
        subject_hmda_data=subject, peer_hmda_data=peers, lender_info={'name': 'Subject Bank', 'lei': 'SUBJECT'},
        years=years, census_data={}, historical_census_data={}, hud_data={}, progress_tracker=None,
        action_taken=['1'], all_metros_data=subject, geography_scope=None, **kw)


def test_lender_page_keeps_three_years_and_export_has_five_for_the_same_peers(fake_cbsa):
    subject, peers = _rows(1, 1500), _rows(2, 3000, lei='PEER', name='Peer Bank')
    page = _lender(xy.rows_for_years(subject, PAGE), xy.rows_for_years(peers, PAGE), PAGE)
    excel = _lender(subject, peers, FIVE, window=5, geography_tables=False)
    assert page['years'] == PAGE and page['section2']['years'] == PAGE
    assert excel['section2']['years'] == FIVE
    assert [r['year'] for r in excel['loan_purpose_over_time']] == FIVE
    assert excel['top_metros'] == [] and page['top_metros']
    for purpose, tables in page['section2']['by_purpose'].items():
        for name, rows in tables.items():
            if not isinstance(rows, list):
                continue   # race_disclosure holds counts of loans with no race data, not a table of rows
            xrows = {r['Metric']: r for r in excel['section2']['by_purpose'][purpose][name]}
            for r in rows:
                assert any(k.startswith('2021_') for k in xrows[r['Metric']]), (purpose, name)
                for k, v in r.items():
                    if k[:4] in ('2023', '2024', '2025'):
                        _same(v, xrows[r['Metric']][k], f'{purpose}.{name}.{r["Metric"]}.{k}')


def test_lender_peers_are_chosen_on_all_five_years():
    src = (DE / 'lender_analysis' / 'core.py').read_text(encoding='utf-8')
    volume = src[src.index("label='peer selection volumes'") - 400:src.index("label='peer selection volumes'")]
    assert 'years=export_years' in volume and 'validated_years' not in volume
    for label in ('all metros', 'subject lender'):
        call = src[src.index(f"label='{label}'") - 300:src.index(f"label='{label}'")]
        assert 'years=export_years' in call, label
    call = src[src.index("label=label)") - 300:src.index("label=label)")]   # the peer queries: each peer set reads the years it was chosen for
    assert "years=group['years']" in call
    assert src.count('rows_for_years(') >= 3


# ---- Area Report ---------------------------------------------------------------------------

@pytest.fixture
def area_offline(monkeypatch):
    from justdata.apps.dataexplorer import cache_utils
    from justdata.apps.dataexplorer.report_builder import coordinator
    from justdata.apps.lendsight import report_builder as lsrb
    from justdata.apps.lendsight.report_builder.sections import income_tracts, minority_tracts
    monkeypatch.setattr(coordinator, 'fetch_acs_housing_data', lambda *a, **k: {})
    monkeypatch.setattr(cache_utils, 'load_hud_data', lambda g: {g[0]: {'total_persons': 10}})
    pops = lambda df, *a, **k: {f'01001{i:06d}': {'total_population': 100.0 + i, 'minority_percentage': 10.0} for i in range(40)}
    for mod in (lsrb, income_tracts, minority_tracts):
        monkeypatch.setattr(mod, 'get_tract_population_data_for_counties', pops)


def _plain(o):
    import pandas as pd
    if isinstance(o, pd.DataFrame):
        return o.to_dict('records')
    if isinstance(o, dict):
        return {k: _plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_plain(v) for v in o]
    return o


def _area(rows, years, export_years=None):
    from justdata.apps.dataexplorer.report_builder import build_area_report
    return _plain(build_area_report(hmda_data=[dict(r) for r in rows], geoids=['01001'], years=years, census_data={},
                             historical_census_data={}, action_taken=['1'], export_years=export_years))


def test_area_page_unchanged_and_export_has_five_years(area_offline):
    rows = _rows(3, 2500) + _rows(4, 2500, lei='OTHER', name='Other Lender')
    before = _area(xy.rows_for_years(rows, PAGE), PAGE)
    after = _area(rows, PAGE, export_years=FIVE)
    excel = after.pop(xy.EXCEL_KEY)
    # The page is what it was with only the page rows, except Section 2: its tables now show every year the
    # download holds (Jay, 2026-12-13), with the same figures for the page years.
    before_s2, after_s2 = before.pop('section2'), after.pop('section2')
    _same(before, after)
    after['section2'] = after_s2
    assert before_s2['years'] == PAGE and after['section2']['years'] == FIVE
    for purpose, tables in before_s2['by_purpose'].items():
        for name, rows in tables.items():
            if isinstance(rows, list):
                longer = {r['Metric']: r for r in after_s2['by_purpose'][purpose][name]}
                for r in rows:
                    for k in ('2023', '2024', '2025', 'Population Share (%)'):
                        if k in r:
                            _same(r[k], longer[r['Metric']][k], f'{purpose}.{name}.{r["Metric"]}.{k}')
    assert excel['years'] == FIVE and excel['page_years'] == PAGE and excel['section2']['years'] == FIVE
    assert [r['year'] for r in excel['loan_purpose_over_time']] == FIVE
    assert [r['year'] for r in excel['section4']['hhi_by_year_purpose']] == FIVE
    for purpose, tables in after['section2']['by_purpose'].items():
        for name, frame in tables.items():
            if not isinstance(frame, list):
                continue   # race_disclosure holds counts of loans with no race data, not a table of rows
            page_rows = frame
            xrows = {r['Metric']: r for r in excel['section2']['by_purpose'][purpose][name]}
            # Same rows and quartile labels (the race table orders its groups by share over its own years)
            assert sorted(r['Metric'] for r in page_rows) == sorted(xrows), (purpose, name)
            for r in page_rows:
                assert '2021' in xrows[r['Metric']]
                for k in ('2023', '2024', '2025', 'Population Share (%)'):
                    if k in r:
                        _same(r[k], xrows[r['Metric']][k], f'{purpose}.{name}.{r["Metric"]}.{k}')


def test_page_data_never_embeds_the_excel_years():
    from justdata.apps.dataexplorer.blueprint import _excel_report_data, _page_report_data
    result = {'report_data': {'years': PAGE, 'section2': {'years': PAGE}, 'section3_all_lenders': {'x': 1},
                              'excel_years': {'years': FIVE, 'page_years': PAGE, 'section2': {'years': FIVE},
                                              'loan_purpose_over_time': [{'year': 2021}]}}}
    page = _page_report_data(result)
    assert 'excel_years' not in page and 'section3_all_lenders' not in page and page['years'] == PAGE
    excel = _excel_report_data(result)
    assert excel['years'] == FIVE and excel['section2']['years'] == FIVE and excel['page_years'] == PAGE
    assert _excel_report_data({'report_data': {'years': PAGE}})['years'] == PAGE   # older stored report


# ---- Excel builders ------------------------------------------------------------------------

AREA5 = r"""
  var rows = function (ys) { var a = {Metric: 'Total Loans'}, b = {Metric: 'White', 'Population Share (%)': '70.0'};
    ys.forEach(function (y) { a[y] = '40'; b[y] = '50.0'; }); return [a, b]; };
  var purp = function (ys) { return {loans_by_race_ethnicity: rows(ys), loans_by_borrower_income: rows(ys), loans_by_neighborhood_income: rows(ys),
    loans_by_neighborhood_demographics: rows(ys), loans_by_loan_costs: rows(ys)}; };
  var Y3 = ['2023', '2024', '2025'], Y5 = ['2021', '2022', '2023', '2024', '2025'];
  var byYear = function (ys) { return ys.map(function (y) { return {year: +y, 'Home Purchase': 5, Refinance: 3, 'Home Equity': 1}; }); };
  var rd = {data_type: 'originations', loan_purpose_over_time: byYear(Y3), loan_amount_purpose_over_time: byYear(Y3),
    section2: {years: [2023, 2024, 2025], by_purpose: {all: purp(Y3)}}, section3: {by_purpose: {}},
    section4: {hhi_by_year_purpose: byYear(Y3)}};
  var excel = {years: [2021, 2022, 2023, 2024, 2025], page_years: [2023, 2024, 2025], loan_purpose_over_time: byYear(Y5),
    loan_amount_purpose_over_time: byYear(Y5), section2: {years: [2021, 2022, 2023, 2024, 2025], by_purpose: {all: purp(Y5)}},
    section4: {hhi_by_year_purpose: byYear(Y5)}};
"""


def _area_book(with_excel):
    script = r"""
      global.window = global; window.AppReport = {esc: function (x) { return String(x); }, charts: {}};
      require('./de_area_tables.js'); require('./de_area_export.js');
      """ + XLSX_STUB + AREA5 + r"""
      var md = {years: [2023, 2024, 2025], county_names: ['A County, X'], filters: {actionTaken: 'origination', loanPurpose: ['home-purchase']}};
      window.DEAreaExport.build(rd, md, {}, 'Test', null, WITH ? excel : null);
      console.log(JSON.stringify(book.sheets.map(function (s) { return {name: s.name, aoa: s.aoa}; })));
    """.replace('WITH', json.dumps(with_excel))
    return {s['name']: s['aoa'] for s in _node(script)}


def test_area_workbook_writes_five_year_columns_and_says_so():
    book = _area_book(True)
    race = [n for n in book if n.startswith('S2 ') and n.endswith(' Race')][0]
    assert [h for h in book[race][0] if re.match(r'^\d{4}$', str(h))] == ['2021', '2022', '2023', '2024', '2025']
    assert [r[0] for r in book['S1 Loan Purpose'][1:]] == FIVE
    assert [r[0] for r in book['S4 HHI'][1:]] == FIVE
    notes = json.dumps(book['Notes & Methods'])
    assert 'This workbook covers 2021 to 2025. The web page shows the latest 3 years, 2023 to 2025.' in notes
    assert 'including values of zero' in notes and 'fewer than 1,000' not in notes
    added = json.dumps([r for r in book['Notes & Methods'] if r and r[0] in ('Web page years', 'Workbook years', 'Loan costs by year')])
    assert added.count('"') > 6 and not re.search('[—;]', added)
    three = _area_book(False)                      # an older stored report: the page years only
    race3 = [n for n in three if n.startswith('S2 ') and n.endswith(' Race')][0]
    assert [h for h in three[race3][0] if re.match(r'^\d{4}$', str(h))] == ['2023', '2024', '2025']
    assert 'Web page years' not in json.dumps(three['Notes & Methods'])


def test_lender_workbook_writes_five_year_columns_and_names_the_peer_rule():
    script = r"""
      global.window = global; window.AppReport = {esc: String};
      var L = require('./de_lender_export.js');
      """ + XLSX_STUB + r"""
      var row = function (m) { var r = {Metric: m}; ['2021', '2022', '2023', '2024', '2025'].forEach(function (y) { r[y + '_Subject'] = '12'; r[y + '_Peer'] = '34'; r[y + '_Diff'] = '+1.0pp'; }); return r; };
      var t = {loans_by_race_ethnicity: [row('Total Loans')], loans_by_borrower_income: [row('Total Loans')], loans_by_neighborhood_income: [row('Total Loans')],
        loans_by_neighborhood_demographics: [row('Total Loans')], loans_by_loan_costs: [row('Interest Rate')]};
      global.document = {getElementById: function () { return {hidden: false, classList: {toggle: function () {}}}; }};
      global.fetch = function () { return Promise.resolve({ok: true, json: function () { return Promise.resolve({success: true,
        report_data: {years: [2021, 2022, 2023, 2024, 2025], page_years: [2023, 2024, 2025], data_type: 'originations', section2: {by_purpose: {all: t}},
          loan_purpose_over_time: [2021, 2022, 2023, 2024, 2025].map(function (y) { return {year: y, 'Home Purchase': 1, Refinance: 1, 'Home Equity': 1}; }),
          loan_amount_purpose_over_time: []}, all_metros_data: [], peer_data: []}); }}); };
      L.exportExcel({years: [2023, 2024, 2025]}, {lender: {lei: 'X'.repeat(20), name: 'Test'}, hmda_filters: {loan_purpose: ['purchase']}, years: [2023, 2024, 2025]}, 'job');
      setTimeout(function () { console.log(JSON.stringify(book.sheets.map(function (s) { return {name: s.name, aoa: s.aoa}; }))); }, 50);
    """
    book = {s['name']: s['aoa'] for s in _node(script)}
    race = [n for n in book if n.startswith('S2-') and n.endswith('-Race')][0]
    assert book[race][0][0] == 'Metric'
    assert sorted({h[:4] for h in book[race][0] if re.match(r'^\d{4} ', str(h))}) == ['2021', '2022', '2023', '2024', '2025']
    notes = json.dumps(book['Notes & Methodology'])
    assert 'This workbook covers 2021 to 2025. The web page shows the latest 3 years, 2023 to 2025.' in notes
    assert 'the earlier years in this workbook add columns for that same peer group' in notes


def test_lendsight_minority_table_unchanged_when_no_quartiles_are_given(monkeypatch):
    """LendSight never passes quartiles, so its table is computed exactly as before."""
    import pandas as pd
    from justdata.apps.lendsight.report_builder.sections import minority_tracts as mt
    monkeypatch.setattr(mt, 'get_tract_population_data_for_counties', lambda df, *a, **k: {})
    df = pd.DataFrame(_rows(5, 600))
    default = mt.create_minority_tracts_table(df.copy(), PAGE)
    explicit = mt.create_minority_tracts_table(df.copy(), PAGE, quartiles=mt.calculate_minority_quartiles(df))
    assert default.to_dict('records') == explicit.to_dict('records')
    other = mt.create_minority_tracts_table(df.copy(), PAGE, quartiles={'q25': 1.0, 'q50': 2.0, 'q75': 3.0})
    assert other['Metric'].tolist() != default['Metric'].tolist()


def test_export_files_within_size_limits():
    for name in ('de_area_export.js', 'de_lender_export.js'):
        assert len((DE / 'static' / 'js' / name).read_text(encoding='utf-8').splitlines()) <= 500
    for rel in ('report_builder/coordinator.py', 'report_builder/sections/section2.py', 'excel_years.py'):
        assert len((DE / rel).read_text(encoding='utf-8').splitlines()) <= 1000
