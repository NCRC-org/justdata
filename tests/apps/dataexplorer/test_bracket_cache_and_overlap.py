"""Bracket counts are remembered per county and table, the newest ACS year that answered is
remembered for 7 days, and the Area Report starts its Census housing fetch early on a
background thread without ever failing because of it."""
import contextvars
import threading

from justdata.apps.dataexplorer import cache_utils
from justdata.apps.dataexplorer.report_builder import coordinator, housing_overlap, queries
from justdata.apps.dataexplorer.report_builder.pooled_medians import MEDIAN_ITEMS, bracket_variables

from .test_bracket_batching import FakeCensus, _run, _count
from .test_excel_five_years import _plain, _rows, area_offline  # noqa: F401 (fixture)

DAY = 24 * 60 * 60


# ---- bracket cache -------------------------------------------------------------------

def test_second_batch_with_same_counties_makes_zero_requests(monkeypatch):
    geoids = ['24031', '24033', '11001']
    first_fake, first = _run(monkeypatch, geoids)
    assert first_fake.bracket_calls()
    second_fake, second = _run(monkeypatch, geoids)
    assert second_fake.bracket_calls() == []
    for g in geoids:
        for key, period in second[g]['time_periods'].items():
            assert period['median_brackets'] == first[g]['time_periods'][key]['median_brackets']
            assert list(period['median_brackets']) == list(MEDIAN_ITEMS)


def test_cached_values_equal_live_counts(monkeypatch):
    _run(monkeypatch, ['24031', '24033'])
    _, result = _run(monkeypatch, ['24031', '24033'])
    for g in ('24031', '24033'):
        for period in result[g]['time_periods'].values():
            expected = {item: [_count(g[2:], v) for v in bracket_variables(item, period['bracket_year'])]
                        for item in MEDIAN_ITEMS}
            assert period['median_brackets'] == expected


def test_one_new_county_requests_only_that_county(monkeypatch):
    _run(monkeypatch, ['24031', '24033'])
    fake, result = _run(monkeypatch, ['24031', '24033', '24005'])
    calls = fake.bracket_calls()
    assert calls and all(c[1]['for'] == 'county:005' for c in calls)
    assert len(calls) == 3 * 4
    for g in ('24031', '24033', '24005'):
        for period in result[g]['time_periods'].values():
            assert set(period['median_brackets']) == set(MEDIAN_ITEMS)


def test_failures_and_missing_counties_are_never_remembered(monkeypatch):
    _run(monkeypatch, ['24031', '24033'], failing_table='B25075', missing={('24', '033')})
    fake, result = _run(monkeypatch, ['24031', '24033'])
    calls = fake.bracket_calls()
    tables = {c[1]['get'].split(',')[0].split('_')[0] for c in calls}
    assert 'B25075' in tables                       # the failed table is asked for again
    assert any('033' in c[1]['for'] for c in calls)  # the missing county is asked for again
    for period in result['24033']['time_periods'].values():
        assert set(period['median_brackets']) == set(MEDIAN_ITEMS)


def test_cache_key_holds_the_acs_year(monkeypatch):
    assert cache_utils.save_bracket_counts(2024, 'acs5', 'B19001', '24', '031', [1] * 16)
    assert cache_utils.load_bracket_counts(2024, 'acs5', 'B19001', '24', '031') == [1] * 16
    assert cache_utils.load_bracket_counts(2025, 'acs5', 'B19001', '24', '031') is None


def test_empty_answers_are_not_stored():
    assert not cache_utils.save_bracket_counts(2024, 'acs5', 'B19001', '24', '031', [])
    assert not cache_utils.save_bracket_counts(2024, 'acs5', 'B19001', '24', '031', None)
    assert not cache_utils.save_bracket_counts(2024, 'acs5', 'B19001', '24', '031', [1, None])
    assert cache_utils.load_bracket_counts(2024, 'acs5', 'B19001', '24', '031') is None


def test_disk_layer_serves_after_memory_is_cleared():
    cache_utils.save_bracket_counts(2024, 'acs5', 'B19001', '24', '031', [3, 4, 5])
    cache_utils.reset_bracket_memory()
    assert cache_utils.load_bracket_counts(2024, 'acs5', 'B19001', '24', '031') == [3, 4, 5]


def test_memory_layer_has_a_size_cap(monkeypatch):
    monkeypatch.setattr(cache_utils, 'BRACKET_MEMORY_MAX', 5)
    for i in range(12):
        cache_utils.save_bracket_counts(2024, 'acs5', 'B19001', '24', '%03d' % i, [i])
    assert len(cache_utils._bracket_memory) == 5


# ---- newest ACS year memory ----------------------------------------------------------

class _Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def test_newest_year_is_remembered_for_seven_days(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(cache_utils, '_clock', clock)
    assert cache_utils.load_newest_acs_year('acs5') is None
    cache_utils.save_newest_acs_year('acs5', 2023)
    clock.t += 6 * DAY
    assert cache_utils.load_newest_acs_year('acs5') == 2023
    clock.t += 2 * DAY
    assert cache_utils.load_newest_acs_year('acs5') is None   # expired: the newest year is tried again


def test_remembered_year_skips_a_year_that_failed(monkeypatch):
    latest = queries.ACS5_LATEST_YEAR

    class NoLatest(FakeCensus):
        def __call__(self, url, params, **kw):
            if f'/data/{latest}/' in url:
                self.calls.append((url, dict(params)))
                return None
            return super().__call__(url, params, **kw)

    def probes(fake):
        return [c for c in fake.calls if f'/data/{latest}/' in c[0]]

    fake = NoLatest()
    monkeypatch.setattr(queries, '_census_api_request_with_retry', fake)
    monkeypatch.setattr(queries.time, 'sleep', lambda s: None)
    first = queries.fetch_acs_housing_data(['24031'], api_key='x')
    assert first['24031']['time_periods']['acs_recent']['bracket_year'] == latest - 1
    assert probes(fake)                                    # the first run probed the newest year
    fake.calls.clear()
    second = queries.fetch_acs_housing_data(['24031'], api_key='x')
    assert probes(fake) == []                              # the second did not
    assert second['24031']['time_periods']['acs_recent']['bracket_year'] == latest - 1


def test_newest_year_failure_is_not_remembered(monkeypatch):
    monkeypatch.setattr(queries, '_census_api_request_with_retry', lambda *a, **k: None)
    monkeypatch.setattr(queries.time, 'sleep', lambda s: None)
    assert queries.fetch_acs_housing_data(['24031'], api_key='x') == {}
    assert cache_utils.load_newest_acs_year('acs5') is None


# ---- background fetch ----------------------------------------------------------------

def test_context_is_copied_into_the_thread():
    var = contextvars.ContextVar('tract_scope_probe', default=None)
    seen = {}

    def fetch(geoids):
        seen['value'] = var.get()
        seen['thread'] = threading.current_thread()
        return {'24031': {'time_periods': {}}}

    var.set('scope-before-start')
    pre = housing_overlap.start_housing_prefetch(['24031'], fetch=fetch)
    assert pre.result(timeout=5) == {'24031': {'time_periods': {}}}
    assert seen['value'] == 'scope-before-start'
    assert seen['thread'] is not threading.current_thread()


def test_failed_or_timed_out_fetch_gives_empty_result():
    def boom(geoids):
        raise RuntimeError('census down')

    assert housing_overlap.start_housing_prefetch(['24031'], fetch=boom).result(timeout=5) == {}

    release = threading.Event()
    slow = housing_overlap.start_housing_prefetch(['24031'], fetch=lambda g: release.wait(10) or {'x': 1})
    assert slow.result(timeout=0.05) == {}
    release.set()


def test_report_finishes_with_empty_housing_when_thread_fails(area_offline, monkeypatch):  # noqa: F811
    from justdata.apps.dataexplorer.report_builder import build_area_report

    def boom(geoids):
        raise RuntimeError('census down')

    pre = housing_overlap.start_housing_prefetch(['01001'], fetch=boom)
    # the inline fetch must not be used when a prefetch is given
    monkeypatch.setattr(coordinator, 'fetch_acs_housing_data',
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError('inline fetch used')))
    rows = _rows(3, 2500)
    report = _plain(build_area_report(hmda_data=[dict(r) for r in rows], geoids=['01001'], years=[2022, 2023, 2024],
                                      census_data={}, historical_census_data={}, action_taken=['1'],
                                      housing_prefetch=pre))
    assert report['housing_costs'] == [] and report['owner_occupancy'] == [] and report['housing_units'] == []
    assert 'section2' in report


def test_report_uses_the_prefetched_data(area_offline, monkeypatch):  # noqa: F811
    from justdata.apps.dataexplorer.report_builder import build_area_report
    seen = {}
    monkeypatch.setattr(coordinator, 'create_housing_costs_table',
                        lambda housing, geoids: seen.setdefault('housing', housing) and [])
    pre = housing_overlap.start_housing_prefetch(['01001'], fetch=lambda g: {'01001': {'time_periods': {}}})
    build_area_report(hmda_data=[dict(r) for r in _rows(3, 2500)], geoids=['01001'], years=[2022, 2023, 2024],
                      census_data={}, historical_census_data={}, action_taken=['1'], housing_prefetch=pre)
    assert seen['housing'] == {'01001': {'time_periods': {}}}


def test_per_county_wrapper_still_gets_batched_brackets(monkeypatch):
    from justdata.apps.dataexplorer.report_builder.housing_fetch import fetch_acs_housing_data_parallel
    fake = FakeCensus()
    monkeypatch.setattr(queries, '_census_api_request_with_retry', fake)
    monkeypatch.setattr(queries.time, 'sleep', lambda s: None)
    result = fetch_acs_housing_data_parallel(['24031', '24033'], api_key='x')
    assert len(fake.bracket_calls()) == 3 * 4          # one per state, period and table
    for period in result['24031']['time_periods'].values():
        assert set(period['median_brackets']) == set(MEDIAN_ITEMS)
