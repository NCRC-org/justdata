"""Minimum data before a report runs (Jay, 2026-12-07): LendSight and BizSight
need 30 loans in the latest year; BranchSight needs a branch in some year."""
from justdata.shared.core.minimum_data import MIN_LOANS, no_branches, too_few_loans

HOME = ('home loan', 'home loans')


def test_thirty_loans_runs():
    assert MIN_LOANS == 30
    assert too_few_loans('Kent County, Delaware', 2025, 30, HOME, 'LendSight report') is None
    assert too_few_loans('Kent County, Delaware', 2025, 5000, HOME, 'LendSight report') is None


def test_fewer_than_thirty_is_stopped():
    msg = too_few_loans('Loving County, Texas', 2025, 12, HOME, 'LendSight report')
    assert msg.startswith('Lenders reported 12 home loans in Loving County, Texas in 2025.')
    assert 'at least 30' in msg and 'LendSight report' in msg
    assert too_few_loans('X County', 2025, 1, HOME, 'LendSight report').startswith('Lenders reported 1 home loan in')


def test_no_loans():
    msg = too_few_loans('X County', 2025, 0, ('small business loan', 'small business loans'), 'BizSight report')
    assert msg == 'Lenders reported no small business loans in X County in 2025, so the BizSight report cannot be run for it.'
    assert too_few_loans('X County', 2025, None, HOME, 'LendSight report').startswith('Lenders reported no home loans')


def test_no_branches_message():
    msg = no_branches('Oglala Lakota County, South Dakota', 2021, 2025)
    assert 'no bank branches' in msg and 'from 2021 to 2025' in msg and 'BranchSight' in msg
    assert '—' not in msg


def test_branchsight_county_with_no_branches(monkeypatch):
    from justdata.apps.branchsight import core
    monkeypatch.setattr(core, 'find_exact_county_match', lambda c: ['Oglala Lakota County, South Dakota'])
    monkeypatch.setattr(core, 'execute_branch_query', lambda *a, **k: [])
    monkeypatch.setattr(core, 'load_sql_template', lambda: '')
    out = core.run_analysis('Oglala Lakota County, South Dakota', '2021,2022,2023,2024,2025')
    assert out['success'] is False and out['too_little_data'] is True
    assert 'Oglala Lakota County, South Dakota' in out['error'] and 'no bank branches' in out['error']


def _bizsight_with(monkeypatch, rows):
    import pandas as pd
    from justdata.apps.bizsight.config import BizSightConfig
    from justdata.apps.bizsight import core

    class Query:
        def to_dataframe(self):
            return pd.DataFrame(rows)

    class Client:
        def get_aggregate_data_with_census(self, geoid5, years):
            return Query()

        def __getattr__(self, name):
            raise AssertionError(f'{name} should not run for a county with too few loans')

    monkeypatch.setattr(core, 'BigQueryClient', Client)
    return core, [int(y) for y in BizSightConfig.SB_YEARS]


def test_bizsight_county_with_too_few_loans(monkeypatch):
    from justdata.apps.bizsight.config import BizSightConfig
    last = int(BizSightConfig.SB_YEARS[-1])
    first = int(BizSightConfig.SB_YEARS[0])
    rows = [{'year': last, 'loan_count': 9}, {'year': last, 'loan_count': 3}, {'year': first, 'loan_count': 400}]
    core, years = _bizsight_with(monkeypatch, rows)
    out = core.run_analysis({'name': 'Loving County, Texas', 'geoid5': '48301'}, ','.join(map(str, years)))
    assert out['success'] is False and out['too_little_data'] is True
    assert out['error'].startswith(f'Lenders reported 12 small business loans in Loving County, Texas in {last}.')
