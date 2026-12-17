"""MergerMeter places Connecticut by tract in the area chosen (2026-12-17).

It used to widen a choice to every old county or planning region that touched
it, so Litchfield County counted three whole planning regions.
"""
import re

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
    assert 'too low' in src.sb_gap_warning(['09110'], [2024, 2025], [2023, 2024])


def test_hhi_runs_overlapping_areas_on_their_own_deposits(monkeypatch):
    assert src.hhi_groups(['09003', '09110', '24031']) == [['09110', '24031'], ['09003']]
    assert src.hhi_groups(OLD + REGIONS) == [REGIONS]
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
