"""Bracket counts are fetched in one request per state, period and table, and only for several counties."""
from justdata.apps.dataexplorer.report_builder import queries
from justdata.apps.dataexplorer.report_builder.pooled_medians import MEDIAN_ITEMS, bracket_variables

BRACKET_TABLES = tuple(t[0] for t in MEDIAN_ITEMS.values())


def _count(county, var):
    """Known count for one county and variable."""
    return (int(county) * 7 + sum(map(ord, var))) % 1000 + 1


class FakeCensus:
    def __init__(self, missing=(), failing_table=None):
        self.calls = []
        self.missing = set(missing)  # (state, county) left out of bracket answers
        self.failing_table = failing_table

    def __call__(self, url, params, **kwargs):
        self.calls.append((url, dict(params)))
        names = params['get'].split(',')
        state = params['in'].split(':')[1]
        counties = params['for'].split(':')[1].split(',')
        is_bracket = names[0].split('_')[0] in BRACKET_TABLES
        if is_bracket and self.failing_table and names[0].startswith(self.failing_table):
            return None
        rows = [names + ['state', 'county']]
        for c in counties:
            if is_bracket and (state, c) in self.missing:
                continue
            rows.append([('Name' if n == 'NAME' else str(_count(c, n))) for n in names] + [state, c])
        return rows if len(rows) > 1 else None

    def bracket_calls(self):
        return [c for c in self.calls if c[1]['get'].split(',')[0].split('_')[0] in BRACKET_TABLES]


def _run(monkeypatch, geoids, **kw):
    fake = FakeCensus(**kw)
    monkeypatch.setattr(queries, '_census_api_request_with_retry', fake)
    monkeypatch.setattr(queries.time, 'sleep', lambda s: None)
    return fake, queries.fetch_acs_housing_data(geoids, api_key='x')


def test_one_county_makes_no_bracket_requests(monkeypatch):
    fake, result = _run(monkeypatch, ['24031'])
    assert fake.bracket_calls() == []
    for period in result['24031']['time_periods'].values():
        assert period['median_brackets'] == {}


def test_one_request_per_table_per_state_per_period(monkeypatch):
    fake, result = _run(monkeypatch, ['24031', '24033', '11001', '51059'])
    calls = fake.bracket_calls()
    # 3 states x 3 periods x 4 tables
    assert len(calls) == 3 * 3 * 4
    maryland = [c for c in calls if c[1]['in'] == 'state:24']
    assert len(maryland) == 3 * 4
    assert all(c[1]['for'] == 'county:031,033' for c in maryland)


def test_split_equals_per_county_results(monkeypatch):
    geoids = ['24031', '24033', '11001', '51059']
    _, result = _run(monkeypatch, geoids)
    for geoid in geoids:
        for period in result[geoid]['time_periods'].values():
            year = period['bracket_year']
            expected = {item: [_count(geoid[2:], v) for v in bracket_variables(item, year)]
                        for item in MEDIAN_ITEMS}
            assert period['median_brackets'] == expected
            assert list(period['median_brackets']) == list(MEDIAN_ITEMS)


def test_missing_county_leaves_only_its_items_empty(monkeypatch):
    _, result = _run(monkeypatch, ['24031', '24033', '11001'], missing={('24', '033')})
    for period in result['24033']['time_periods'].values():
        assert period['median_brackets'] == {}
    for geoid in ('24031', '11001'):
        for period in result[geoid]['time_periods'].values():
            assert set(period['median_brackets']) == set(MEDIAN_ITEMS)


def test_failed_table_request_leaves_only_that_item_empty(monkeypatch):
    _, result = _run(monkeypatch, ['24031', '24033'], failing_table='B25075')
    for geoid in ('24031', '24033'):
        for period in result[geoid]['time_periods'].values():
            assert set(period['median_brackets']) == set(MEDIAN_ITEMS) - {'median_home_value'}
