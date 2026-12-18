"""Folding peer rows keeps the Lender Report's numbers and keeps memory small.

2026-12-07: the Navy FCU nationwide run was killed at the 4 GiB limit because the
peer query returned millions of tract level rows. The folder collapses them to year,
loan purpose and minority quartile groups. These tests check the report built from
folded rows equals the report built from the raw rows.
"""
import math
import random

import pandas as pd

from justdata.apps.dataexplorer import lender_report_builder as lrb
from justdata.apps.dataexplorer.lender_analysis.peer_rows import PeerRowFolder, minority_quartile_for
from tests.apps.dataexplorer.test_pushdown import quartile_of

COUNT_COLUMNS = [
    'hispanic_originations', 'black_originations', 'asian_originations', 'white_originations',
    'native_american_originations', 'hopi_originations', 'multi_racial_originations',
    'lmib_originations', 'low_income_borrower_originations', 'moderate_income_borrower_originations',
    'middle_income_borrower_originations', 'upper_income_borrower_originations',
    'lmict_originations', 'low_income_tract_originations', 'moderate_income_tract_originations',
    'middle_income_tract_originations', 'upper_income_tract_originations', 'mmct_originations',
    'loans_with_demographic_data',
]
AVG_COLUMNS = ['avg_loan_amount', 'avg_property_value', 'avg_interest_rate',
               'avg_total_loan_costs', 'avg_origination_charges', 'avg_downpayment_equity', 'avg_income']
# Values that sit on the band edges, outside every band, or are missing.
PERCENTS = [None, float('nan'), 0.0, 5.0, 19.99, 20.0, 35.0, 49.99, 50.0, 64.0, 79.99, 80.0, 99.0, 100.0, 104.0, -1.0]


def _raw_rows(seed, n, lei_count=6):
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        total = rng.randint(1, 40)
        row = {
            'lei': f'LEI{rng.randint(1, lei_count)}',
            'year': rng.choice([2023, 2024, 2025]),
            'county_code': f'{rng.randint(1, 9):05d}',
            'county_state': 'X County, ST',
            'geoid5': f'{rng.randint(1, 9):05d}',
            'tract_code': f'{i:06d}',
            'tract_minority_population_percent': (share := rng.choice(PERCENTS)),
            'minority_quartile': quartile_of(share),
            'tract_to_msa_income_percentage': rng.choice([None, 40.0, 70.0, 100.0, 150.0]),
            'lender_name': 'Some Lender',
            'lender_type': 'Bank or Affiliate',
            'loan_purpose': rng.choice(['1', '31', '32', '2', '4']),
            'total_originations': total,
            'total_loan_amount': rng.randint(10000, 900000),
        }
        for column in COUNT_COLUMNS:
            row[column] = rng.randint(0, total)
        for column in AVG_COLUMNS:
            # A missing average (every loan in the group lacked the value) is common for costs.
            row[column] = None if rng.random() < 0.25 else rng.uniform(1, 500000)
            if column != 'avg_income':
                # loans that report the value (none when the average is missing)
                row[column[len('avg_'):] + '_count'] = 0 if row[column] is None else rng.randint(1, total)
        rows.append(row)
    return rows


def _subject_rows():
    rows = _raw_rows(99, 60, lei_count=1)
    for row in rows:
        row['lei'] = 'SUBJECT'
    return rows


def _build(peer_rows):
    return lrb.build_lender_report(
        subject_hmda_data=_subject_rows(),
        peer_hmda_data=peer_rows,
        lender_info={'name': 'Subject Bank', 'lei': 'SUBJECT'},
        years=[2023, 2024, 2025],
        census_data={}, historical_census_data={}, hud_data={},
        progress_tracker=None, action_taken=['1'],
    )


def _same(a, b, path='report'):
    """Deep compare with a tolerance for float rounding from summing in a different order."""
    if isinstance(a, pd.DataFrame) or isinstance(b, pd.DataFrame):
        assert isinstance(a, pd.DataFrame) and isinstance(b, pd.DataFrame), path
        assert list(a.columns) == list(b.columns), f'{path} columns'
        assert len(a) == len(b), f'{path} rows'
        for column in a.columns:
            for i, (x, y) in enumerate(zip(a[column].tolist(), b[column].tolist())):
                _same(x, y, f'{path}.{column}[{i}]')
    elif isinstance(a, dict):
        assert isinstance(b, dict) and set(a) == set(b), f'{path} keys {set(a) ^ set(b)}'
        for key in a:
            _same(a[key], b[key], f'{path}.{key}')
    elif isinstance(a, (list, tuple)):
        assert isinstance(b, (list, tuple)) and len(a) == len(b), f'{path} length'
        for i, (x, y) in enumerate(zip(a, b)):
            _same(x, y, f'{path}[{i}]')
    elif isinstance(a, float) or isinstance(b, float):
        if a is None or b is None or (isinstance(a, float) and math.isnan(a)) or (isinstance(b, float) and math.isnan(b)):
            assert (a is None or (isinstance(a, float) and math.isnan(a))) == \
                   (b is None or (isinstance(b, float) and math.isnan(b))), f'{path}: {a!r} vs {b!r}'
        else:
            assert math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9), f'{path}: {a!r} vs {b!r}'
    else:
        assert a == b, f'{path}: {a!r} vs {b!r}'


def test_report_from_folded_rows_equals_report_from_raw_rows():
    raw = _raw_rows(7, 4000)
    folder = PeerRowFolder()
    for start in range(0, len(raw), 500):  # the loop feeds the folder one query batch at a time
        folder.add(raw[start:start + 500])
    folded = folder.rows()
    assert len(folded) < len(raw) / 10
    _same(_build(raw), _build(folded))


def test_folded_rows_keep_every_group_the_report_filters_on():
    raw = _raw_rows(11, 3000)
    folded = PeerRowFolder()
    folded.add(raw)
    rows = folded.rows()
    assert {r['year'] for r in rows} == {r['year'] for r in raw}
    assert {r['loan_purpose'] for r in rows} == {r['loan_purpose'] for r in raw}
    assert sum(r['total_originations'] for r in rows) == sum(r['total_originations'] for r in raw)
    for column in COUNT_COLUMNS:
        assert sum(r[column] for r in rows) == sum(r[column] for r in raw)


def test_the_quartile_rule_puts_ties_in_the_lower_group():
    cut = {'q25': 20.0, 'q50': 50.0, 'q75': 80.0}
    assert minority_quartile_for(None, cut) is None and minority_quartile_for(float('nan'), cut) is None
    assert [minority_quartile_for(v, cut) for v in (0.0, 20.0, 20.01, 50.0, 79.99, 80.0, 80.01, 100.0)] == \
           ['low', 'low', 'moderate', 'moderate', 'middle', 'middle', 'high', 'high']


def test_batches_in_any_split_give_the_same_groups():
    raw = _raw_rows(3, 1200)
    one = PeerRowFolder()
    one.add(raw)
    many = PeerRowFolder()
    for start in range(0, len(raw), 97):
        many.add(raw[start:start + 97])
    key = lambda r: (str(r['year']), str(r['loan_purpose']), str(r['minority_quartile']))
    a, b = sorted(one.rows(), key=key), sorted(many.rows(), key=key)
    assert len(a) == len(b)
    for x, y in zip(a, b):
        _same(x, y)


def test_one_million_rows_stay_small():
    # The shape of the failing run: many tract rows, few groups. Memory is the group count.
    folder = PeerRowFolder()
    base = _raw_rows(5, 2000)
    for _ in range(50):
        folder.add(base)
    assert folder.rows_in == 100000
    assert len(folder.rows()) <= 3 * 5 * len(PERCENTS)
