"""DataExplorer Area Report Census figures for Connecticut planning regions.

The Census API has old counties (09001-09015) through the 2021 ACS and in the
2010 and 2020 censuses, and planning regions (09110-09190) from the 2022 ACS.
A planning region is not a group of old counties, so region figures for the
other vintages are the sum of the region's census tracts (shared ct_census).
These tests mock the Census API (no network).
"""

import ast
import pickle
import re
from pathlib import Path

import pytest

from justdata.shared.utils import acs_vintage, ct_census, ct_geography
from justdata.shared.utils.census_historical_utils import (
    get_census_data_for_county,
    get_census_data_for_geoids,
)

REPO = Path(__file__).resolve().parents[3]
DE_DIR = REPO / 'justdata' / 'apps' / 'dataexplorer'

PCT_VARS_ACS = {  # report key -> ACS variable
    'white_percentage': 'B03002_003E', 'black_percentage': 'B03002_004E',
    'asian_percentage': 'B03002_006E', 'native_american_percentage': 'B03002_005E',
    'hopi_percentage': 'B03002_007E', 'multi_racial_percentage': 'B03002_009E',
    'hispanic_percentage': 'B03002_012E',
}
PCT_VARS_2020 = {
    'white_percentage': 'P2_005N', 'black_percentage': 'P2_006N',
    'asian_percentage': 'P2_008N', 'native_american_percentage': 'P2_007N',
    'hopi_percentage': 'P2_009N', 'multi_racial_percentage': 'P2_011N',
    'hispanic_percentage': 'P2_002N',
}
REGION = '09110'
HARTFORD = '09003'


def _val(var, tract11):
    """A different, repeatable count for every variable and tract."""
    return 5 + sum(map(ord, var + tract11)) % 400


def _region_and_other_tracts():
    """Old-county-prefixed 2020 tracts: 3 in the Capitol region, 3 elsewhere in
    Hartford County (so a whole-county sum would be wrong)."""
    t2020, _ = ct_geography._tracts()
    inside = [k for k, v in t2020.items() if k[:5] == HARTFORD and v[1] == REGION][:3]
    outside = [k for k, v in t2020.items() if k[:5] == HARTFORD and v[1] != REGION][:3]
    assert len(inside) == 3 and len(outside) == 3
    return inside, outside


class FakeResp:
    def __init__(self, status, rows=None):
        self.status_code = status
        self._rows = rows
        self.text = '' if rows is None else repr(rows)
        self.ok = status < 400

    def json(self):
        if self._rows is None:
            raise ValueError('No content')
        return self._rows

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeCensus:
    """Stands in for requests.get. Publishes old counties for the censuses and
    ACS through 2021, planning regions for ACS 2022 and later, as the real API
    does. Direct answers are a sentinel (DIRECT) so a test can tell a direct
    answer from a tract sum."""

    DIRECT = 123

    def __init__(self, tracts):
        self.tracts = tracts      # 2020 tracts served for tract:* requests
        self.tracts_2010 = []     # 2010 tracts served for the 2010 census
        self.calls = []

    def __call__(self, url, params=None, timeout=None, **kw):
        self.calls.append((url, dict(params or {})))
        year = int(re.search(r'/data/(\d{4})/', url).group(1))
        is_acs = '/acs/' in url
        variables = [v for v in params['get'].split(',')]
        geo_for = params['for']
        cols = ['state', 'county'] + (['tract'] if geo_for.startswith('tract') else [])
        if geo_for.startswith('tract'):
            body = []
            uses_2010 = '/2010/dec/' in url or (is_acs and year <= 2019)
            for t in (self.tracts_2010 if uses_2010 else self.tracts):
                row = ['x' if v == 'NAME' else str(_val(v, t)) for v in variables]
                body.append(row + [t[:2], t[2:5], t[5:]])
            return FakeResp(200, [variables + cols, *body])
        geoid5 = '09' + geo_for.split(':')[1].zfill(3)
        published_old = (not is_acs) or year <= 2021
        if (published_old and ct_geography.is_old_county(geoid5)) or \
                (is_acs and year >= 2022 and ct_geography.is_planning_region(geoid5)):
            row = ['x' if v == 'NAME' else str(self.DIRECT) for v in variables]
            return FakeResp(200, [variables + cols, row + ['09', geoid5[2:]]])
        return FakeResp(204)

    def tract_calls(self):
        return [c for c in self.calls if c[1].get('for') == 'tract:*']


@pytest.fixture
def census(monkeypatch):
    inside, outside = _region_and_other_tracts()
    fake = FakeCensus(inside + outside)
    monkeypatch.setattr(ct_census.requests, 'get', fake)
    return fake, inside, outside


def _expected_2020(tracts):
    total = sum(_val('P1_001N', t) for t in tracts)
    pcts = {k: round(sum(_val(v, t) for t in tracts) / total * 100, 1) for k, v in PCT_VARS_2020.items()}
    return total, pcts


def _expected_acs(tracts):
    total = sum(_val('B03002_001E', t) for t in tracts)
    pcts = {k: round(sum(_val(v, t) for t in tracts) / total * 100, 1) for k, v in PCT_VARS_ACS.items()}
    return total, pcts


def test_region_2020_census_is_the_sum_of_its_tracts(census):
    fake, inside, outside = census
    out = get_census_data_for_county('09', REGION[2:], api_key='test')
    got = out['time_periods']['census2020']['demographics']
    total, pcts = _expected_2020(inside)
    assert got['total_population'] == total
    for k, v in pcts.items():
        assert got[k] == v
    # The false map (the whole of Hartford County) would give a different answer.
    whole_total, _ = _expected_2020(inside + outside)
    assert total != whole_total
    assert fake.tract_calls(), 'the 2020 census has no planning regions, so tracts must be pulled'


def test_region_pre_2022_acs_is_the_sum_of_its_tracts(census, monkeypatch):
    fake, inside, outside = census
    monkeypatch.setattr(acs_vintage, 'ACS5_LATEST_YEAR', 2021)
    out = get_census_data_for_county('09', REGION[2:], api_key='test')
    got = out['time_periods']['acs']
    assert got['year'] == '2021 ACS'
    total, pcts = _expected_acs(inside)
    assert got['demographics']['total_population'] == total
    for k, v in pcts.items():
        assert got['demographics'][k] == v


def test_region_2022_and_later_acs_is_what_the_census_api_publishes(census):
    fake, inside, outside = census
    out = get_census_data_for_county('09', REGION[2:], api_key='test')
    got = out['time_periods']['acs']['demographics']
    assert got['total_population'] == FakeCensus.DIRECT
    assert got['white_percentage'] == 100.0
    acs_tract_calls = [c for c in fake.tract_calls() if '/acs/' in c[0]]
    assert acs_tract_calls == [], 'a published region must not be rebuilt from tracts'


def test_region_2010_census_is_blank_not_zero(census):
    """Some 2010 tracts sit across two regions, so the API answers nothing and the
    period is left out (the page and the Excel skip a missing period)."""
    fake, inside, outside = census
    _, t2010 = ct_geography._tracts()
    placed = [k for k, v in t2010.items() if v == REGION][:3]
    # a 2010 tract with people that no single region owns (it spans two regions)
    fake.tracts_2010 = placed + ['09001999999']
    out = get_census_data_for_county('09', REGION[2:], api_key='test')
    assert 'census2010' not in out['time_periods']
    assert 'census2020' in out['time_periods']
    assert 'acs' in out['time_periods']


def test_old_county_2020_census_still_comes_straight_from_the_api(census):
    fake, _, _ = census
    out = get_census_data_for_county('09', HARTFORD[2:], api_key='test')
    assert out['time_periods']['census2020']['demographics']['total_population'] == FakeCensus.DIRECT
    assert not [c for c in fake.tract_calls() if '/dec/' in c[0]]


def test_non_connecticut_county_is_untouched(monkeypatch):
    calls = []

    def fake_get(url, params=None, timeout=None, **kw):
        calls.append(params)
        variables = params['get'].split(',')
        row = ['x' if v == 'NAME' else '100' for v in variables]
        return FakeResp(200, [variables + ['state', 'county'], row + ['24', '031']])

    monkeypatch.setattr(ct_census.requests, 'get', fake_get)
    out = get_census_data_for_geoids(['24031'], api_key='test')['24031']
    assert set(out['time_periods']) == {'acs', 'census2020', 'census2010'}
    assert all(p['for'] == 'county:031' for p in calls)


def test_area_report_does_not_import_the_false_map():
    """No DataExplorer module may use the old-county grouping of planning regions."""
    banned = ('connecticut_county_mapper', 'connecticut_census_normalizer', 'PLANNING_REGION_TO_COUNTIES',
              'normalize_connecticut_census_data', 'PLANNING_REGION_CODE_TO_COUNTIES')
    offenders = []
    for path in DE_DIR.rglob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ''] + [a.name for a in node.names]
            if any(b in n for n in names for b in banned):
                offenders.append(f'{path.relative_to(REPO)}:{node.lineno}')
    assert not offenders, offenders
    assert not (DE_DIR / 'connecticut_census_normalizer.py').exists()


def test_area_report_census_step_passes_regions_straight_to_the_helpers():
    source = (DE_DIR / 'core.py').read_text(encoding='utf-8')
    assert 'normalize_connecticut' not in source
    assert 'historical_census_data = get_census_data_for_geoids(validated_geoids)' in source


def test_cache_written_by_the_old_normalizer_is_not_read(tmp_path, monkeypatch):
    from justdata.apps.dataexplorer import cache_utils
    monkeypatch.setattr(cache_utils, 'CACHE_DIR', tmp_path)
    key = cache_utils._get_cache_key([REGION], [], None)
    stale = tmp_path / f'{key}_historical_census.pkl'
    stale.write_bytes(pickle.dumps({REGION: {'time_periods': {'census2010': {'wrong': True}}}}))
    assert cache_utils.load_historical_census_data([REGION]) is None
    cache_utils.save_historical_census_data([REGION], {REGION: {'time_periods': {'acs': {}}}})
    assert cache_utils.load_historical_census_data([REGION]) == {REGION: {'time_periods': {'acs': {}}}}


def test_displayed_total_is_all_persons_and_shares_do_not_move(monkeypatch):
    """Every period's total_population is the all-ages count (B03002_001E, P1_001N,
    P001001), the age tables are not asked for the headcount, and the race shares
    are each group's count over that same total."""
    counts = {'B03002_001E': 1000, 'B03002_003E': 500, 'B03002_004E': 250, 'B03002_012E': 125,
              'P1_001N': 2000, 'P2_005N': 1000, 'P2_006N': 400, 'P2_002N': 200,
              'P001001': 4000, 'P005003': 1000, 'P005004': 800, 'P004003': 400}
    asked = []

    def fake_get(url, params=None, timeout=None, **kw):
        variables = params['get'].split(',')
        asked.extend(variables)
        row = ['x' if v == 'NAME' else str(counts.get(v, 7)) for v in variables]
        return FakeResp(200, [variables + ['state', 'county'], row + ['24', '031']])

    monkeypatch.setattr(ct_census.requests, 'get', fake_get)
    tp = get_census_data_for_geoids(['24031'], api_key='test')['24031']['time_periods']
    assert tp['acs']['demographics']['total_population'] == 1000
    assert tp['census2020']['demographics']['total_population'] == 2000
    assert tp['census2010']['demographics']['total_population'] == 4000
    assert (tp['acs']['demographics']['white_percentage'], tp['acs']['demographics']['hispanic_percentage']) == (50.0, 12.5)
    assert (tp['census2020']['demographics']['white_percentage'], tp['census2020']['demographics']['black_percentage']) == (50.0, 20.0)
    assert (tp['census2010']['demographics']['white_percentage'], tp['census2010']['demographics']['hispanic_percentage']) == (25.0, 10.0)
    assert not [v for v in asked if v.startswith(('P12_', 'P012'))], 'the 2020 and 2010 age tables are not needed'
