"""Calculation fixes of 2026-12-11: HHI band edges, income edges for corrected lenders,
BizSight zero denominators. Hand-made numbers, no network."""
import re
from pathlib import Path

import pandas as pd
import pytest

from justdata.shared.utils.hhi import hhi_concentration_label, hhi_level


@pytest.mark.parametrize('value,level', [(1499.99, 'low'), (1500, 'moderate'), (2500, 'moderate'),
                                         (2500.01, 'high'), (None, None)])
def test_hhi_band_edges(value, level):
    assert hhi_level(value) == level


def test_hhi_exactly_2500_is_moderate_in_every_app():
    from justdata.apps.bizsight.report_builder import calculate_hhi_by_year, hhi_from_amounts
    from justdata.apps.lendsight.report_builder.sections.concentration import calculate_mortgage_hhi_for_year
    from justdata.shared.analysis.narrative.glossary import hhi_band
    from justdata.shared.reporting.report_builder import calculate_hhi

    assert hhi_concentration_label(2500) == 'Moderate concentration'
    assert hhi_band(2500) == 'moderately concentrated'

    # Two lenders at 50 percent each = 5,000; shares of 70.71 and 70.71 are not possible, so
    # use four lenders at 25 percent (2,500 exactly).
    # LendSight (loan dollars by lender)
    df = pd.DataFrame({'year': [2024] * 4, 'lei': list('ABCD'), 'lender_name': list('ABCD'),
                       'total_loan_amount': [100.0] * 4})
    assert calculate_mortgage_hhi_for_year(df, 2024)['concentration_level'] == 'Moderate concentration'
    # shared report builder (BranchSight deposits)
    deposits = pd.DataFrame({'year': [2024] * 4, 'rssd': list('ABCD'), 'bank_name': list('ABCD'), 'total_deposits': [100.0] * 4})
    out = calculate_hhi(deposits)
    assert out['hhi'] == pytest.approx(2500) and out['concentration_level'] == 'Moderate concentration'
    # BizSight, classified on the unrounded index
    assert hhi_from_amounts({k: 100.0 for k in 'ABCD'}) == 2500.0
    disclosure = pd.DataFrame({'year': [2024] * 4, 'geoid5': ['24031'] * 4, 'lender_name': list('ABCD'),
                               'amt_under_100k': [100.0] * 4, 'amt_100k_250k': [0.0] * 4, 'amt_250k_1m': [0.0] * 4})
    row = calculate_hhi_by_year(disclosure, [2024])[0]
    assert row['concentration_level'] == 'Moderate concentration'


def test_bizsight_classifies_the_unrounded_hhi(monkeypatch):
    from justdata.apps.bizsight import report_builder as rb
    # An index of 2,500.004 shows as 2,500.00 but is above 2,500, so it is high.
    monkeypatch.setattr(rb, 'calculate_hhi_for_lenders',
                        lambda df, year, rounded=True: 2500.004 if not rounded else 2500.0)
    disclosure = pd.DataFrame({'year': [2024]})
    row = rb.calculate_hhi_by_year(disclosure, [2024])[0]
    assert row['hhi_value'] == 2500.0 and row['concentration_level'] == 'High concentration'


def test_corrected_income_flags_use_the_published_inclusive_edges():
    from justdata.shared.core.hmda_income_fix import corrected_hmda
    sql = corrected_hmda("justdata-ncrc.shared.de_hmda")
    p = "SAFE_DIVIDE((CASE"
    assert re.search(r"\* 100 <= 50\b", sql) and re.search(r"\* 100 > 50 AND", sql)
    assert re.search(r"\* 100 <= 80\b", sql) and re.search(r"\* 100 > 80 AND", sql)
    assert re.search(r"\* 100 <= 120\b", sql) and re.search(r"\* 100 > 120\b", sql)
    assert not re.search(r"\* 100 < 50\b|\* 100 >= 50\b|\* 100 < 80\b|\* 100 >= 120\b", sql)


def test_bizsight_state_and_national_shares_have_no_value_for_a_zero_denominator():
    from justdata.shared.utils.no_data import share
    assert share(5, 0) is None and share(0, 0) is None and share(5, 20) == 25.0
    source = (Path(__file__).parents[2] / 'justdata/apps/bizsight/core.py').read_text(encoding='utf-8')
    block = source[source.index('state_benchmarks = {\n') if 'state_benchmarks = {\n' in source
                   else source.index("state_benchmarks = {\r\n"):]
    assert not re.search(r"'pct_\w+': \((state|national)_\w+ / .* else 0\.0", block)
