"""Medians for a user-built area come from the combined distribution, not from county medians."""
import pytest

from justdata.apps.dataexplorer.report_builder.pooled_medians import (
    MEDIAN_ITEMS, bracket_variables, brackets_for, interpolated_median, pooled_median)
from justdata.apps.dataexplorer.report_builder.sections.housing_costs import create_housing_costs_table

# Three closed brackets with an open bottom and top: <10, 10-20, 20-30, 30+
B = [(None, 10), (10, 20), (20, 30), (30, None)]


def test_known_distribution_interpolates_inside_the_middle_bracket():
    # 100 units, the 50th falls in 20-30 after 30 below it: 20 + (50 - 30) / 30 * 10 = 26.67
    assert interpolated_median(B, [10, 20, 30, 40]) == 27


def test_median_exactly_on_a_bracket_edge():
    # 100 units, 10 below 10 and 40 more by 20, so the 50th unit is exactly at 20
    assert interpolated_median(B, [10, 40, 40, 10]) == 20


def test_open_ended_brackets_give_no_value():
    assert interpolated_median(B, [10, 10, 10, 70]) is None
    assert interpolated_median(B, [70, 10, 10, 10]) is None
    assert interpolated_median(B, [0, 0, 0, 0]) is None


def test_edge_lists_match_the_census_variable_rows():
    # B19001 rows 002 to 017, B25075 002 to 025 then 002 to 027, B25063 003 to 023 then 003 to 026,
    # B25094 002 to 014 then 002 to 018 (checked against the Census variable labels)
    assert len(brackets_for('median_household_income', 2010)) == len(brackets_for('median_household_income', 2024)) == 16
    assert (len(brackets_for('median_home_value', 2010)), len(brackets_for('median_home_value', 2020))) == (24, 26)
    assert (len(brackets_for('median_rent', 2010)), len(brackets_for('median_rent', 2020))) == (21, 24)
    assert (len(brackets_for('median_owner_costs', 2010)), len(brackets_for('median_owner_costs', 2020))) == (13, 17)
    assert bracket_variables('median_rent', 2024)[0] == 'B25063_003E'
    assert bracket_variables('median_rent', 2024)[-1] == 'B25063_026E'    # 027 is "no cash rent"
    assert bracket_variables('median_home_value', 2010)[-1] == 'B25075_025E'
    assert bracket_variables('median_owner_costs', 2010)[-1] == 'B25094_014E'
    for item in MEDIAN_ITEMS:
        for year in (2010, 2020, 2024):
            edges = brackets_for(item, year)
            assert edges[0][0] is None and edges[-1][1] is None
            assert all(a[1] == b[0] for a, b in zip(edges, edges[1:]))   # no gaps between brackets


def _income_row(published, counts_by_index, year=2024):
    counts = [0] * 16
    for i, n in counts_by_index.items():
        counts[i] = n
    return {'year': f'{year} ACS', 'bracket_year': year, 'median_household_income': published,
            'total_occupied_units': sum(counts), 'owner_occupied_units': 0,
            'median_brackets': {'median_household_income': counts}}


def _data(rows):
    out = {}
    for geoid, row in rows.items():
        out[geoid] = {'time_periods': {p: row for p in ('acs_2006_2010', 'acs_2016_2020', 'acs_recent')}}
    return out


A = _income_row(55000, {9: 100})        # 100 households in $50,000 to $59,999
Bc = _income_row(112500, {12: 300})     # 300 households in $100,000 to $124,999


def test_two_counties_give_a_value_between_the_county_medians():
    # 400 households, the 200th is 100 into the 300 in the $100,000 to $125,000 bracket:
    # 100,000 + 100 / 300 * 25,000 = 108,333. The old weighted median returned 112,500.
    row = create_housing_costs_table(_data({'01001': A, '01003': Bc}), ['01001', '01003'])[-1]
    assert row['median_household_income'] == 108333
    assert 55000 < row['median_household_income'] < 112500


def test_one_county_keeps_the_published_census_median():
    published = dict(Bc, median_household_income=113000)   # interpolating the brackets would give 112,500
    row = create_housing_costs_table(_data({'01003': published}), ['01003'])[-1]
    assert row['median_household_income'] == 113000


def test_counties_without_brackets_or_with_mixed_edges_are_left_empty():
    no_brackets = dict(A, median_brackets={})
    row = create_housing_costs_table(_data({'01001': no_brackets, '01003': Bc}), ['01001', '01003'])[-1]
    assert row['median_household_income'] is None
    assert pooled_median('median_home_value', [
        {'bracket_year': 2010, 'median_brackets': {'median_home_value': [1] * 24}},
        {'bracket_year': 2024, 'median_brackets': {'median_home_value': [1] * 26}}]) is None


def test_top_bracket_median_across_counties_shows_no_value():
    top = _income_row(250000, {15: 100})                 # all in $200,000 or more
    row = create_housing_costs_table(_data({'01001': top, '01003': top}), ['01001', '01003'])[-1]
    assert row['median_household_income'] is None
