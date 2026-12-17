"""The Area Report runs its HMDA query once for all counties and years (CI-safe, no BigQuery)."""
from types import SimpleNamespace

import pytest

from justdata.apps.dataexplorer import data_utils
from justdata.apps.dataexplorer.data_utils import (
    build_area_mortgage_query, execute_area_mortgage_query, execute_mortgage_query_with_filters,
    resolve_county_states, _apply_mortgage_filters,
)
from justdata.apps.lendsight.core import load_sql_template


@pytest.fixture(scope='module')
def template():
    return load_sql_template()


def _params(params):
    return {p.name: (p.array_type, list(p.values)) for p in params}


def test_one_statement_for_all_counties_and_years(template):
    counties = ['Bucks County, Pennsylvania', 'Delaware County, Pennsylvania',
                'Montgomery County, Pennsylvania', 'Philadelphia County, Pennsylvania']
    sql, params = build_area_mortgage_query(template, counties, [2023, 2024, 2025])
    assert 'h.county_state IN UNNEST(@counties)' in sql
    assert 'h.activity_year IN UNNEST(@years)' in sql
    assert '@county' not in sql.replace('@counties', '')
    assert '@year' not in sql.replace('@years', '')
    p = _params(params)
    assert p['counties'] == ('STRING', counties)
    assert p['years'] == ('INT64', [2023, 2024, 2025])


def test_names_with_apostrophes_commas_and_cities_are_parameters_not_sql(template):
    names = ["Prince George's County, Maryland", 'Baltimore city, Maryland', 'St. Louis city, Missouri',
             "Capitol Planning Region, Connecticut", "O'Brien County, Iowa", "Odd, Name\\ County, X"]
    sql, params = build_area_mortgage_query(template, names, [2024])
    for n in names:
        assert n not in sql
    assert _params(params)['counties'][1] == names


def test_group_by_and_order_by_unchanged(template):
    sql, _ = build_area_mortgage_query(template, ['A County, X'], [2024])
    assert 'GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, h.loan_purpose' in sql
    assert 'ORDER BY lender_name, county_state, year, tract_code, h.loan_purpose' in sql
    # income correction and zero-income columns are carried through
    assert 'REPLACE(' in sql
    for col in ('zero_income_originations', 'no_income_originations', 'income_reported_originations',
                'unplaced_income_originations'):
        assert col in sql


def test_filters_match_the_per_county_builder(template, monkeypatch):
    """Everything outside the county and year clauses is what the old function built."""
    captured = {}

    class FakeClient:
        pass

    import justdata.shared.utils.bigquery_client as bq
    monkeypatch.setattr(bq, 'get_bigquery_client', lambda *a, **k: FakeClient())
    monkeypatch.setattr(bq, 'execute_query', lambda client, sql, **k: captured.setdefault('sql', sql) and [])
    import justdata.apps.lendsight.data_utils as ls
    monkeypatch.setattr(ls, 'find_exact_county_match', lambda c: [c])

    kwargs = dict(loan_purpose=['purchase', 'equity'], action_taken=['1', '2', '3'], occupancy=['1', '3'],
                  total_units=['5+'], construction=['1', '2'], exclude_reverse_mortgages=False)
    execute_mortgage_query_with_filters(template, 'Bucks County, Pennsylvania', 2024, **kwargs)
    old_sql = captured['sql']
    new_sql, _ = build_area_mortgage_query(template, ['Bucks County, Pennsylvania'], [2024], **kwargs)
    old_norm = old_sql.replace("h.county_state = 'Bucks County, Pennsylvania'", 'COUNTY').replace('h.activity_year = 2024', 'YEAR')
    new_norm = new_sql.replace('h.county_state IN UNNEST(@counties)', 'COUNTY').replace('h.activity_year IN UNNEST(@years)', 'YEAR')
    assert old_norm == new_norm


def test_apply_filters_defaults_keep_template_clauses(template):
    out = _apply_mortgage_filters(template)
    assert "h.action_taken = '1'" in out and "h.total_units IN ('1','2','3','4')" in out


def test_template_without_expected_clauses_is_refused():
    with pytest.raises(ValueError):
        build_area_mortgage_query('SELECT 1', ['A, B'], [2024])


def test_requires_counties_and_years(template):
    with pytest.raises(ValueError):
        build_area_mortgage_query(template, [], [2024])
    with pytest.raises(ValueError):
        build_area_mortgage_query(template, ['A, B'], [])


def _fake_bq(monkeypatch, rows_for_lookup, rows_for_data, calls):
    import justdata.shared.utils.bigquery_client as bq
    monkeypatch.setattr(bq, 'get_bigquery_client', lambda *a, **k: object())

    def run_query(client, sql, params=None, timeout=120):
        calls.append((sql, params, timeout))
        return rows_for_lookup if 'UNNEST(@names)' in sql else rows_for_data
    monkeypatch.setattr(bq, 'run_query', run_query)


def test_resolve_county_states_one_query_exact_then_case_insensitive_then_as_given(monkeypatch):
    calls = []
    _fake_bq(monkeypatch, [{'county_state': 'Baltimore city, Maryland', 'geoid5': '24510'},
                           {'county_state': 'Bucks County, Pennsylvania', 'geoid5': '42017'}], [], calls)
    out = resolve_county_states(['Bucks County, Pennsylvania', 'baltimore CITY, maryland', 'Nowhere, ZZ'])
    assert out == ['Bucks County, Pennsylvania', 'Baltimore city, Maryland', 'Nowhere, ZZ']
    assert len(calls) == 1


def test_resolve_county_states_falls_back_to_given_names_on_error(monkeypatch):
    import justdata.shared.utils.bigquery_client as bq
    monkeypatch.setattr(bq, 'get_bigquery_client', lambda *a, **k: object())

    def boom(*a, **k):
        raise RuntimeError('down')
    monkeypatch.setattr(bq, 'run_query', boom)
    assert resolve_county_states(['A, B']) == ['A, B']


def test_execute_runs_one_data_query_and_keeps_county_then_year_order(template, monkeypatch):
    counties = ['Z County, X', 'A County, X']   # county order is the caller's, not alphabetical
    rows = [
        {'county_state': 'A County, X', 'year': 2023, 'lender_name': 'a'},
        {'county_state': 'Z County, X', 'year': 2024, 'lender_name': 'b'},
        {'county_state': 'A County, X', 'year': 2024, 'lender_name': 'c'},
        {'county_state': 'Z County, X', 'year': 2023, 'lender_name': 'd'},
        {'county_state': 'Z County, X', 'year': 2023, 'lender_name': 'e'},
    ]
    calls = []
    _fake_bq(monkeypatch, [{'county_state': c, 'geoid5': str(i)} for i, c in enumerate(counties)], list(rows), calls)
    out = execute_area_mortgage_query(template, counties, [2024, 2023])
    data_calls = [c for c in calls if 'UNNEST(@names)' not in c[0]]
    assert len(calls) == 2 and len(data_calls) == 1          # one lookup, one data query
    assert [(r['county_state'], r['year'], r['lender_name']) for r in out] == [
        ('Z County, X', 2024, 'b'), ('Z County, X', 2023, 'd'), ('Z County, X', 2023, 'e'),
        ('A County, X', 2024, 'c'), ('A County, X', 2023, 'a')]
    assert len(out) == len(rows)
