"""County-level Census fetches run on a bounded thread pool and return what the serial loops returned."""
import json
import threading
import time

from justdata.shared.utils import census_adult_demographics as adult
from justdata.shared.utils import census_historical_utils as hist
from justdata.shared.utils.census_parallel import map_in_order


def test_map_in_order_keeps_input_order_and_bounds_workers():
    active = {'now': 0, 'max': 0}
    lock = threading.Lock()

    def work(n):
        with lock:
            active['now'] += 1
            active['max'] = max(active['max'], active['now'])
        time.sleep(0.02 * (5 - n % 5))   # later items finish first
        with lock:
            active['now'] -= 1
        return n * 2

    items = list(range(25))
    assert map_in_order(work, items, max_workers=4, min_start_gap=0) == [n * 2 for n in items]
    assert 1 < active['max'] <= 4


def test_map_in_order_edge_cases_and_errors():
    assert map_in_order(lambda x: x, []) == []
    assert map_in_order(lambda x: x + 1, [1]) == [2]
    assert map_in_order(lambda x: x + 1, [1, 2, 3], max_workers=1) == [2, 3, 4]

    def boom(x):
        if x == 2:
            raise ValueError('bad')
        return x
    try:
        map_in_order(boom, [1, 2, 3])
        raise AssertionError('expected ValueError')
    except ValueError:
        pass


def _fake_county(state_fips, county_fips, county_name=None, api_key=None):
    time.sleep(0.01 * (int(county_fips) % 3))
    if county_fips == '999':
        return {}
    return {'county_name': county_name, 'state_fips': state_fips, 'county_fips': county_fips,
            'time_periods': {'acs': {'year': '2024 ACS'}}}


def test_historical_geoids_same_dict_and_order_as_serial(monkeypatch):
    monkeypatch.setattr(hist, 'get_census_data_for_county', _fake_county)
    geoids = ['13121', '42101', '13089', 'bad', '42045', '13999', '13135', '13067']
    out = hist.get_census_data_for_geoids(geoids, api_key='x')
    # States in first-seen order, counties in input order, empty and malformed geoids skipped.
    assert list(out) == ['13121', '13089', '13135', '13067', '42101', '42045'] or \
        list(out) == ['13121', '13089', '13999', '13135', '13067', '42101', '42045']
    serial = {}
    by_state = {}
    for g in geoids:
        if len(g) == 5:
            by_state.setdefault(g[:2], []).append(g)
    for st, gs in by_state.items():
        for g in gs:
            d = _fake_county(st, g[2:], f"County {g[2:]}, State {st}", 'x')
            if d:
                serial[g] = d
    assert json.dumps(out) == json.dumps(serial)


def test_adult_geoids_same_dict_and_order_as_serial(monkeypatch):
    def fake(state_fips, county_fips, county_name=None, api_key=None):
        time.sleep(0.01 * (int(county_fips) % 3))
        return {} if county_fips == '999' else {'adult_population': int(county_fips), 'demographics': {}}
    monkeypatch.setattr(adult, 'get_adult_population_demographics_for_county', fake)
    geoids = ['13121', '13999', '42101', 'bad', '13089']
    out = adult.get_adult_population_demographics_for_geoids(geoids, api_key='x')
    assert list(out) == ['13121', '42101', '13089']
    assert out['13089'] == {'adult_population': 89, 'demographics': {}, 'geoid5': '13089',
                            'state_fips': '13', 'county_fips': '089'}


def test_housing_wrapper_matches_one_call(monkeypatch):
    from justdata.apps.dataexplorer.report_builder import housing_fetch

    def fake(geoids, api_key=None):
        out = {}
        for g in geoids:
            if len(g) == 5 and g != '13999':
                time.sleep(0.005)
                out[g] = {'geoid5': g, 'time_periods': {'acs_recent': {'v': int(g)}}}
        return out
    monkeypatch.setattr(housing_fetch, 'fetch_acs_housing_data', fake)
    geoids = ['13121', '42101', '13089', 'bad', '13999', '42045']
    got = housing_fetch.fetch_acs_housing_data_parallel(geoids)
    expected = {}
    for g in ['13121', '13089', '13999', '42101', '42045']:   # state groups, input order inside each
        expected.update(fake([g]))
    assert json.dumps(got) == json.dumps(expected)
    assert housing_fetch.fetch_acs_housing_data_parallel([]) == {}


def test_area_report_coordinator_uses_the_parallel_housing_fetch():
    from justdata.apps.dataexplorer.report_builder import coordinator, housing_fetch
    assert coordinator.fetch_acs_housing_data is housing_fetch.fetch_acs_housing_data_parallel
