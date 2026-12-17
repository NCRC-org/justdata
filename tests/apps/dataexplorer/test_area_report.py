"""The rebuilt DataExplorer Area Report (area_report.html) and the area calculation fixes."""
import json
import math
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
JS = DE / 'static' / 'js'


def _result():
    report_data = {
        'data_type': 'originations',
        'loan_purpose_over_time': [{'year': 2025, 'Home Purchase': 10, 'Refinance': 5, 'Home Equity': 2}],
        'loan_amount_purpose_over_time': [{'year': 2025, 'Home Purchase': 1e6, 'Refinance': 5e5, 'Home Equity': 2e5}],
        'housing_costs': [], 'owner_occupancy': [], 'housing_units': [],
        'section2': {'years': [2023, 2024, 2025], 'by_purpose': {'purchase': {
            'loans_by_race_ethnicity': [{'Metric': 'Total Loans', '2023': '20', '2024': '40', '2025': '50'}],
        }}},
        'section3': {'years': [2023, 2024, 2025], 'by_purpose': {}},
        'section4': {'hhi_by_year_purpose': [{'year': 2025, 'Home Purchase': 900.0, 'Refinance': None, 'Home Equity': None}]},
    }
    metadata = {'counties': ['42029', '42045'], 'county_names': ['Chester County, Pennsylvania', 'Delaware County <b>'],
                'years': [2023, 2024, 2025], 'cbsa': '37980', 'cbsa_name': 'Philadelphia-Camden-Wilmington, PA-NJ-DE-MD',
                'cbsa_total_counties': 11, 'filters': {}, 'job_id': 'abc'}
    return {'success': True, 'report_data': report_data, 'metadata': metadata, 'historical_census_data': {}}


@pytest.fixture
def app():
    from justdata.main.app import create_app
    a = create_app()
    a.config['TESTING'] = True
    return a


def test_area_report_renders_on_shared_framework(app):
    from flask import render_template
    from justdata.shared.web.app_page import find_app
    r = _result()
    group_label, entry = find_app('dataexplorer')
    with app.test_request_context('/dataexplorer/report/abc'):
        html = render_template('area_report.html', report_data=r['report_data'], metadata=r['metadata'],
                               historical_census_data={}, job_id='abc', app=entry, group_label=group_label,
                               data_vintage='HMDA 2023 to 2025', help_url=None)
    assert 'class="app-header"' in html
    assert 'css/tokens.css' in html and 'js/app_report.js' in html and 'css/de_report.css' in html
    for marker in ('de_area_report.js', 'de_area_tables.js', 'de_area_export.js', 'id="deSection1"', 'id="deSection2"',
                   'id="deSection3"', 'id="deSection4"', 'id="deMethods"', 'Small numbers'):
        assert marker in html
    payload = html.split('reportData: ', 1)[1].split(',\n', 1)[0]
    assert json.loads(payload)['section2']['years'] == [2023, 2024, 2025]
    # Old page markers are gone from the new page
    assert 'exportToExcel' not in html


def _get(app, monkeypatch, url):
    """GET a report page as admin 'test', with report 'abc' stored in a fake shared job store."""
    from justdata.apps.dataexplorer import job_service, job_store
    store = job_store.InMemoryJobStore()
    service = job_service.JobService(store)
    rec = service.new_record('test', 'admin', 'area', {'geography': {'counties': ['01001']}}, job_id='abc')
    chunks, meta = job_service.pack_result(_result())
    expires = service.now() + job_service.timedelta(days=90)
    store.put_result('abc', rec['run_token'], chunks, expires)
    rec.update({'status': job_store.DONE,
                'result': dict(meta, expires_at=expires, stored_at=service.now(), token=rec['run_token'])})
    store.create(rec)
    job_store.set_job_store(store)
    monkeypatch.setattr(job_service, '_service', service)
    client = app.test_client()
    with client.session_transaction() as s:
        s['firebase_user'] = {'uid': 'test', 'email': 'test@example.org', 'email_verified': True}
        s['user_type'] = 'admin'
    try:
        return client.get(url)
    finally:
        job_store.set_job_store(None)


def test_show_report_serves_area_page_and_ignores_legacy_flag(app, monkeypatch):
    new = _get(app, monkeypatch, '/dataexplorer/report/abc')
    assert new.status_code == 200
    body = new.get_data(as_text=True)
    assert 'de_area_report.js' in body and 'class="app-header"' in body
    old = _get(app, monkeypatch, '/dataexplorer/report/abc?legacy=1')
    assert old.status_code == 200
    assert old.status_code == 200 and 'de_area_report.js' in old.get_data(as_text=True)


def test_hhi_groups_refinance_and_home_equity_codes():
    from justdata.apps.dataexplorer.report_builder.coordinator import hhi_by_year_and_purpose
    df = pd.DataFrame([
        # Refinance: lender A only in code 31, lender B only in code 32, equal dollars
        {'year': 2025, 'loan_purpose': '31', 'lei': 'A', 'lender_name': 'A', 'total_loan_amount': 100.0},
        {'year': 2025, 'loan_purpose': '32', 'lei': 'B', 'lender_name': 'B', 'total_loan_amount': 100.0},
        # Home equity: lender C in code 2, lender D in code 4
        {'year': 2025, 'loan_purpose': '2', 'lei': 'C', 'lender_name': 'C', 'total_loan_amount': 50.0},
        {'year': 2025, 'loan_purpose': '4', 'lei': 'D', 'lender_name': 'D', 'total_loan_amount': 50.0},
        {'year': 2025, 'loan_purpose': '1', 'lei': 'A', 'lender_name': 'A', 'total_loan_amount': 10.0},
    ])
    row = hhi_by_year_and_purpose(df, [2025])[0]
    # Two lenders with 50% each: 50^2 + 50^2 = 5,000. Code by code, one code alone gave 10,000.
    assert round(row['Refinance']) == 5000
    assert round(row['Home Equity']) == 5000
    assert round(row['Home Purchase']) == 10000


def test_loan_costs_leave_out_loans_without_a_value():
    from justdata.apps.dataexplorer.report_builder.sections.loan_costs import create_loan_costs_table, create_lender_loan_costs_table
    rows = [
        {'year': 2025, 'lei': 'A' * 20, 'lender_name': 'A', 'total_originations': 2000, 'avg_property_value': 400000.0,
         'avg_loan_amount': 300000.0, 'avg_interest_rate': 6.0, 'avg_total_loan_costs': 5000.0, 'avg_origination_charges': 1000.0},
        # Same lender, rows that do not report a rate or property value
        {'year': 2025, 'lei': 'A' * 20, 'lender_name': 'A', 'total_originations': 2000, 'avg_property_value': float('nan'),
         'avg_loan_amount': 100000.0, 'avg_interest_rate': float('nan'), 'avg_total_loan_costs': float('nan'), 'avg_origination_charges': float('nan')},
    ]
    t = create_loan_costs_table(pd.DataFrame(rows), [2025]).set_index('Metric')['2025']
    assert t['Interest Rate'] == '6.00%'           # was 3.00%: NaN rows counted in the denominator
    assert t['Property Value'] == '$400,000'
    assert t['Loan Amount'] == '$200,000'           # every row reports a loan amount
    assert t['Downpayment/Equity'] == '$100,000'     # value minus amount on loans that report both
    lt = create_lender_loan_costs_table(pd.DataFrame(rows), 2025).iloc[0]
    assert lt['Interest Rate'] == '6.00%' and lt['Property Value'] == '$400,000' and lt['Downpayment/Equity'] == '$100,000'


def _lender_rows(lender_type, with_demo):
    base = {'lender_name': 'ROCKET', 'lender_type': lender_type, 'total_originations': 40,
            'loans_with_demographic_data': 40 if with_demo else 0,
            'hispanic_originations': 4 if with_demo else 0, 'black_originations': 4 if with_demo else 0,
            'white_originations': 30 if with_demo else 0, 'asian_originations': 2 if with_demo else 0,
            'native_american_originations': 0, 'hopi_originations': 0, 'multi_racial_originations': 0}
    other = dict(base, lender_name='BANK', lender_type='Bank or Affiliate', loans_with_demographic_data=40,
                 hispanic_originations=4, black_originations=4, white_originations=30, asian_originations=2)
    return pd.DataFrame([base, other])


def test_mortgage_companies_are_labeled_and_missing_race_is_na():
    from justdata.apps.dataexplorer.report_builder.sections.lender_race_ethnicity import create_lender_race_ethnicity_table
    t = create_lender_race_ethnicity_table(_lender_rows('Mortgage Company', with_demo=False), [2025]).set_index('Lender')
    assert t.loc['ROCKET', 'Lender Type'] == 'Mortgage Company'   # was 'Other'
    assert t.loc['ROCKET', 'White (%)'] == 'N/A'                   # was 0.0 with no race data
    assert t.loc['ROCKET', '_share_base'] == 0
    assert t.loc['BANK', 'White (%)'] == '75.0'


def test_section3_demographics_use_area_quartiles():
    from justdata.apps.dataexplorer.report_builder.sections.lender_neighborhood_demographics import (
        create_lender_neighborhood_demographics_table,
    )
    df = pd.DataFrame([{'lender_name': 'A', 'total_originations': 10, 'mmct_originations': 0,
                        'tract_minority_population_percent': p, 'tract_code': str(i).zfill(6)} for i, p in enumerate([5, 10, 15, 20])])
    t = create_lender_neighborhood_demographics_table(df, [2025], quartiles={'q25': 30.0, 'q50': 40.0, 'q75': 60.0})
    cols = list(t.columns)
    assert any(c.startswith('Low Minority (0-30.0%)') for c in cols)
    assert t.iloc[0][[c for c in cols if c.startswith('Low Minority')][0]] == '100.0'


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, timeout=30, cwd=str(JS))
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_page_helpers_geography_labels_and_small_numbers():
    out = _node(r"""
      global.window = global; window.AppReport = { esc: function (x) { return x; }, charts: {} };
      require('./de_area_tables.js'); require('./de_area_report.js');
      var T = window.DEAreaTables, A = window.DEAreaReport;
      console.log(JSON.stringify({
        some: A.geoLine({counties: ['1', '2', '3', '4'], cbsa_name: 'Philadelphia-Camden-Wilmington, PA-NJ-DE-MD', cbsa_total_counties: 11}),
        all: A.geoLine({counties: ['1', '2'], cbsa_name: 'Test Metro', cbsa_total_counties: 2}),
        unknown: A.geoLine({counties: ['1'], cbsa_name: 'Test Metro'}),
        one: A.geoLine({counties: ['1'], county_names: ['Cecil County, Maryland']}),
        num: [T.num('1,935'), T.num('85.1%'), T.num('$554,232'), T.num('-0.4pp'), T.num('N/A'), T.num('')],
        bases: T.basesFrom([{Metric: 'Total Loans', '2024': '29', '2025': '1,200'}], [2024, 2025]),
        min: T.MIN_BASE,
        label: T.label('Moderate Income Borrowers (>50% and ≤80% of AMFI)'),
        pop: A.aggregatePopulation({a: {time_periods: {acs: {year: '2023 ACS', demographics: {total_population: 100, white_percentage: 50, black_percentage: 50}}}},
                                    b: {time_periods: {acs: {year: '2023 ACS', demographics: {total_population: 300, white_percentage: 100, black_percentage: 0}}}}})
      }));
    """)
    assert out['some'] == 'Philadelphia-Camden-Wilmington, PA-NJ-DE-MD, 4 of 11 counties'
    assert out['all'] == 'Test Metro, all 2 counties'
    assert out['unknown'] == 'Test Metro, 1 county'
    assert out['one'] == 'Cecil County, Maryland'
    assert out['num'] == [1935, 85.1, 554232, -0.4, None, None]
    assert out['bases'] == {'2024': 29, '2025': 1200}
    assert out['min'] == 30
    assert out['label'] == 'Moderate Income Borrowers (more than 50% to 80% of AMFI)'
    pop = out['pop'][0]
    assert pop['label'] == '2019 to 2023 ACS' and pop['total'] == 400
    assert math.isclose(pop['shares']['white_percentage'], 87.5) and math.isclose(pop['shares']['black_percentage'], 12.5)


def test_export_cell_parsing():
    out = _node(r"""
      global.window = global; require('./de_area_export.js');
      var c = window.DEAreaExport.cell;
      console.log(JSON.stringify([c('1,935'), c('85.1%'), c('$554,232'), c('-0.4pp'), c('+14.7%'), c('N/A'), c('Low Income (50%)')]));
    """)
    # N/A becomes a blank cell so number columns sort and sum (2026-12-03).
    assert out == [1935, 85.1, 554232, -0.4, 14.7, None, 'Low Income (50%)']


def test_export_notes_and_period_labels():
    out = _node(r"""
      global.window = global; require('./de_area_export.js');
      var E = window.DEAreaExport;
      var census = {'13121': {time_periods: {acs_recent: {year: '2024 ACS'}, census_2010: {year: '2010 Census'}}}};
      var notes = E.notesAoa({years: [2023, 2024, 2025], filters: {}}, 'Atlanta, all 29 counties', census, 'Section 3 scope.');
      var flat = notes.map(function (r) { return r.join(' | '); }).join(' || ');
      console.log(JSON.stringify({
        contact: flat.indexOf('research@ncrc.org') !== -1,
        acs: flat.indexOf('2020 to 2024') !== -1,
        cite: flat.indexOf('HOW TO CITE') !== -1,
        periods: [E.acsPeriod('acs_2006_2010', '2010 ACS'), E.acsPeriod('acs_recent', '2024 ACS'),
                  E.populationPeriod('2010 Census'), E.populationPeriod('2024 ACS')]
      }));
    """)
    assert out['contact'] and out['acs'] and out['cite']
    assert out['periods'] == ['ACS 2006 to 2010', 'ACS 2020 to 2024', '2010 Census', 'ACS 2020 to 2024']


def test_homeownership_sheet_has_a_column_per_group():
    """The Excel sheet showed the raw keys owner_occupied_by_race and population_shares as empty
    columns; it now has one column per group that is at least 1% of the population (2026-12-11)."""
    out = _node(r"""
      global.window = global; require('./de_area_export.js');
      var rows = [
        {time_period: 'acs_2006_2010', year: '2010 ACS', owner_occupied_pct_overall: 69.3, owner_occupied_by_race: {white: 75.2, black: 52.1, asian: 70}, population_shares: {white: 50, black: 20, asian: 0.5}},
        {time_period: 'acs_recent', year: '2024 ACS', owner_occupied_pct_overall: 65.3, owner_occupied_by_race: {white: 72.4, black: 51.0, asian: 68.2}, population_shares: {white: 40, black: 18, asian: 15, hispanic: 0.2}}
      ];
      console.log(JSON.stringify(window.DEAreaExport.homeownershipAoa(rows)));
    """)
    assert out[0] == ['Period', 'All households (%)', 'White households (%)', 'Black households (%)', 'Asian households (%)']
    assert out[2] == ['ACS 2020 to 2024', 65.3, 72.4, 51.0, 68.2]
    assert 'owner_occupied_by_race' not in out[0] and 'population_shares' not in out[0]


def test_minority_borrowers_tile_matches_lendsight():
    """Share of loans to borrowers who reported a race or ethnicity and are not non-Hispanic White, over loans with
    race data; compared with the share of residents who are not non-Hispanic White (Jay, 2026-12-13)."""
    out = _node(r"""
      global.window = global; window.AppReport = { esc: function (x) { return x; }, charts: {} };
      require('./de_area_tables.js'); require('./de_area_report.js');
      var tile = window.DEAreaReport.minorityTile;
      var all = { race_disclosure: { rows: [{ year: 2024, available: true, loans_with_race_data: 800, white: 600 },
                                            { year: 2025, available: true, loans_with_race_data: 900, white: 450 },
                                            { year: 2023, available: false, loans_with_race_data: null, white: 10 }] },
                  loans_by_race_ethnicity: [{ Metric: 'Total Loans' }, { Metric: 'White', 'Population Share (%)': '60.0' }] };
      console.log(JSON.stringify([tile(all, 2025, false), tile(all, 2024, true), tile(all, 2023, false), tile(all, 2022, false),
                                  tile({ race_disclosure: all.race_disclosure }, 2025, false)]));
    """)
    assert out[0] == {'fig': '50.0%', 'label': 'To minority borrowers, 2025', 'note': 'Population share 40.0%'}
    assert '%' not in out[1]['fig'] and out[1]['label'] == 'To minority borrowers, 2024'    # fewer than 30 loans: a dash, no figure
    assert out[2] is None and out[3] is None                       # no race count for the year: no tile
    assert out[4]['note'] == 'Of loans with race and ethnicity data'   # no population share: say what the base is


def test_area_page_has_no_all_loans_tab_and_has_the_data_button(app):
    from flask import render_template
    from justdata.shared.web.app_page import find_app
    r = _result()
    group_label, entry = find_app('dataexplorer')
    with app.test_request_context('/dataexplorer/report/abc'):
        html = render_template('area_report.html', report_data=r['report_data'], metadata=r['metadata'],
                               historical_census_data={}, job_id='abc', app=entry, group_label=group_label,
                               data_vintage='HMDA 2023 to 2025', help_url=None)
    assert 'data-purpose="all"' not in html and '>All loans<' not in html
    assert html.count('data-purpose="purchase"') == 2 and html.count('data-purpose="equity"') == 2
    assert 'id="deExportData"' in html and 'Download data (R, Stata)' in html and 'js/de_data_export.js' in html
    assert html.index('id="deExportXlsx"') < html.index('id="deExportData"')
    assert 'id="deSummaryPurpose"' in html


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30, cwd=str(JS))
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_area_summary_follows_the_tab_and_names_the_purpose_and_old_reports_open():
    out = _node(r"""
      global.window = global; global.document = {readyState: 'complete', getElementById: function () { return null; }, querySelectorAll: function () { return []; }};
      var els = {};
      var el = function () { return {hidden: false, textContent: '', innerHTML: '', tBodies: [{}], tHead: {}, classList: {toggle: function () {}}, addEventListener: function () {}, setAttribute: function () {}}; };
      global.document.getElementById = function (id) { return els[id] || (els[id] = el()); };
      var tbl = function (n, lmi) { return {loans_by_race_ethnicity: [{Metric: 'Total Loans', '2025': n}],
        loans_by_borrower_income: [{Metric: 'Low to Moderate Income Borrowers (%)', '2025': lmi, 'Population Share (%)': '30.0%'}]}; };
      var cases = {};
      [['new', {purchase: tbl('500', '40.0%'), refinance: tbl('900', '10.0%')}, ['home-purchase', 'refinance']],
       ['old3', {all: tbl('1,400', '99.0%'), purchase: tbl('500', '40.0%'), refinance: tbl('900', '10.0%')}, ['home-purchase', 'refinance']],
       ['old1', {all: tbl('700', '55.0%')}, ['home-equity']]].forEach(function (c) {
        els = {};
        global.AppReport = {esc: String, charts: {ready: function () { return Promise.reject(new Error('x')); }, token: function () { return ''; }}};
        global.DE_AREA = {reportData: {section2: {years: [2025], by_purpose: c[1]}, section3: {years: [2025], by_purpose: {}}}, metadata: {filters: {loanPurpose: c[2]}, years: [2025]}, census: {}, jobId: 'j'};
        delete require.cache[require.resolve('./de_units.js')]; delete require.cache[require.resolve('./de_area_tables.js')]; delete require.cache[require.resolve('./de_area_report.js')];
        require('./de_units.js'); require('./de_area_tables.js');
        var seen = [];
        window.DEAreaTables.init = function (rd, md, apps, cb) {
          var pv = window.DEUnits.purposeViews(apps, md.filters.loanPurpose, Object.keys(rd.section2.by_purpose));
          pv.views.forEach(function (v) { cb(v.key, pv); seen.push([v.key, els.deSummary.innerHTML, els.deSummaryPurpose.textContent]); });
        };
        try { require('./de_area_report.js'); window.DEAreaReport; } catch (e) { cases[c[0]] = 'ERR ' + e.message; return; }
        cases[c[0]] = seen;
      });
      console.log(JSON.stringify(cases));
    """)
    new = out['new']
    assert [v[0] for v in new] == ['purchase', 'refinance']
    assert 'Home purchase loans, 2025' in new[0][1] and '40.0%' in new[0][1] and new[0][2] == 'Summary for home purchase, most recent year'
    assert 'Refinance loans, 2025' in new[1][1] and '10.0%' in new[1][1] and '40.0%' not in new[1][1]
    assert [v[0] for v in out['old3']] == ['purchase', 'refinance'] and '99.0%' not in json.dumps(out['old3'])
    assert [v[0] for v in out['old1']] == ['all'] and 'Home equity loans, 2025' in out['old1'][0][1] and '55.0%' in out['old1'][0][1]
