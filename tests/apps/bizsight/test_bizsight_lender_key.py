"""BizSight lenders are agency code plus respondent ID, never the name or the
ID alone (P1, Workflow 13687527195, 2026-12-01).

A respondent ID is unique only within its agency. Eight IDs belong to two
lenders each; the fixture holds all sixteen, with each lender's latest roster
name and headquarters (bizsight.sb_lenders, 2026-12-01). Five of them have no
roster row and read "Unknown". Lender names come from the latest roster row
for the agency and ID, never the roster row for the loan year: the roster has
no 2023 rows.
"""
import re
from pathlib import Path

import pandas as pd

from justdata.shared.utils.lender_names import proper_case
import pytest

from justdata.apps.bizsight.config import BizSightConfig

from justdata.apps.bizsight.report_builder import (
    apply_lender_names, calculate_hhi_for_lenders, create_top_lenders_table,
    hhi_from_amounts, statewide_hhi_by_year,
)

ROOT = Path(__file__).resolve().parents[3]

# (respondent_id, agency_code, latest roster name, city, state)
SHARED = [
    ('0000000324', '1', 'FIRST NATIONAL BANK AND TRUST', 'NEWTOWN', 'PA'),
    ('0000000324', '3', 'Unknown', None, None),
    ('0000003878', '1', 'Unknown', None, None),
    ('0000003878', '3', 'Unknown', None, None),
    ('0000013879', '1', 'NATIONAL EXCHANGE BANK & TRUST', 'FOND DU LAC', 'WI'),
    ('0000013879', '3', 'PEOPLESBANK, A CODORUS VALLEY', 'YORK', 'PA'),
    ('0000015359', '1', 'HILLTOP NATIONAL BANK', 'CASPER', 'WY'),
    ('0000015359', '3', 'SOUTHERN BANK AND TRUST CO', 'MOUNT OLIVE', 'NC'),
    ('0000015977', '1', 'CITY NATIONAL BANK OF FLORIDA', 'MIAMI', 'FL'),
    ('0000015977', '3', 'PATHFINDER BANK', 'OSWEGO', 'NY'),
    ('0000023298', '1', 'Unknown', None, None),
    ('0000023298', '3', 'Unknown', None, None),
    ('0000025093', '1', 'NATIONAL COOPERATIVE BANK, N.A', 'HILLSBORO', 'OH'),
    ('0000025093', '3', 'HABIB AMERICAN BANK', 'NEW YORK', 'NY'),
    ('0000025103', '1', 'PEOPLES UNITED BANK', 'BUFFALO', 'NY'),
    ('0000025103', '3', 'CITY BANK', 'LUBBOCK', 'TX'),
]


def _rows(year=2024, geoid5='99001'):
    rows = []
    for i, (rid, agency, name, city, state) in enumerate(SHARED, start=1):
        rows.append({
            'year': year, 'geoid5': geoid5, 'respondent_id': rid, 'agency_code': agency,
            'lender_key': f'{agency}-{rid}', 'lender_name': name, 'hq_city': city, 'hq_state': state,
            'num_under_100k': i, 'num_100k_250k': 0, 'num_250k_1m': 0, 'total_loans': i,
            'amt_under_100k': 10 * i, 'amt_100k_250k': 0, 'amt_250k_1m': 0,
            'numsbrev_under_1m': 0, 'amtsbrev_under_1m': 0,
            'low_income_loans': 0, 'moderate_income_loans': 0, 'midu_income_loans': i, 'unknown_income_loans': 0,
            'lmi_tract_amount': 0, 'low_income_amount': 0, 'moderate_income_amount': 0,
            'midu_income_amount': 10 * i, 'unknown_income_amount': 0,
        })
    return pd.DataFrame(rows)


def _named(df):
    apply_lender_names(df)
    return df


def test_all_sixteen_lenders_are_separate_in_top_lenders():
    table = create_top_lenders_table(_named(_rows()), year=2024)
    assert len(table) == 16
    assert len(set(table['Lender Name'])) == 16
    assert table['Num Total'].sum() == sum(range(1, 17))


def test_each_shared_id_shows_both_lenders_by_name():
    # Names are shown in proper case (2026-12-06), so compare without case.
    # "National Bank" stays in the name: Hilltop National Bank, not Hilltop.
    names = {n.casefold() for n in create_top_lenders_table(_named(_rows()), year=2024)['Lender Name']}
    for pair in (('NATIONAL EXCHANGE BANK & TRUST', 'PEOPLESBANK, A CODORUS VALLEY'),
                 ('HILLTOP NATIONAL BANK', 'SOUTHERN BANK AND TRUST CO'),
                 ('CITY NATIONAL BANK OF FLORIDA', 'PATHFINDER BANK'),
                 ('NATIONAL COOPERATIVE BANK', 'HABIB AMERICAN BANK'),
                 ('PEOPLES UNITED BANK', 'CITY BANK')):
        for name in pair:
            assert proper_case(name).casefold() in names, name


def test_lenders_with_no_roster_name_show_agency_and_respondent_id():
    """Never "Unknown" (Jad, 2026-12-03): the five lenders with no roster row
    are named by their agency and respondent ID."""
    from justdata.apps.bizsight.report_builder import unnamed_lender_label
    df = _named(_rows())
    assert not df['lender_name'].str.contains('Unknown').any()
    unnamed = df[df['lender_name'].str.startswith('Lender without a roster name')]
    assert sorted(set(unnamed['lender_key'])) == ['1-0000003878', '1-0000023298', '3-0000000324',
                                                  '3-0000003878', '3-0000023298']
    for key, name in zip(unnamed['lender_key'], unnamed['lender_name']):
        assert name == unnamed_lender_label(key)
    assert unnamed_lender_label('3-0000000324') == (
        'Lender without a roster name (agency 3, FDIC; respondent ID 0000000324)')


def test_disclosure_queries_keep_lenders_with_no_roster_row():
    """An inner join dropped them from top lenders and both HHIs."""
    import inspect
    from justdata.apps.bizsight.utils.bigquery_client import BigQueryClient
    for method in (BigQueryClient.get_disclosure_data, BigQueryClient.get_state_lender_amounts):
        sql = inspect.getsource(method)
        assert "LEFT JOIN ({LATEST_ROSTER_SQL" in sql, method.__name__


def test_same_name_different_lenders_show_headquarters():
    df = _rows()
    twin = df[df['lender_key'] == '3-0000025103'].copy()
    twin['lender_key'] = '2-0000099999'
    twin['respondent_id'], twin['agency_code'] = '0000099999', '2'
    twin['hq_city'], twin['hq_state'] = 'WICHITA', 'KS'
    df = _named(pd.concat([df, twin], ignore_index=True))
    shown = set(df.loc[df['lender_name'].str.startswith('City Bank'), 'lender_name'])
    assert shown == {'City Bank (Lubbock, TX)', 'City Bank (Wichita, KS)'}


def test_county_hhi_counts_every_lender_once():
    df = _named(_rows())
    expected = hhi_from_amounts({f'k{i}': 10.0 * i for i in range(1, 17)})
    assert calculate_hhi_for_lenders(df, 2024) == expected
    # Keyed on the ID alone, the second lender of each shared ID is dropped.
    by_id = hhi_from_amounts(df.drop_duplicates('respondent_id').set_index('respondent_id')['amt_under_100k'].to_dict())
    assert by_id != expected


def test_missing_headquarters_as_nan_falls_back_to_the_id():
    from justdata.shared.reporting.lender_identity import place
    assert place(float('nan'), float('nan')) is None
    assert place('LUBBOCK', 'tx') == 'Lubbock, TX'


def test_statewide_hhi_sums_by_key_not_name():
    rows = [{'year': 2024, 'lender_key': k, 'lender_name': 'SAME NAME', 'amt': 50.0}
            for k in ('1-0000025103', '3-0000025103')]
    assert statewide_hhi_by_year(rows, [2024]) == [{'year': 2024, 'hhi_value': 5000.0}]


def test_a_2023_lender_shows_its_name():
    """The roster has no 2023 rows; the latest roster row names the lender."""
    df = _rows(year=2023)
    df = _named(df)
    table = create_top_lenders_table(df, year=2023)
    assert 'National Exchange Bank & Trust' in set(table['Lender Name'])
    assert not any(n == 'Unknown' for n in table['Lender Name'])


def test_names_agree_between_the_2024_table_and_the_year_by_year_frame():
    latest, all_years = _rows(2024), pd.concat([_rows(2023), _rows(2024)], ignore_index=True)
    apply_lender_names(latest, all_years)
    a = dict(zip(latest['lender_key'], latest['lender_name']))
    b = dict(zip(all_years['lender_key'], all_years['lender_name']))
    assert a == b


# ---- SQL: the app, the table build and the sync key on agency plus ID and ----
# never match the roster by year.

def _bizsight_sql():
    from justdata.apps.bizsight.utils import bigquery_client as m
    client = m.BigQueryClient.__new__(m.BigQueryClient)
    client.project_id = 'p'
    seen = []
    client.query = lambda sql, **k: seen.append(sql)
    client.get_disclosure_data('17031', [2023, 2024])
    client.get_state_lender_amounts('17', [2023, 2024])
    return seen


def _roster_join_ok(sql):
    assert 'sb_agency' in sql and re.search(r'agency_code\s*=\s*l\.sb_agency', sql), sql
    assert not re.search(r'year\s*=\s*l\.sb_year', sql), 'roster matched by year'
    assert 'PARTITION BY sb_agency, sb_resid ORDER BY sb_year DESC' in sql


@pytest.mark.parametrize('which', [0, 1])
def test_app_queries_key_on_agency_and_take_the_latest_roster_row(which):
    sql = _bizsight_sql()[which]
    _roster_join_ok(sql)
    assert "CONCAT(d.agency_code, '-', d.respondent_id)" in sql


def test_sync_and_migration_build_the_same_keyed_table():
    import importlib.util
    spec = importlib.util.spec_from_file_location('sync_main', ROOT / 'scripts/sync/main.py')
    sync = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(sync)
    except ImportError:
        pytest.skip('sync dependencies not installed')
    sql = sync.SYNC_SQL['sb_county_summary']
    _roster_join_ok(sql)
    assert 'GROUP BY d.year, d.geoid5, d.respondent_id, d.agency_code' in sql
    assert '{max_year}' in sql and sync.SB_SUMMARY_MAX_YEAR == BizSightConfig.SB_LATEST_YEAR
    migration = (ROOT / 'scripts/migration/32_sb_county_summary_add_2025.sql').read_text()
    _roster_join_ok(migration)
    norm = lambda s: re.sub(r'\s+', ' ', s.split('SELECT', 1)[1].split('GROUP BY')[0])
    built = sql.replace('{source_project}', 'hdma1-242116').replace('{max_year}', str(BizSightConfig.SB_LATEST_YEAR))
    assert norm(built) == norm(migration)


def test_benchmarks_are_never_read_from_files():
    core = (ROOT / 'justdata/apps/bizsight/core.py').read_text()
    assert 'national.json' not in core and 'benchmarks.json' not in core
