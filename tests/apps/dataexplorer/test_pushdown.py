"""The Lender Report aggregates its HMDA rows inside BigQuery (pushdown.py).

These tests cover the SQL builder (no BigQuery needed) and check that a report built
from rows folded the way the SQL folds them equals the report built from raw tract rows.
The live comparison against BigQuery is scripts/dataexplorer/lender_pushdown_parity.py.
"""
import math
import random
import re

import pandas as pd
import pytest

from justdata.apps.dataexplorer import lender_report_builder as lrb
from justdata.apps.dataexplorer.lender_analysis import pushdown
from justdata.apps.dataexplorer.lender_analysis.peer_rows import PeerRowFolder, minority_quartile_for

# Cutoffs the tests use for every area in place of the census file's (BigQuery computes the real ones).
TEST_CUTOFFS = {'q25': 20.0, 'q50': 50.0, 'q75': 80.0}


def quartile_of(share):
    return minority_quartile_for(share, TEST_CUTOFFS) if share is None or share == share and 0 <= share <= 100 else None
from justdata.apps.lendsight.core import load_sql_template

FILTERS = {'action_taken': ['1'], 'occupancy': ['1'], 'total_units': ['1', '2', '3', '4'],
           'construction': ['1'], 'exclude_reverse_mortgages': True}


@pytest.fixture(scope='module')
def template():
    return load_sql_template()


def _sum_cols(template):
    return pushdown.aggregate_columns(template)


# ---------- SQL builder ----------

def test_quartile_case_has_the_same_rule_as_the_python_mirror():
    """Ties go to the lower group, as in LendSight, in SQL and in the Python stand-in alike."""
    arms = re.findall(r"WHEN a\.share <= q\.(q\d\d) THEN '(\w+)'", pushdown.MINORITY_QUARTILE_SQL)
    assert arms == [('q25', 'low'), ('q50', 'moderate'), ('q75', 'middle')]
    assert "ELSE 'high'" in pushdown.MINORITY_QUARTILE_SQL
    cut = {'q25': 10.0, 'q50': 20.0, 'q75': 30.0}
    assert [minority_quartile_for(v, cut) for v in (0, 10, 10.01, 20, 25, 30, 31, None)] == \
        ['low', 'low', 'moderate', 'moderate', 'middle', 'middle', 'high', None]
    assert minority_quartile_for(5, None) is None


def test_the_quartile_query_keeps_every_loan_and_uses_each_area_and_year():
    """Codex's method review, 2026-12-17: LEFT JOINs so unmatched loans stay in every total, one census row per
    year and tract so nothing is counted twice, the state nonmetro area for tracts outside a metro, the
    loan's own year, and only populated tracts with a share from 0 to 100 in the cutoffs."""
    sql = pushdown.subject_query(load_sql_template(), FILTERS)
    assert sql.count('LEFT JOIN') == 2 and 'INNER JOIN' not in sql.upper().replace('LEFT JOIN', '')
    assert 'GROUP BY y, geoid' in sql and 'IN UNNEST(@years)' in sql
    assert "CONCAT(SUBSTR(geoid, 1, 2), '-99999')" in sql
    assert 'PARTITION BY y, area' in sql and 'persons > 0' in sql and "NOT ENDS_WITH(geoid, '999999')" in sql
    assert 'share BETWEEN 0 AND 100' in sql
    for table in pushdown.CENSUS_YEAR_TABLES:
        assert table in sql
    assert 'a.y = CAST(tract_rows.year AS INT64)' in sql and "LPAD(CAST(tract_rows.tract_code AS STRING), 11, '0')" in sql
    assert 'census' not in pushdown.all_metros_query(load_sql_template(), FILTERS)

def test_trailing_order_by_is_stripped_only_at_the_end():
    sql = "SELECT a FROM t WHERE x = 1 GROUP BY 1\nORDER BY lender_name, county_state, year, tract_code, h.loan_purpose"
    assert pushdown.strip_trailing_order_by(sql).endswith('GROUP BY 1')
    inner = "SELECT ARRAY_AGG(x ORDER BY y) AS z FROM t"
    assert pushdown.strip_trailing_order_by(inner) == inner


def test_template_columns_are_found_without_picking_up_the_income_correction(template):
    names = pushdown.select_list_columns(template)
    assert 'total_originations' in names and 'avg_income' in names and 'zero_income_originations' in names
    # The monthly income correction aliases income and borrower flags in the FROM clause.
    assert 'income' not in names and 'is_lmib' not in names


def test_every_aggregate_column_is_in_every_peer_and_subject_query(template):
    sums, avgs = _sum_cols(template)
    for column in ['hispanic_originations', 'lmib_originations', 'mmct_originations',
                   'zero_income_originations', 'no_income_originations', 'unplaced_income_originations',
                   'income_reported_originations', 'lmib_reported_originations',
                   'low_income_borrower_reported_originations', 'upper_income_borrower_reported_originations',
                   'total_loan_amount', 'loans_with_demographic_data']:
        assert column in sums, column
    assert avgs == ['avg_loan_amount', 'avg_property_value', 'avg_interest_rate',
                    'avg_total_loan_costs', 'avg_origination_charges', 'avg_downpayment_equity', 'avg_income']
    for sql in (pushdown.peer_query(template, FILTERS), pushdown.subject_query(template, FILTERS),
                pushdown.subject_query(template, FILTERS, by_county=True)):
        for column in sums:
            assert f'SUM({column}) AS {column}' in sql, column
        for column in avgs:
            w = column[len('avg_'):] + '_count'
            w = w if w in sums else 'total_originations'
            assert (f'SAFE_DIVIDE(SUM(IFNULL({column}, 0) * {w}), '
                    f'SUM(IF({column} IS NULL, 0, {w}))) AS {column}') in sql, column
        assert 'SUM(total_originations) AS total_originations' in sql
        assert 'ORDER BY lender_name' not in sql
        assert sql.startswith('WITH tract_rows AS (')


def test_sql_aggregation_columns_match_what_the_folder_sums(template):
    """The columns the SQL sums or averages are the ones PeerRowFolder sums or averages."""
    sums, avgs = _sum_cols(template)
    row = {c: 1 for c in pushdown.select_list_columns(template)}
    row.update({'year': 2024, 'loan_purpose': '1', 'minority_quartile': 'low'})
    folder = PeerRowFolder()
    folder.add([row])
    out = set(folder.rows()[0]) - {'year', 'loan_purpose', 'minority_quartile', 'total_originations'}
    assert out == set(sums) | set(avgs)


def test_counties_leads_and_years_are_parameters_not_text(template):
    sql = pushdown.peer_query(template, FILTERS)
    assert 'h.geoid5 IN UNNEST(@geoids)' in sql and 'h.lei IN UNNEST(@leis)' in sql
    assert 'h.activity_year IN UNNEST(@years)' in sql
    assert not re.search(r'@(county|year)\b', sql)
    assert 'justdata-ncrc.dataexplorer.de_hmda' in sql  # the monthly income correction wraps this table
    params = pushdown.query_params(years=[2023, 2024], loan_purpose='all',
                                   geoids=['01001', "09'110"], leis=["A'B", 'C'], subject_lei='X')
    by_name = {p.name: p for p in params}
    assert by_name['geoids'].values == ['01001', "09'110"]   # no escaping needed in a parameter
    assert by_name['leis'].values == ["A'B", 'C'] and by_name['years'].values == [2023, 2024]
    assert by_name['loan_purpose'].value == 'all' and by_name['subject_lei'].value == 'X'
    assert "09'110" not in sql


def test_subject_query_groups_by_county_only_when_asked(template):
    plain = pushdown.subject_query(template, FILTERS)
    county = pushdown.subject_query(template, FILTERS, by_county=True)
    assert 'h.lei = @subject_lei' in plain and 'h.geoid5 IN UNNEST(@geoids)' in plain
    assert plain.rstrip().endswith('GROUP BY 1, 2, 3\nORDER BY 1, 2, 3')
    assert county.rstrip().endswith('GROUP BY 1, 2, 3, 4\nORDER BY 1, 2, 3, 4')
    assert re.search(r'SELECT\n  year,\n  loan_purpose,\n  geoid5,\n  CASE', county)


def test_all_metros_query_has_no_county_filter_and_four_columns(template):
    sql = pushdown.all_metros_query(template, FILTERS)
    assert 'WHERE h.lei = @subject_lei' in sql and 'UNNEST(@geoids)' not in sql
    outer = sql.split('FROM tract_rows')[0].split(')\nSELECT\n')[-1]
    assert [c.strip() for c in outer.split(',\n')] == [
        'geoid5', 'year', 'loan_purpose', 'SUM(total_originations) AS total_originations']
    assert 'GROUP BY 1, 2, 3' in sql


def test_wizard_filters_still_reach_the_inner_query(template):
    sql = pushdown.peer_query(template, dict(FILTERS, action_taken=['1', '2'], loan_type=['2']))
    assert "h.action_taken IN ('1', '2')" in sql and "h.loan_type = '2'" in sql


def test_a_template_without_the_county_filter_is_refused(template):
    with pytest.raises(ValueError):
        pushdown.peer_query(template.replace('WHERE h.county_state = @county', 'WHERE 1=1'), FILTERS)


def test_leftover_parameter_guard_fires_on_year_and_county_but_not_on_years(template):
    """The guard is a real word boundary: @year / @county left in the SQL raise, @years does not."""
    guard = re.compile(r'@(county|year)\b')
    assert guard.search('AND h.x = @year') and guard.search('= @county')
    assert not guard.search('IN UNNEST(@years)')
    marker = "-- Not reverse mortgages"
    assert marker in template
    left_over = template.replace(marker, marker + "\n    AND h.other_year = @year", 1)
    with pytest.raises(ValueError, match='parameters this builder does not fill'):
        pushdown.peer_query(left_over, FILTERS)
    ok = template.replace(marker, marker + "\n    AND h.other_year IN UNNEST(@years)", 1)
    assert 'UNNEST(@years)' in pushdown.peer_query(ok, FILTERS)


def test_no_control_characters_in_the_files_this_package_wrote():
    """A backspace once replaced a regex \\b. Scan the new and edited source for control characters."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[3]
    for rel in ['justdata/apps/dataexplorer/lender_analysis/pushdown.py',
                'justdata/apps/dataexplorer/lender_analysis/filters.py',
                'justdata/apps/dataexplorer/lender_analysis/peer_rows.py',
                'justdata/apps/dataexplorer/lender_analysis/core.py',
                'tests/apps/dataexplorer/test_pushdown.py',
                'tests/apps/dataexplorer/test_lender_run_failures.py',
                'tests/apps/dataexplorer/test_lender_filter_validation.py']:
        data = (root / rel).read_bytes()
        bad = [i for i, b in enumerate(data) if (b < 32 and b not in (9, 10, 13))]
        assert not bad, f'{rel} has control characters at {bad[:5]}'


# ---------- template parsing fails loudly ----------

def _sel(select_list, tail='FROM t h\nWHERE h.county_state = @county'):
    return f"SELECT\n{select_list}\n{tail}"


BASE_LIST = """    h.activity_year as year,
    h.geoid5,
    h.tract_code,
    h.tract_minority_population_percent,
    h.loan_purpose,
    COUNT(*) as total_originations,
    COUNTIF(h.is_black) as black_originations,
    SUM(h.loan_amount) as total_loan_amount,
    COUNTIF(h.has_demographic_data) as loans_with_demographic_data,
    AVG(h.income) as avg_income"""


def test_two_aliases_on_one_line_are_both_found():
    sql = _sel(BASE_LIST.replace("COUNTIF(h.is_black) as black_originations,",
                                 "COUNTIF(h.is_black) as black_originations, COUNTIF(h.is_asian) as asian_originations,"))
    sums, avgs = pushdown.aggregate_columns(sql)
    assert 'black_originations' in sums and 'asian_originations' in sums and avgs == ['avg_income']


def test_multi_line_cast_is_one_item():
    sql = _sel(BASE_LIST.replace("AVG(h.income) as avg_income",
                                 "AVG(CAST(h.income\n        AS FLOAT64)) as avg_income,\n    CAST(h.county_code\n      AS STRING) as county_code"))
    names = pushdown.select_list_columns(sql)
    assert 'avg_income' in names and 'county_code' in names and 'FLOAT64' not in names and 'STRING' not in names
    assert pushdown.aggregate_columns(sql)[1] == ['avg_income']


def test_subquery_with_its_own_from_in_the_select_list_does_not_end_the_list_early():
    sql = _sel(BASE_LIST + ",\n    (SELECT COUNT(*)\n       FROM other o\n       WHERE o.id = h.id) as peer_originations,\n"
               "    AVG(h.interest_rate) as avg_interest_rate")
    sums, avgs = pushdown.aggregate_columns(sql)
    assert 'peer_originations' in sums and 'avg_interest_rate' in avgs


def test_a_trailing_limit_is_refused():
    with pytest.raises(pushdown.PushdownTemplateError, match='LIMIT'):
        pushdown.strip_trailing_order_by("SELECT a FROM t ORDER BY a LIMIT 10")
    with pytest.raises(pushdown.PushdownTemplateError, match='LIMIT'):
        pushdown.lender_aggregate_sql(_sel(BASE_LIST) + "\nGROUP BY 1\nLIMIT 5")
    # A LIMIT inside a subquery is fine.
    assert pushdown.strip_trailing_order_by("SELECT (SELECT x FROM t LIMIT 1) FROM u ORDER BY 1") \
        == "SELECT (SELECT x FROM t LIMIT 1) FROM u"


def test_a_missing_group_column_or_unknown_column_raises():
    with pytest.raises(pushdown.PushdownTemplateError, match='missing'):
        pushdown.aggregate_columns(_sel(BASE_LIST.replace("h.geoid5,", "")))
    with pytest.raises(pushdown.PushdownTemplateError, match='do not know|does not know'):
        pushdown.aggregate_columns(_sel(BASE_LIST + ",\n    SUM(h.x) as mystery_total"))


def test_todays_template_parses_to_35_summed_and_7_averaged_columns(template):
    sums, avgs = pushdown.aggregate_columns(template)
    assert (len(sums), len(avgs)) == (35, 7)


def test_column_kind_is_the_rule_the_folder_uses(template):
    from justdata.apps.dataexplorer.lender_analysis.peer_rows import column_kind
    assert column_kind('total_originations') == 'weight' and column_kind('avg_income') == 'avg'
    assert column_kind('zero_income_originations') == 'sum' and column_kind('total_loan_amount') == 'sum'
    assert column_kind('lei') == 'drop' and column_kind('year') == 'group' and column_kind('mystery') is None


# ---------- query runner: cancel on failure ----------

class _FakeJob:
    def __init__(self, error=None):
        self.error, self.cancelled, self.total_bytes_billed = error, False, 123

    def result(self, timeout=None):
        if self.error:
            raise self.error
        return iter([])

    def cancel(self):
        self.cancelled = True


class _FakeClient:
    def __init__(self, job=None, query_error=None):
        self.job, self.query_error = job, query_error

    def query(self, sql, job_config=None):
        if self.query_error:
            raise self.query_error
        return self.job


@pytest.mark.parametrize('error', [TimeoutError('timed out'), RuntimeError('boom')])
def test_a_failed_or_timed_out_job_is_cancelled_and_names_its_query(error):
    job = _FakeJob(error)
    with pytest.raises(pushdown.QueryFailed) as info:
        pushdown.run_query(_FakeClient(job), 'SELECT 1', [], label='peers')
    assert job.cancelled and info.value.label == 'peers' and 'peers' in str(info.value)


def test_an_error_when_submitting_the_query_carries_the_label():
    with pytest.raises(pushdown.QueryFailed, match='subject lender'):
        pushdown.run_query(_FakeClient(query_error=RuntimeError('bad sql')), 'SELECT 1', [], label='subject lender')


def test_a_good_job_returns_rows_and_stats():
    rows, stats = pushdown.run_query(_FakeClient(_FakeJob()), 'SELECT 1', [], label='x')
    assert rows == [] and stats['bytes_billed'] == 123 and stats['label'] == 'x'
    assert pushdown.QUERY_TIMEOUT_SECONDS == 120


# ---------- report equality: raw tract rows vs rows folded the way the SQL folds them ----------

COUNT_COLUMNS = [
    'hispanic_originations', 'black_originations', 'asian_originations', 'white_originations',
    'native_american_originations', 'hopi_originations', 'multi_racial_originations',
    'lmib_originations', 'low_income_borrower_originations', 'moderate_income_borrower_originations',
    'middle_income_borrower_originations', 'upper_income_borrower_originations',
    'lmict_originations', 'low_income_tract_originations', 'moderate_income_tract_originations',
    'middle_income_tract_originations', 'upper_income_tract_originations', 'mmct_originations',
    'zero_income_originations', 'income_reported_originations', 'loans_with_demographic_data',
]
AVG_COLUMNS = ['avg_loan_amount', 'avg_property_value', 'avg_interest_rate',
               'avg_total_loan_costs', 'avg_origination_charges', 'avg_downpayment_equity', 'avg_income']
PERCENTS = [None, float('nan'), 0.0, 5.0, 19.99, 20.0, 35.0, 49.99, 50.0, 64.0, 79.99, 80.0, 99.0, 100.0, 104.0, -1.0]
GEOIDS = ['01001', '01003', '01005', '09110', '09120', '13121']


def _raw_rows(seed, n):
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        total = rng.randint(1, 40)
        row = {'lei': 'SUBJECT', 'lender_name': 'Subject Bank', 'year': rng.choice([2023, 2024, 2025]),
               'county_code': '00000', 'geoid5': rng.choice(GEOIDS), 'tract_code': f'{i:06d}',
               'tract_minority_population_percent': (share := rng.choice(PERCENTS)),
               'minority_quartile': quartile_of(share),
               'loan_purpose': rng.choice(['1', '31', '32', '2', '4']),
               'total_originations': total, 'total_loan_amount': rng.randint(10000, 900000)}
        for c in COUNT_COLUMNS:
            row[c] = rng.randint(0, total)
        for c in AVG_COLUMNS:
            row[c] = None if rng.random() < 0.25 else rng.uniform(1, 500000)
            if c != 'avg_income':
                # loans that report the value: none when the average is missing
                row[c[len('avg_'):] + '_count'] = 0 if row[c] is None else rng.randint(1, total)
        rows.append(row)
    return rows


def sql_fold(rows, dims):
    """What the wrapper query does: group by dims (with the minority quartile), sum counts, weight averages."""
    df = pd.DataFrame(rows)
    sums = [c for c in df.columns if (c.endswith('_originations') and c != 'total_originations')
            or c.endswith('_count') or c in ('total_loan_amount', 'loans_with_demographic_data')]
    weight = {c: (c[len('avg_'):] + '_count' if c[len('avg_'):] + '_count' in df.columns else 'total_originations')
              for c in AVG_COLUMNS}
    for c in AVG_COLUMNS:
        df[c + '_w'] = df[c].fillna(0) * df[weight[c]]
        df[c + '_d'] = df[weight[c]].where(df[c].notna(), 0)
    agg = {'total_originations': 'sum', **{c: 'sum' for c in sums}, **{c + '_w': 'sum' for c in AVG_COLUMNS},
           **{c + '_d': 'sum' for c in AVG_COLUMNS}}
    grouped = df.groupby(dims, dropna=False).agg(agg).reset_index()
    for c in AVG_COLUMNS:
        grouped[c] = grouped[c + '_w'] / grouped[c + '_d'].where(grouped[c + '_d'] != 0)
        del grouped[c + '_w'], grouped[c + '_d']
    return grouped.to_dict('records')


def _same(a, b, path='report'):
    if isinstance(a, dict):
        assert isinstance(b, dict) and set(a) == set(b), f'{path} keys {set(a) ^ set(b)}'
        for k in a:
            _same(a[k], b[k], f'{path}.{k}')
    elif isinstance(a, (list, tuple)):
        assert isinstance(b, (list, tuple)) and len(a) == len(b), f'{path} length'
        for i, (x, y) in enumerate(zip(a, b)):
            _same(x, y, f'{path}[{i}]')
    elif isinstance(a, float) or isinstance(b, float):
        na = a is None or (isinstance(a, float) and math.isnan(a))
        nb = b is None or (isinstance(b, float) and math.isnan(b))
        assert na == nb, f'{path}: {a!r} vs {b!r}'
        if not na:
            assert math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9), f'{path}: {a!r} vs {b!r}'
    else:
        assert a == b, f'{path}: {a!r} vs {b!r}'


@pytest.fixture
def fake_cbsa(monkeypatch):
    """The top metros table looks counties up in BigQuery. Serve a fixed mapping instead."""
    import justdata.shared.utils.bigquery_client as bq
    monkeypatch.setattr(bq, 'get_bigquery_client', lambda *a, **k: object())
    mapping = {'01001': ('10001', 'Alpha, AL'), '01003': ('10001', 'Alpha, AL'), '01005': ('20002', 'Beta, AL'),
               '09110': ('30003', 'Gamma, CT'), '09120': ('99999', 'Rural CT'), '13121': ('40004', 'Delta, GA')}

    def fake_execute(client, sql, *a, **k):
        return [{'cbsa_code': c, 'cbsa_name': n, 'geoid5': g} for g, (c, n) in mapping.items()
                if c != '99999' and f"'{g}'" in sql]
    monkeypatch.setattr(bq, 'execute_query', fake_execute)


def _report(subject, peers, all_metros, scope=None, counties=None):
    return lrb.build_lender_report(
        subject_hmda_data=subject, peer_hmda_data=peers,
        lender_info={'name': 'Subject Bank', 'lei': 'SUBJECT'}, years=[2023, 2024, 2025],
        census_data={}, historical_census_data={}, hud_data={}, progress_tracker=None,
        action_taken=['1'], all_metros_data=all_metros, geography_scope=scope, selected_counties=counties)


def _peer_raw():
    rows = _raw_rows(21, 1500)
    for r in rows:
        r['lei'] = 'PEER'
    return rows


def _metros_folded(rows):
    df = pd.DataFrame(rows)
    return df.groupby(['geoid5', 'year', 'loan_purpose'], dropna=False)['total_originations'].sum().reset_index().to_dict('records')


def test_report_from_folded_rows_equals_report_from_raw_rows(fake_cbsa):
    subject, peers = _raw_rows(5, 1500), _peer_raw()
    raw = _report(subject, peers, subject)
    folded = _report(sql_fold(subject, ['year', 'loan_purpose', 'minority_quartile']),
                     sql_fold(peers, ['year', 'loan_purpose', 'minority_quartile']),
                     _metros_folded(subject))
    _same(raw, folded)
    assert raw['top_metros'] and raw['section2']['by_purpose']['purchase']['loans_by_neighborhood_demographics']


def test_custom_geography_county_view_needs_county_on_the_subject_rows(fake_cbsa):
    subject, peers = _raw_rows(8, 1200), _peer_raw()
    counties = [{'geoid5': g, 'name': f'County {g}'} for g in GEOIDS + ['99999']]
    raw = _report(subject, peers, subject, scope='custom', counties=counties)
    folded = _report(
        sql_fold(subject, ['year', 'loan_purpose', 'geoid5', 'minority_quartile']),
        sql_fold(peers, ['year', 'loan_purpose', 'minority_quartile']),
        _metros_folded(subject), scope='custom', counties=counties)
    _same(raw, folded)
    assert raw['top_counties']['rows']


def test_top_metros_fallback_uses_subject_rows_with_county(fake_cbsa):
    subject, peers = _raw_rows(9, 1200), _peer_raw()
    raw = _report(subject, peers, None)
    folded = _report(sql_fold(subject, ['year', 'loan_purpose', 'geoid5', 'minority_quartile']),
                     sql_fold(peers, ['year', 'loan_purpose', 'minority_quartile']), None)
    _same(raw, folded)
    assert raw['top_metros']


def test_neighborhood_table_no_longer_needs_a_tract_code_column(fake_cbsa):
    subject, peers = _raw_rows(5, 800), _peer_raw()
    with_tract = _report(subject, peers, subject)
    folded_subject = sql_fold(subject, ['year', 'loan_purpose', 'minority_quartile'])
    assert 'tract_code' not in folded_subject[0]
    without = _report(folded_subject, peers, subject)
    assert without['section2']['by_purpose']['purchase']['loans_by_neighborhood_demographics']
    _same(with_tract['section2']['by_purpose']['purchase']['loans_by_neighborhood_demographics'],
          without['section2']['by_purpose']['purchase']['loans_by_neighborhood_demographics'])
