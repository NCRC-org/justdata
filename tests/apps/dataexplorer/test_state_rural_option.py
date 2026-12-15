"""[State] Rural: the counties of one state outside any metro, in the Area Report and Lender Report metro lists
(Jay, 2026-12-14)."""
from justdata.apps.dataexplorer import data_utils, panel_data


class FakeClient:
    pass


def test_rural_code_parses_only_the_state_convention():
    assert data_utils.rural_state_fips('99999-19') == '19'
    assert data_utils.rural_state_fips('12060') is None
    assert data_utils.rural_state_fips('99999') is None
    assert data_utils.rural_state_fips("99999-1' OR 1=1") is None
    assert data_utils.rural_state_fips(None) is None


def test_rural_areas_are_named_state_rural(monkeypatch):
    seen = {}

    def fake_execute(client, sql):
        seen['sql'] = sql
        return [{'code': '19', 'name': 'Iowa'}, {'code': '01', 'name': 'Alabama'}]
    monkeypatch.setattr(data_utils, 'execute_query', fake_execute)
    assert data_utils.get_rural_areas(FakeClient()) == [
        {'code': '99999-19', 'name': 'Iowa Rural'}, {'code': '99999-01', 'name': 'Alabama Rural'}]
    assert "= '99999'" in seen['sql']
    assert "BETWEEN '09001' AND '09015'" in seen['sql']   # old Connecticut county codes stay out


def test_a_failed_rural_lookup_leaves_the_metros_alone(monkeypatch):
    def boom(client, sql):
        raise RuntimeError('no bigquery')
    monkeypatch.setattr(data_utils, 'execute_query', boom)
    assert data_utils.get_rural_areas(FakeClient()) == []


def test_metros_list_ends_with_the_rural_options(monkeypatch):
    calls = []

    def fake_execute(client, sql):
        calls.append(sql)
        if "'99999'" in sql and 'SELECT DISTINCT' in sql and 'State AS name' in sql:
            return [{'code': '19', 'name': 'Iowa'}]
        return [{'code': '12060', 'name': 'Atlanta-Sandy Springs-Alpharetta, GA'}]
    monkeypatch.setattr(data_utils, 'execute_query', fake_execute)
    monkeypatch.setattr(data_utils, 'get_bigquery_client', lambda *a, **k: FakeClient())
    metros = data_utils.get_metros()
    assert [m['code'] for m in metros] == ['12060', '99999-19']
    assert metros[-1]['name'] == 'Iowa Rural'


def test_counties_for_a_rural_code_filter_on_state_and_no_metro(monkeypatch):
    seen = {}

    def fake_execute(client, sql):
        seen['sql'] = sql
        return [{'name': 'Adair County', 'geoid': '19001', 'fips': '001', 'state_fips': '19',
                 'state_name': 'Iowa', 'cbsa': '99999', 'cbsa_name': 'Rural Iowa'}]
    monkeypatch.setattr(data_utils, 'execute_query', fake_execute)
    monkeypatch.setattr(data_utils, 'get_bigquery_client', lambda *a, **k: FakeClient())
    counties = data_utils.get_counties_for_metro('99999-19')
    assert counties[0]['geoid'] == '19001'
    assert "CAST(cbsa_code AS STRING) = '99999'" in seen['sql']
    assert "1, 2) = '19'" in seen['sql']


def test_counties_for_a_metro_code_are_unchanged(monkeypatch):
    seen = {}
    monkeypatch.setattr(data_utils, 'execute_query', lambda c, sql: seen.setdefault('sql', sql) and [])
    monkeypatch.setattr(data_utils, 'get_bigquery_client', lambda *a, **k: FakeClient())
    data_utils.get_counties_for_metro('12060')
    assert "CAST(cbsa_code AS STRING) = '12060'" in seen['sql']


def test_the_lender_markets_list_says_rural():
    assert "' Rural'" in panel_data.COUNTY_MARKETS_SQL
    assert 'non-metro' not in panel_data.COUNTY_MARKETS_SQL
