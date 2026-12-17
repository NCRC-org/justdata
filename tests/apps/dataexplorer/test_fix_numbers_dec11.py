"""Calculation fixes of 2026-12-11: B25032 rows, loan cost weights, pooled burden rates,
loan purpose union. Hand-made numbers, no network."""
import pandas as pd
import pytest

from justdata.apps.dataexplorer.report_builder import queries
from justdata.apps.dataexplorer.report_builder.sections.housing_costs import create_housing_costs_table
from justdata.apps.dataexplorer.report_builder.sections.housing_units import create_housing_units_table
from justdata.apps.dataexplorer.report_builder.sections.loan_costs import (
    create_lender_loan_costs_table, create_loan_costs_table)


# ACS B25032 as the Census labels it: 003-006 owner 1 detached, 1 attached, 2, 3-4;
# 014-017 renter in the same order (002 and 013 are the owner and renter totals).
B25032 = {
    'B25032_002E': '160', 'B25032_013E': '90',
    'B25032_003E': '100', 'B25032_004E': '20', 'B25032_005E': '5', 'B25032_006E': '5',
    'B25032_014E': '10', 'B25032_015E': '10', 'B25032_016E': '20', 'B25032_017E': '30',
}
B25024 = {'B25024_002E': '300', 'B25024_003E': '50', 'B25024_004E': '40', 'B25024_005E': '30',
          'B25024_006E': '10', 'B25024_007E': '20', 'B25024_008E': '30', 'B25024_009E': '40',
          'B25024_010E': '50', 'B25001_001E': '1000'}


def _fake_census(url, params, **kwargs):
    names = params['get'].split(',')
    values = {**B25024, **B25032}
    return [names, [values.get(n, 'x' if n == 'NAME' else '0') for n in names]]


@pytest.fixture
def housing(monkeypatch):
    monkeypatch.setattr(queries, '_census_api_request_with_retry', _fake_census)
    monkeypatch.setattr(queries.time, 'sleep', lambda s: None)
    return queries.fetch_acs_housing_data(['24031'], api_key='k')


def test_b25032_owner_and_renter_rows_and_5_plus(housing):
    period = housing['24031']['time_periods']['acs_2016_2020']
    assert period['owner_occupied_1_detached'] == 100 and period['owner_occupied_3_4'] == 5
    assert period['occupied_1_detached'] == 110 and period['occupied_3_4'] == 35
    table = create_housing_units_table(housing, ['24031'])
    row = next(r for r in table if r['time_period'] == 'acs_2016_2020')
    assert row['pct_1_4_owner_occupied'] == pytest.approx(130 / 200 * 100)   # old rows gave 52.9
    # 5+ is 5-9, 10-19, 20-49 and 50+ (100 of 1,000); the old residual also held boats and RVs
    assert row['pct_5_plus_units'] == pytest.approx(10.0)


def _county(owner_pct, owners, renter_pct=0, renters=0, with_counts=False):
    d = {'year': '2024 ACS', 'total_occupied_units': owners + renters, 'owner_occupied_units': owners,
         'median_home_value': 100, 'median_owner_costs': 100, 'median_rent': 100,
         'median_household_income': 100, 'owner_cost_burden_pct': owner_pct, 'rental_burden_pct': renter_pct}
    if with_counts:
        d.update(owner_burdened_households=round(owner_pct * owners / 100), owner_burden_base=owners,
                 renter_burdened_households=round(renter_pct * renters / 100), renter_burden_base=renters)
    return d


@pytest.mark.parametrize('with_counts', [True, False])
def test_burden_rates_are_pooled_not_medians(with_counts):
    data = {'01001': {'time_periods': {'acs_recent': _county(10, 100, 10, 100, with_counts)}},
            '01003': {'time_periods': {'acs_recent': _county(100, 1, 100, 1, with_counts)}}}
    for p in ('acs_2006_2010', 'acs_2016_2020'):
        for g in data.values():
            g['time_periods'][p] = g['time_periods']['acs_recent']
    row = create_housing_costs_table(data, ['01001', '01003'])[-1]
    assert row['owner_cost_burden_pct'] == pytest.approx(11 / 101 * 100)   # 10.89; a median gave 10.0
    assert row['rental_burden_pct'] == pytest.approx(11 / 101 * 100)


def test_loan_cost_averages_count_only_loans_that_report_the_value():
    # Audit example: row A has 100 loans, 10 report an interest rate averaging 5%;
    # row B has 100 loans, 90 report an average of 7%. All-loan weights give 6.0;
    # reporting-loan weights give (10*5 + 90*7) / 100 = 6.8.
    df = pd.DataFrame({
        'year': [2024, 2024], 'lei': ['A', 'B'], 'total_originations': [100, 100],
        'avg_property_value': [300000.0, 400000.0], 'property_value_count': [100, 100],
        'avg_loan_amount': [200000.0, 300000.0], 'loan_amount_count': [100, 100],
        'avg_interest_rate': [5.0, 7.0], 'interest_rate_count': [10, 90],
        'avg_total_loan_costs': [1000.0, 2000.0], 'total_loan_costs_count': [100, 100],
        'avg_origination_charges': [500.0, 600.0], 'origination_charges_count': [100, 100],
        # down payment only where both value and amount are reported: 20 loans at 90,000, 80 at 100,000
        'avg_downpayment_equity': [90000.0, 100000.0], 'downpayment_equity_count': [20, 80],
    })
    table = create_loan_costs_table(df, [2024]).set_index('Metric')
    assert table.loc['Interest Rate', '2024'] == '6.80%'
    assert table.loc['Downpayment/Equity', '2024'] == '$98,000'
    lender = create_lender_loan_costs_table(df.assign(lender_name='X'), 2024)
    assert lender.iloc[0]['Interest Rate'] == '6.80%'


def test_loan_cost_without_counts_still_works():
    """The summary-table path has no count columns: weights stay the loan counts."""
    df = pd.DataFrame({'year': [2024, 2024], 'lei': ['A', 'B'], 'total_originations': [100, 300],
                       'avg_property_value': [300000.0, 400000.0], 'avg_loan_amount': [200000.0, 300000.0],
                       'avg_interest_rate': [5.0, 7.0], 'avg_total_loan_costs': [1000.0, 2000.0],
                       'avg_origination_charges': [500.0, 600.0]})
    table = create_loan_costs_table(df, [2024]).set_index('Metric')
    assert table.loc['Interest Rate', '2024'] == '6.50%'


def test_peer_rows_and_pushdown_weight_by_reporting_loans():
    from justdata.apps.dataexplorer.lender_analysis.peer_rows import PeerRowFolder
    folder = PeerRowFolder()
    base = {'year': 2024, 'loan_purpose': '1', 'tract_minority_population_percent': 10.0}
    folder.add([dict(base, total_originations=100, avg_interest_rate=5.0, interest_rate_count=10),
                dict(base, total_originations=100, avg_interest_rate=7.0, interest_rate_count=90)])
    out = folder.rows()[0]
    assert out['avg_interest_rate'] == pytest.approx(6.8) and out['interest_rate_count'] == 100

    from justdata.apps.dataexplorer.lender_analysis import pushdown
    sql = pushdown._wrap('SELECT 1', ['year'], ['interest_rate_count'], ['avg_interest_rate'], band=False)
    assert 'SUM(IFNULL(avg_interest_rate, 0) * interest_rate_count), SUM(IF(avg_interest_rate IS NULL, 0, interest_rate_count))' in sql


def test_mortgage_template_all_purposes_is_the_union_of_listed_codes():
    from pathlib import Path
    import justdata.apps.lendsight as ls
    root = Path(ls.__file__).parent / 'sql_templates'
    for name in ('mortgage_report.sql', 'county_summary_query.sql', 'tract_summary_query.sql',
                 'state_hhi_lender_amounts.sql'):
        sql = (root / name).read_text(encoding='utf-8')
        assert "@loan_purpose = 'all' AND" in sql and "IN ('1','31','32','2','4')" in sql, name
        assert "@loan_purpose = 'all'\n" not in sql.replace('\r', ''), name
    mr = (root / 'mortgage_report.sql').read_text(encoding='utf-8')
    for col in ('loan_amount_count', 'property_value_count', 'interest_rate_count',
                'total_loan_costs_count', 'origination_charges_count', 'avg_downpayment_equity',
                'downpayment_equity_count'):
        assert f' as {col}' in mr


def test_lendsight_summary_all_purposes_filter_excludes_code_5(monkeypatch):
    import inspect
    from justdata.apps.lendsight import data_utils
    src = inspect.getsource(data_utils)
    assert 'purpose_filter = "1=1"' not in src


def test_owner_burden_rows_are_the_30_percent_and_over_bands():
    """B25091: _008 to _011 (with a mortgage) and _019 to _022 (without) are 30% or more;
    _007 and _018 are 25.0 to 29.9 percent and must not be counted."""
    from justdata.apps.dataexplorer.report_builder import queries
    assert queries.OWNER_BURDEN_ROWS == (8, 9, 10, 11, 19, 20, 21, 22)
    assert 7 not in queries.OWNER_BURDEN_ROWS and 18 not in queries.OWNER_BURDEN_ROWS
