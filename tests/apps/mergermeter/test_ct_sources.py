"""MergerMeter places Connecticut by tract in the area chosen (2026-12-17).

It used to widen a choice to every old county or planning region that touched
it, so Litchfield County counted three whole planning regions.
"""
import re
import sqlite3

import pandas as pd
import pytest
from openpyxl import Workbook

from justdata.apps.mergermeter import ct_sources as src
from justdata.apps.mergermeter import hhi_calculator, query_builders as qb
from justdata.shared.core.sod_years import sod_all_years
from justdata.shared.utils import ct_geography as ct

OLD, REGIONS = list(ct.CT_OLD_COUNTIES), list(ct.CT_PLANNING_REGIONS)
NOT_CT = ['24031', '11001']


def test_the_false_region_to_county_map_is_gone():
    from justdata.apps.mergermeter import county_mapper
    assert not hasattr(county_mapper, 'expand_connecticut_geoids')
    assert not hasattr(county_mapper, 'CT_PLANNING_REGION_TO_COUNTIES')


def test_without_connecticut_the_tables_are_read_as_they_are():
    assert src.hmda_source(NOT_CT) == '`justdata-ncrc.shared.de_hmda`'
    assert src.sod_source(NOT_CT) == sod_all_years()
    assert src.sb_geoids(NOT_CT) == sorted(NOT_CT)
    assert src.ct_note(NOT_CT) == '' == src.sb_gap_warning(NOT_CT, [2023, 2024], [2023, 2024])
    assert src.hhi_groups(NOT_CT) == [sorted(NOT_CT)]


def test_an_area_never_brings_in_another_area():
    assert set(re.findall(r"THEN '(\d{5})'", src.hmda_source(['09005']))) == {'09005'}
    assert set(re.findall(r"THEN '(\d{5})'", src.sod_source(['09110', '24031']))) == {'09110'}
    assert src.sb_geoids(['09005']) == ['09005']


def test_a_region_is_tested_before_an_old_county_so_a_row_counts_once():
    for sql in (src.hmda_source(['09003', '09110']), src.sod_source(['09003', '09110'])):
        assert re.findall(r"THEN '(\d{5})'", sql) == ['09110', '09003']


def test_every_query_reads_the_placed_tables():
    area = ['09005']
    for q in (qb.build_hmda_subject_query('L', area, [2024]), qb.build_hmda_peer_query('L', area, [2024])):
        assert "STARTS_WITH(census_tract, '09005')" in q and "geoid5 IN ('09005')" in q
    for q in (qb.build_branch_query('1', area), qb.build_branch_market_query('1', area),
              qb.build_branch_details_query('1', area)):
        assert 'REPLACE(CASE' in q and "IN ('09005')" in q


def _place(source, rows):
    """Run the generated CASE on rows, in sqlite: the area each row lands in."""
    case = re.search(r'REPLACE\((CASE .* END) AS geoid5\)', source, re.S).group(1).replace('AS STRING', 'AS TEXT')
    db = sqlite3.connect(':memory:')
    db.create_function('STARTS_WITH', 2, lambda a, b: None if a is None else a.startswith(b))
    db.create_function('LPAD', 3, lambda a, n, c: None if a is None else str(a).rjust(n, c))
    cols = list(rows[0])
    db.execute(f"CREATE TABLE t ({', '.join(c + ' TEXT' for c in cols)})")
    db.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(cols))})", [[r[c] for c in cols] for r in rows])
    return [x[0] for x in db.execute(f'SELECT {case} FROM t ORDER BY rowid')]


def _tract(county, region, coded):
    """A 2020 tract in this old county and region, coded by 'county' or 'region'."""
    return next(t for t, pair in ct._tracts()[0].items()
                if pair == (county, region) and t[:5] == (county if coded == 'county' else region))


def test_loans_land_in_the_chosen_area():
    rows = [{'geoid5': '09110', 'census_tract': _tract('09003', '09110', 'county')},   # 2018-2023 coding
            {'geoid5': '09110', 'census_tract': _tract('09003', '09110', 'region')},   # 2024-2025 coding
            {'geoid5': '09140', 'census_tract': _tract('09003', '09140', 'region')},   # Hartford County, other region
            {'geoid5': '09110', 'census_tract': _tract('09013', '09110', 'county')},   # Capitol, Tolland County
            {'geoid5': '09003', 'census_tract': _tract('09003', '09110', 'county')},   # kept its old-county code
            {'geoid5': '09003', 'census_tract': None},
            {'geoid5': '24031', 'census_tract': '24031700101'}]
    assert _place(src.hmda_source(['09003']), rows) == ['09003', '09003', '09003', None, '09003', None, '24031']
    assert _place(src.hmda_source(['09110']), rows) == ['09110', '09110', None, '09110', '09110', None, '24031']
    assert _place(src.hmda_source(['09003', '09110']), rows) == [
        '09110', '09110', '09003', '09110', '09110', None, '24031']


def test_branches_land_in_the_chosen_area():
    rows = [{'geoid5': '09180', 'geoid': _tract('09015', '09180', 'region'), 'city': 'Willimantic'},
            {'geoid5': '09180', 'geoid': _tract('09003', '09110', 'region'), 'city': 'Willimantic'},  # wrong stored code
            {'geoid5': '09009', 'geoid': None, 'city': 'Naugatuck'},
            {'geoid5': '09001', 'geoid': None, 'city': 'Cos Cob'},
            {'geoid5': '09120', 'geoid': None, 'city': None},
            {'geoid5': '24031', 'geoid': '24031700101', 'city': 'Bethesda'}]
    assert _place(src.sod_region_source(), rows) == ['09180', '09110', '09140', '09190', '09120', '24031']
    assert _place(src.sod_source(['09009', '09001']), rows) == [None, None, '09009', '09001', None, '24031']


def test_the_project_setting_reaches_the_branch_tables():
    assert '`other.branchsight.sod`' in src.sod_region_source('other')


def test_the_gap_is_on_the_validation_sheet(tmp_path):
    from openpyxl import load_workbook
    from justdata.apps.mergermeter.excel import build_mergermeter_workbook
    e, out, gap = pd.DataFrame(), tmp_path / 'w.xlsx', src.sb_gap_warning(['09110'], [2023], [2023])
    issues = build_mergermeter_workbook(
        output_path=out, bank_a_name='A', bank_b_name='B', bank_a_hmda_subject=e, bank_a_hmda_peer=e,
        bank_b_hmda_subject=e, bank_b_hmda_peer=e, bank_a_sb_subject=e, bank_a_sb_peer=e, bank_b_sb_subject=e,
        bank_b_sb_peer=e, bank_a_branch=e, bank_b_branch=e, hhi_data=e,
        assessment_areas={'acquirer': {'counties': []}, 'target': {'counties': []}, 'assessment_areas': []},
        metadata={'hmda_years': ['2023'], 'sb_years': ['2023'], 'ct_gap': gap}, mortgage_goals_data={},
        sb_goals_data=None)
    assert gap in [i['issue'] for i in issues]
    assert gap in [c.value for c in load_workbook(out)['Validation']['D']]


def test_branches_without_a_tract_are_placed_by_town():
    assert 'naugatuck' in src._towns_in('09140') and 'naugatuck' in src._towns_in('09009')
    assert 'cos cob' in src._towns_in('09190') and 'cos cob' in src._towns_in('09001')
    assert 'cos cob' not in src._towns_in('09120')


@pytest.mark.parametrize('whole', [OLD, REGIONS])
def test_only_the_whole_state_reads_both_small_business_codings(whole):
    assert set(src.sb_geoids(whole)) == set(OLD) | set(REGIONS)
    assert src.sb_geoids(whole[:-1]) == sorted(whole[:-1])
    assert src.sb_missing_years(whole, [2023, 2024]) == []


def test_small_business_gap_warning():
    assert src.sb_missing_years(['09110'], ['2023', '2024', '2025']) == [2023]
    assert src.sb_missing_years(['09003'], ['2023', '2024']) == [2024]
    assert src.sb_gap_warning(['09110'], [2024, 2025], [2024, 2025]) == ''
    assert 'goals' not in src.sb_gap_warning(['09110'], [2023, 2024], [2024, 2025])
    assert 'average of the baseline years' in src.sb_gap_warning(['09110'], [2024, 2025], [2023, 2024])


def test_goals_average_the_years_that_have_data():
    assert src.sb_year_weights(['24031'], [2023, 2024]) == {} == src.sb_year_weights(['09110'], [2024, 2025])
    assert src.sb_year_weights(REGIONS, [2023, 2024]) == {}
    assert src.sb_year_weights(['09110'], ['2023', '2024']) == {'2023': 2.0, '2024': 2.0}
    assert src.sb_year_weights(['09110'], [2022, 2023, 2024])['2024'] == 3.0
    assert src.sb_year_weights(['09003', '09110'], [2022, 2023, 2024]) == {'2022': 1.5, '2023': 1.5, '2024': 3.0}
    assert src.sb_year_weights(['09003', '09110'], [2024, 2025]) == {}   # only regions report; nothing to scale
    assert src.sb_goal_columns_sql(['24031'], [2023, 2024]) == ''


def test_the_goals_sheet_keeps_the_base_and_uses_the_goal_count():
    from justdata.shared.reporting.excel.worksheets.sb_goals import _create_sb_goals_sheet
    row = {'state_name': 'Connecticut', 'sb_loans_total': 613, 'lmict_count': 179, 'lmict_loans_amount': 1.0,
           'loans_rev_under_1m_count': 227, 'amount_rev_under_1m': 1.0, 'sb_loans_total_goal': 1226.0,
           'lmict_count_goal': 358.0, 'loans_rev_under_1m_count_goal': 454.0}
    wb = Workbook()
    _create_sb_goals_sheet(wb, pd.DataFrame([row]), ['2023', '2024'])
    got = {(r[0], r[1]): r[2:4] for r in wb['SB Goals'].iter_rows(min_row=3, values_only=True)}
    for who in ('Grand Total', 'Connecticut'):
        assert got[(who, 'SB Loans')] == (613, pytest.approx(613 * 1.2 * 5))


def test_the_goals_calculator_scales_only_connecticut():
    from justdata.apps.mergermeter.mergermeter_ops import _extract_sb_goals_data
    rec = {'year': '2024', 'sb_loans_total': 100, 'sb_loans_amount': 1.0, 'lmict_count': 10, 'lmict_loans_amount': 500.0,
           'loans_rev_under_1m_count': 20, 'amount_rev_under_1m': 400.0}
    raw = {'bank_a_sb_subject': [{**rec, 'state_code': '09'}, {**rec, 'state_code': '24'}], 'bank_b_sb_subject': [],
           'bank_a_ct_sb_weights': {'2023': 2.0, '2024': 2.0}}
    out = _extract_sb_goals_data(raw)
    assert out['Connecticut']['SB Loans'] == 200 and out['Maryland']['SB Loans'] == 100
    assert out['Connecticut']['Avg SB LMICT Loan Amount'] == 50.0
    assert 'LMICT Reported' not in out['Connecticut'] and 'Rev Under $1m Reported' not in out['Grand Total']


def test_the_goals_calculator_averages_are_of_reported_loans():
    from justdata.apps.mergermeter.mergermeter_ops import _extract_sb_goals_data
    def rec(year, n, dollars, state='09'):
        return {'year': year, 'state_code': state, 'sb_loans_total': n, 'lmict_count': n, 'lmict_loans_amount': dollars,
                'loans_rev_under_1m_count': n, 'amount_rev_under_1m': dollars}
    out = _extract_sb_goals_data({
        'bank_a_sb_subject': [rec('2022', 10, 1000.0), rec('2023', 10, 1000.0), rec('2024', 10, 10000.0),
                              rec('2024', 10, 3000.0, '24')],
        'bank_b_sb_subject': [], 'bank_a_ct_sb_weights': {'2022': 1.5, '2023': 1.5, '2024': 3.0}})
    assert out['Connecticut']['#LMICT'] == 60 and out['Connecticut']['Avg SB LMICT Loan Amount'] == 400.0
    assert out['Grand Total']['#LMICT'] == 70 and out['Grand Total']['Avg SB LMICT Loan Amount'] == 375.0


def test_hhi_runs_overlapping_areas_on_their_own_deposits(monkeypatch):
    assert src.hhi_groups(['09003', '09110', '24031']) == [['09110', '24031'], ['09003']]
    assert src.hhi_groups(REGIONS + ['09003']) == [REGIONS, ['09003']]   # a chosen market is never dropped
    asked = []

    def fake(group, *_):
        asked.append(group)
        return pd.DataFrame([{'geoid5': g, 'county_state': g, 'rssd': r, 'bank_name': r, 'total_deposits': 1.0}
                             for g in group for r in ('1', '2')])
    monkeypatch.setattr(hhi_calculator, 'get_county_deposit_data', fake)
    out = hhi_calculator.calculate_hhi_by_county(['09003', '09110'], '1', '2')
    assert asked == [['09110'], ['09003']] and set(out['GEOID5']) == {'09003', '09110'}


def test_notes_sheet_explains_connecticut_only_when_chosen():
    from justdata.shared.reporting.excel.worksheets.notes import _create_notes_sheet

    def labels(note):
        wb = Workbook()
        _create_notes_sheet(wb, 'A', 'B', ['2024'], ['2024'], '', '', '', '', '', '', '1', '1', '1', '1', '1', '1',
                            ct_note=note)
        return [c.value for c in wb['Notes']['A']]
    assert 'Connecticut:' in labels(src.ct_note(['09110']))
    assert 'Connecticut:' not in labels('')
