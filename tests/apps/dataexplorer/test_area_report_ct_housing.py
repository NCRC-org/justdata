"""DataExplorer Area Report housing tables (Tables 4 to 6) for Connecticut planning regions.

The Census API has planning regions only from the 2022 ACS. The housing fetch goes
through ct_census.census_get, so counts for the 2016 to 2020 ACS are tract sums, medians
are empty, and the 2006 to 2010 ACS (2000 tracts) is left empty. An empty figure is None
on the server and a dash on the page, with no change computed. Census API is mocked.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from justdata.apps.dataexplorer.report_builder import queries
from justdata.apps.dataexplorer.report_builder.sections.housing_costs import create_housing_costs_table
from justdata.apps.dataexplorer.report_builder.sections.housing_units import create_housing_units_table
from justdata.apps.dataexplorer.report_builder.sections.owner_occupancy import create_owner_occupancy_table
from justdata.shared.utils import ct_geography

REPO = Path(__file__).resolve().parents[3]
JS = REPO / 'justdata' / 'apps' / 'dataexplorer' / 'static' / 'js' / 'de_area_report.js'
REGION = '09110'
PHILLY = '42101'
MEDIAN_VARS = {'B25077_001E', 'B25088_001E', 'B25064_001E', 'B19013_001E'}


class FakeResponse:
    def __init__(self, status_code, rows=None):
        self.status_code = status_code
        self._rows = rows
        self.text = '' if rows is None else repr(rows)
        self.ok = status_code < 400

    def json(self):
        if self._rows is None:
            raise ValueError('No content')
        return self._rows

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def _val(var, key):
    return 5 + sum(map(ord, var + key)) % 400


def _tracts_of(region):
    """2020 tracts in the region, coded under their old county as the 2020 ACS does."""
    t2020, _ = ct_geography._tracts()
    return sorted(t for t, (county, rg) in t2020.items() if rg == region and t.startswith(county))


def _region_tracts():
    return _tracts_of(REGION)


class FakeCensus:
    """Stands in for requests.get. Planning regions answer 204 before the 2022 ACS."""

    def __init__(self):
        self.urls = []

    def __call__(self, url, params=None, timeout=None, **kwargs):
        self.urls.append(url)
        year = int(url.split('/data/')[1].split('/')[0])
        variables = [v for v in params['get'].split(',') if v != 'NAME']
        geo_for, geo_in = params['for'], params['in']
        if geo_in == 'state:09' and geo_for.startswith('county:'):
            if year < 2022 and int(geo_for.split(':')[1]) >= 110:
                return FakeResponse(204)
            key = '09' + geo_for.split(':')[1]
            return FakeResponse(200, [params['get'].split(',') + ['state', 'county'],
                                      [str(_val(v, key) * 100) for v in params['get'].split(',')] + ['09', geo_for.split(':')[1]]])
        if geo_in == 'state:09' and geo_for == 'tract:*':
            tracts = _region_tracts() + _tracts_of('09120')
            header = params['get'].split(',') + ['state', 'county', 'tract']
            body = [[str(_val(v, t)) for v in params['get'].split(',')] + [t[:2], t[2:5], t[5:]] for t in tracts]
            return FakeResponse(200, [header] + body)
        if geo_in.startswith('state:42'):
            header = params['get'].split(',') + ['state', 'county']
            return FakeResponse(200, [header, [str(_val(v, 'phl' + str(year))) for v in params['get'].split(',')] + ['42', '101']])
        return FakeResponse(204)


@pytest.fixture
def census(monkeypatch):
    fake = FakeCensus()
    monkeypatch.setattr('requests.get', fake)
    monkeypatch.setattr(queries, '_CENSUS_API_DELAY', 0)
    monkeypatch.setattr(queries.time, 'sleep', lambda *_: None)
    return fake


def test_region_2016_2020_counts_are_tract_sums(census):
    data = queries.fetch_acs_housing_data([REGION], api_key='x')
    p = data[REGION]['time_periods']['acs_2016_2020']
    tracts = _region_tracts()
    assert p['total_housing_units'] == sum(_val('B25001_001E', t) for t in tracts)
    assert p['owner_occupied_units'] == sum(_val('B25003_002E', t) for t in tracts)
    assert p['total_occupied_units'] == sum(_val('B25003_001E', t) for t in tracts)


def test_region_medians_are_empty_not_zero(census):
    p = queries.fetch_acs_housing_data([REGION], api_key='x')[REGION]['time_periods']['acs_2016_2020']
    assert p['median_home_value'] is None and p['median_rent'] is None
    assert p['median_household_income'] is None and p['median_owner_costs'] is None


def test_region_2006_2010_is_empty_and_not_requested(census):
    data = queries.fetch_acs_housing_data([REGION], api_key='x')
    assert 'acs_2006_2010' not in data[REGION]['time_periods']
    assert not any('/data/2010/' in u for u in census.urls)


def test_tables_show_none_not_zero_for_a_missing_period(census):
    data = queries.fetch_acs_housing_data([REGION], api_key='x')
    costs = create_housing_costs_table(data, [REGION])
    occ = create_owner_occupancy_table(data, [REGION])
    units = create_housing_units_table(data, [REGION])
    for rows in (costs, occ, units):
        assert [r['time_period'] for r in rows] == ['acs_2006_2010', 'acs_2016_2020', 'acs_recent']
    assert all(v is None for k, v in costs[0].items() if k not in ('time_period', 'year'))
    assert occ[0]['owner_occupied_pct_overall'] is None and occ[0]['owner_occupied_by_race'] == {}
    assert units[0]['total_units'] is None and units[0]['pct_1_4_units'] is None
    # 2016 to 2020 has counts and a blank median
    assert units[1]['total_units'] > 0
    assert occ[1]['owner_occupied_pct_overall'] > 0
    assert costs[1]['median_home_value'] is None and costs[1]['median_household_income'] is None
    assert costs[1]['owner_cost_burden_pct'] is not None
    json.dumps([costs, occ, units])  # None, not NaN, so the page reads null


def test_partial_coverage_is_not_a_partial_sum(census):
    data = queries.fetch_acs_housing_data([REGION, PHILLY], api_key='x')
    assert 'acs_2006_2010' in data[PHILLY]['time_periods']
    units = create_housing_units_table(data, [REGION, PHILLY])
    assert units[0]['total_units'] is None  # Philadelphia alone would understate the total
    costs = create_housing_costs_table(data, [REGION, PHILLY])
    assert costs[1]['median_home_value'] is None  # the region has no median


def test_non_connecticut_county_is_unchanged(census):
    data = queries.fetch_acs_housing_data([PHILLY], api_key='x')
    p = data[PHILLY]['time_periods']
    assert sorted(p) == ['acs_2006_2010', 'acs_2016_2020', 'acs_recent']
    assert p['acs_2016_2020']['total_housing_units'] == _val('B25001_001E', 'phl2020')
    assert p['acs_2016_2020']['median_home_value'] == _val('B25077_001E', 'phl2020')
    assert not any('tract' in str(u) for u in census.urls)
    costs = create_housing_costs_table(data, [PHILLY])
    assert costs[0]['median_home_value'] == _val('B25077_001E', 'phl2010')


@pytest.mark.skipif(shutil.which('node') is None, reason='node not installed')
def test_page_renders_dashes_and_no_change(tmp_path):
    rd = {
        'housing_costs': [
            {'time_period': 'acs_2006_2010', 'year': None, 'median_home_value': None, 'owner_cost_burden_pct': None},
            {'time_period': 'acs_2016_2020', 'year': '2020 ACS', 'median_home_value': None, 'owner_cost_burden_pct': 18.0},
            {'time_period': 'acs_recent', 'year': '2024 ACS', 'median_home_value': 300000, 'owner_cost_burden_pct': 20.0}],
        'owner_occupancy': [
            {'time_period': 'acs_2006_2010', 'year': None, 'owner_occupied_pct_overall': None, 'owner_occupied_by_race': {}, 'population_shares': {}},
            {'time_period': 'acs_recent', 'year': '2024 ACS', 'owner_occupied_pct_overall': 67.3, 'owner_occupied_by_race': {}, 'population_shares': {}}],
        'housing_units': [
            {'time_period': 'acs_2006_2010', 'year': None, 'total_units': None, 'pct_1_4_units': None},
            {'time_period': 'acs_recent', 'year': '2024 ACS', 'total_units': 499522, 'pct_1_4_units': 80.0}],
    }
    script = r"""
const fs = require('fs');
const els = {};
const el = id => els[id] || (els[id] = {hidden: false, innerHTML: '', classList: {add() {}},
  tHead: {innerHTML: ''}, tBodies: [{innerHTML: ''}]});
global.window = global;
global.document = {getElementById: id => (id === 'deReport' ? null : el(id)), readyState: 'complete'};
window.AppReport = {esc: s => String(s), charts: {}};
window.DEAreaTables = {MIN_BASE: 30};
window.DEUnits = require(%s);
window.DE_AREA = {reportData: %s, metadata: {}, census: {'09110': {}}};
eval(fs.readFileSync(%s, 'utf8'));
window.DEAreaReport.housing();
console.log(JSON.stringify({costs: els.deHousingCostsTable.tBodies[0].innerHTML,
  occ: els.deOccupancyTable.tBodies[0].innerHTML, units: els.deUnitsTable.tBodies[0].innerHTML,
  caption: els.deHousingCaption.innerHTML}));
""" % (json.dumps(str(JS.with_name('de_units.js'))), json.dumps(rd), json.dumps(str(JS)))
    f = tmp_path / 'run.js'
    f.write_text(script, encoding='utf-8')
    out = json.loads(subprocess.run(['node', str(f)], capture_output=True, text=True, encoding='utf-8', check=True).stdout)
    for html in (out['costs'], out['occ'], out['units']):
        assert '>0.0%<' not in html and '+67.3' not in html and '+80.0' not in html and '$0' not in html
    assert '>\u2014</td>' in out['occ'] and '67.3%' in out['occ']
    assert 'did not publish this figure for Connecticut planning regions' in out['caption']
    # The change column is a dash wherever the first period is blank
    assert 'pts' not in out['occ'] and 'pts' not in out['units']
