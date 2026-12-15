"""Section 1, Table 1: share of population by tract type (Jay, 2026-12-14)."""

import pandas as pd

from justdata.apps.branchsight import population
from justdata.shared.reporting.report_builder import summary_share_block
from justdata.shared.utils.analysis_cache import REPORT_REVISIONS, extract_sections

CONTEXT = {'ffiec_year': 2026, 'groups': {
    'all': {'tracts': 10, 'population': 1000},
    'lmi_only': {'tracts': 3, 'population': 214},
    'mmct_only': {'tracts': 2, 'population': 98},
    'both': {'tracts': 1, 'population': 120}}}


def _summary():
    return pd.DataFrame({'Variable': ['Total Branches', 'LMI Only Branches', 'MMCT Only Branches',
                                      'Both LMICT/MMCT Branches'],
                         '2025': [100, 20, 10, 5], '2026': [100, 21, 11, 6], 'Net Change': [0, 1, 1, 1]})


def test_shares_come_from_the_geography_context_groups():
    stored = population.shares_from_context(CONTEXT)
    assert stored['shares'] == {'lmi_only': 21.4, 'mmct_only': 9.8, 'both': 12.0}
    assert stored['ffiec_year'] == 2026 and stored['total'] == 1000


def test_no_population_means_no_column():
    assert population.shares_from_context({'groups': {'all': {'population': 0}}}) is None
    assert population.shares_from_context({}) is None
    assert population.note({}) == ''


def test_share_for_maps_table_1_labels():
    rd = {population.KEY: population.shares_from_context(CONTEXT)}
    assert population.share_for(rd, 'LMI Only Branches') == 21.4
    assert population.share_for(rd, 'Both LMICT/MMCT Branches') == 12.0
    assert population.share_for(rd, 'Total Branches') is None
    assert 'FFIEC census data, 2026' in population.note(rd)


def test_excel_share_block_has_the_population_column_after_the_tract_type():
    stored = population.shares_from_context(CONTEXT)
    block = summary_share_block(_summary(), stored)
    assert list(block.columns)[:2] == ['Variable', 'Population Share (%)']
    assert block['Population Share (%)'].tolist() == [21.4, 9.8, 12.0]
    assert block['Variable'].iloc[0] == 'LMI Only Branches (% of total branches)'
    # Without the figures the block is unchanged.
    assert 'Population Share (%)' not in summary_share_block(_summary()).columns


def test_the_figures_are_stored_with_the_report_and_the_revision_moved():
    stored = population.shares_from_context(CONTEXT)
    sections = extract_sections('branchsight', {'report_data': {'population_share': stored}})
    assert [s['section_data'] for s in sections if s['section_name'] == 'population_share'] == [stored]
    assert REPORT_REVISIONS['branchsight'] >= 28
