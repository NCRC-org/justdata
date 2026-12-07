"""Borrower income shares over loans with income above zero (Jay, 2026-12-07)."""
import pandas as pd

from justdata.apps.lendsight.report_builder.income_base import (
    INCOME_METHOD_SENTENCE, exclusion_note, use_reported_income)
from justdata.apps.lendsight.report_builder.sections.income_borrowers import create_income_borrowers_table
from justdata.apps.lendsight.report_builder.sections.top_lenders import create_top_lenders_detailed_table


def row(lei, name, total, low, mod, mid, up, zero=0, blank=0, unplaced=0, year=2025):
    """One lender's loans. de_hmda counts zero-income loans as low income."""
    reported = low + mod + mid + up
    return {
        'lei': lei, 'year': year, 'county_code': '48029', 'county_state': 'Bexar County, Texas', 'geoid5': '48029',
        'lender_name': name, 'lender_type': 'Mortgage Company', 'total_originations': total,
        'hispanic_originations': 0, 'black_originations': 0, 'asian_originations': 0, 'white_originations': total,
        'native_american_originations': 0, 'hopi_originations': 0, 'multi_racial_originations': 0,
        'loans_with_demographic_data': total,
        'lmib_originations': low + mod + zero, 'low_income_borrower_originations': low + zero,
        'moderate_income_borrower_originations': mod, 'middle_income_borrower_originations': mid,
        'upper_income_borrower_originations': up,
        'income_reported_originations': reported, 'lmib_reported_originations': low + mod,
        'low_income_borrower_reported_originations': low, 'moderate_income_borrower_reported_originations': mod,
        'middle_income_borrower_reported_originations': mid, 'upper_income_borrower_reported_originations': up,
        'zero_income_originations': zero, 'no_income_originations': blank, 'unplaced_income_originations': unplaced,
        'lmict_originations': 0, 'mmct_originations': 0,
    }


FRAME = pd.DataFrame([
    row('A', 'Gardner Financial Services', 528, 3, 3, 0, 0, zero=522),
    row('B', 'Big Bank', 1000, 100, 200, 300, 350, blank=50),
])


def pct(table, metric, year='2025'):
    return float(str(table.loc[table.Metric == metric, year].iloc[0]).rstrip('%'))


def test_shares_use_loans_with_reported_income_and_add_to_100():
    df, excl = use_reported_income(FRAME)
    t = create_income_borrowers_table(df, [2025])
    assert t.loc[t.Metric == 'Total Loans', '2025'].iloc[0] == '1,528'        # every loan stays in the total
    assert pct(t, 'Low Income Borrowers') == round(103 / 956 * 100, 1)      # not (103 + 522) / 1,528
    groups = ['Low Income Borrowers', 'Moderate Income Borrowers', 'Middle Income Borrowers', 'Upper Income Borrowers']
    assert abs(sum(pct(t, g) for g in groups) - 100) <= 0.2
    assert excl == [{'year': 2025, 'total': 1528, 'base': 956, 'zero': 522, 'blank': 50, 'unplaced': 0,
                     'note': excl[0]['note']}]


def test_the_note_gives_the_loans_left_out():
    _, excl = use_reported_income(FRAME)
    note = excl[0]['note']
    assert '572 loans that did not report an income' in note
    assert 'based on the other 956 of 1,528 loans' in note
    assert exclusion_note([]) == ''
    assert 'FHA' not in INCOME_METHOD_SENTENCE + note and 'did not report an income' in INCOME_METHOD_SENTENCE


def test_a_lender_with_few_loans_reporting_income_shows_no_lmib_share():
    df, _ = use_reported_income(FRAME)
    t = create_top_lenders_detailed_table(df, [2025]).set_index('Lender Name')
    assert t.loc['Gardner Financial Services', 'LMIB (%)'] == '—'      # 6 loans with income, not "100.0"
    assert t.loc['Big Bank', 'LMIB (%)'] == f"{300 / 950 * 100:.1f}"


def test_without_the_new_columns_every_loan_stays_in_the_base():
    old = FRAME[[c for c in FRAME.columns if 'reported' not in c and c not in
                 ('zero_income_originations', 'no_income_originations', 'unplaced_income_originations')]]
    df, excl = use_reported_income(old)
    assert excl == [] and (df['income_base_originations'] == df['total_originations']).all()
