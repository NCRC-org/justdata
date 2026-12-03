"""Fixes from Jay's review of the Atlanta Area Report (2026-12-03)."""

import pandas as pd
import pytest

from justdata.apps.dataexplorer.report_builder.lender_identity import (
    canonicalize_lenders,
    display_lender_type,
)
from justdata.apps.dataexplorer.report_builder.sections.lender_borrower_income import (
    create_lender_borrower_income_table,
)


def _rows():
    # United Wholesale Mortgage filed as United Shore Financial Services before 2025;
    # DHI's 2025 rows carry the pre-fix "Bank or Subsidiary" label.
    return pd.DataFrame([
        {'lei': 'UWM', 'year': 2023, 'lender_name': 'United Shore Financial Services', 'lender_type': 'Mortgage Company', 'total_originations': 7991},
        {'lei': 'UWM', 'year': 2024, 'lender_name': 'United Shore Financial Services', 'lender_type': 'Mortgage Company', 'total_originations': 9578},
        {'lei': 'UWM', 'year': 2025, 'lender_name': 'United Wholesale Mortgage', 'lender_type': 'Mortgage Company', 'total_originations': 11028},
        {'lei': 'DHI', 'year': 2023, 'lender_name': 'Dhi Mortgage Company', 'lender_type': 'Mortgage Company', 'total_originations': 1},
        {'lei': 'DHI', 'year': 2024, 'lender_name': 'Dhi Mortgage Company', 'lender_type': 'Mortgage Company', 'total_originations': 1},
        {'lei': 'DHI', 'year': 2025, 'lender_name': 'Dhi Mortgage Company', 'lender_type': 'Bank or Subsidiary', 'total_originations': 1},
        {'lei': 'A1', 'year': 2025, 'lender_name': 'First Bank', 'lender_type': 'Bank or Subsidiary', 'total_originations': 1},
        {'lei': 'A2', 'year': 2025, 'lender_name': 'First Bank', 'lender_type': 'Bank or Affiliate', 'total_originations': 1},
    ])


def test_renamed_lender_keeps_every_year_under_its_latest_name():
    out = canonicalize_lenders(_rows())
    uwm = out[out['lei'] == 'UWM']
    assert set(uwm['lender_name']) == {'United Wholesale Mortgage'}
    assert int(out.groupby('lender_name')['total_originations'].sum()['United Wholesale Mortgage']) == 7991 + 9578 + 11028


def test_one_type_per_lender_and_the_pre_fix_label_reads_as_bank_or_affiliate():
    out = canonicalize_lenders(_rows())
    assert set(out[out['lei'] == 'DHI']['lender_type']) == {'Mortgage Company'}
    assert display_lender_type(out[out['lei'] == 'DHI']) == 'Mortgage Company'
    assert display_lender_type(out[out['lei'] == 'A1']) == 'Bank or Affiliate'


def test_two_leis_with_one_name_stay_apart():
    out = canonicalize_lenders(_rows())
    names = set(out[out['lei'].isin(['A1', 'A2'])]['lender_name'])
    assert names == {'First Bank (LEI ...A1)', 'First Bank (LEI ...A2)'}


def test_income_not_reported_closes_the_bands_to_100():
    df = pd.DataFrame([{
        'lender_name': 'Freedom Mortgage', 'lender_type': 'Mortgage Company', 'total_originations': 100,
        'lmib_originations': 20, 'low_income_borrower_originations': 5, 'moderate_income_borrower_originations': 15,
        'middle_income_borrower_originations': 10, 'upper_income_borrower_originations': 10,
    }])
    row = create_lender_borrower_income_table(df, [2025]).iloc[0]
    bands = ['Low to Moderate Income Borrowers (%) (≤80% of AMFI)', 'Middle Income Borrowers (%) (>80% and ≤120% of AMFI)',
             'Upper Income Borrowers (%) (>120% of AMFI)', 'Income Not Reported (%)']
    assert row['Income Not Reported (%)'] == '60.0'
    assert sum(float(row[b]) for b in bands) == pytest.approx(100.0)


def test_hud_bands_add_to_100_for_atlanta():
    from justdata.apps.lendsight import hud_processor
    hud_processor._hud_cache = None
    data = hud_processor.load_hud_data()
    if not data:
        pytest.skip('HUD file not present')
    d = data['13121']  # Fulton County
    total = d['low_income_pct'] + d['moderate_income_pct'] + d['middle_income_pct'] + d['upper_income_pct']
    assert total == pytest.approx(100.0, abs=0.01)


def test_adult_age_groups_are_18_and_over():
    from justdata.shared.utils.census_adult_demographics import ADULT_AGE_VARS_ACS
    assert ADULT_AGE_VARS_ACS[0] == 'B01001_007E' and ADULT_AGE_VARS_ACS[18] == 'B01001_025E'
    assert ADULT_AGE_VARS_ACS[19] == 'B01001_031E' and ADULT_AGE_VARS_ACS[-1] == 'B01001_049E'
    assert len(ADULT_AGE_VARS_ACS) == 38
    src = open('justdata/shared/utils/census_historical_utils.py', encoding='utf-8').read()
    assert "f'P012{n:03d}' for n in list(range(7, 26)) + list(range(31, 50))" in src
    assert "f'P12_{n:03d}N' for n in list(range(7, 26)) + list(range(31, 50))" in src


def test_acs_release_comes_from_one_setting():
    from justdata.shared.utils import acs_vintage
    from justdata.shared.utils.census_adult_demographics import get_most_recent_acs_year
    assert get_most_recent_acs_year() == acs_vintage.ACS5_LATEST_YEAR == 2024
    assert acs_vintage.acs5_period_label() == '2020 to 2024'
    assert acs_vintage.acs5_attempt_years() == [2024, 2023]


def test_report_page_leaves_out_the_all_lender_tables():
    from justdata.apps.dataexplorer.blueprint import ALL_LENDERS_KEY, _page_report_data
    result = {'report_data': {'section3': {'by_purpose': {}}, ALL_LENDERS_KEY: {'all': {'loans_by_race_ethnicity': [{}] * 900}}}}
    page = _page_report_data(result)
    assert ALL_LENDERS_KEY not in page and 'section3' in page
    assert ALL_LENDERS_KEY in result['report_data']  # still stored for the Excel route


def test_tract_population_lookup_uses_the_app_service_account(monkeypatch):
    """Only the per-app service accounts can read justdata-ncrc.shared, so the
    lookup must pass app_name (it fell back to tract counts on Cloud Run)."""
    import justdata.shared.utils.bigquery_client as bq
    from justdata.apps.lendsight.report_builder.sections.income_tracts import get_tract_population_data_for_counties
    seen = {}

    class FakeJob:
        def result(self):
            return []

    class FakeClient:
        def query(self, sql, job_config=None):
            return FakeJob()

    def fake_client(project_id=None, app_name=None):
        seen['app_name'] = app_name
        return FakeClient()

    monkeypatch.setattr(bq, 'get_bigquery_client', fake_client)
    df = pd.DataFrame({'state_fips': [2], 'county_fips': [20]})
    get_tract_population_data_for_counties(df)
    assert seen['app_name'] == 'lendsight'
    get_tract_population_data_for_counties(df, app_name='dataexplorer')
    assert seen['app_name'] == 'dataexplorer'
