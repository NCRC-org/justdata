"""BranchSight Section 2: County, Metro, State and National Comparison (Jay, 2026-12-10)."""

from pathlib import Path

import pandas as pd
import pytest

from justdata.apps.branchsight.comparison import (
    BOTH, LMI_WHITE, MMCT_MUI, TOTAL, UNCLASSIFIED, add_comparison_sheet, build_comparison)

ROOT = Path(__file__).resolve().parents[3]
YEARS = [2022, 2023, 2024, 2025, 2026]

# Hillsborough County, Florida, 2026, as the live query returned it (2026-12-10).
SUMS = {'cbsa_code': '45300', 'cbsa_name': 'Tampa-St. Petersburg-Clearwater, FL', 'metro_micro': '1',
        'other_counties': 3, 'county_total': 259, 'county_lmi_only': 11, 'county_mmct_only': 77, 'county_both': 43,
        'metro_total': 350, 'metro_lmi_only': 103, 'metro_mmct_only': 12, 'metro_both': 10,
        'state_total': 4283, 'state_lmi_only': 427, 'state_mmct_only': 937, 'state_both': 568,
        'national_total': 75859, 'national_lmi_only': 9347, 'national_mmct_only': 9800, 'national_both': 9012}
SUMMARY = [{'Variable': 'Total Branches', '2022': 258, '2026': 259},
           {'Variable': 'LMI Only Branches', '2022': 14, '2026': 11},
           {'Variable': 'MMCT Only Branches', '2022': 73, '2026': 77},
           {'Variable': 'Both LMICT/MMCT Branches', '2022': 44, '2026': 43}]
NO_CBSA = {**SUMS, 'cbsa_code': None, 'cbsa_name': None, 'metro_micro': None, 'other_counties': 0,
           'metro_total': 0, 'metro_lmi_only': 0, 'metro_mmct_only': 0, 'metro_both': 0}
DC_SUMS = {**SUMS, 'cbsa_code': '47900', 'cbsa_name': 'Washington-Arlington-Alexandria, DC-VA-MD-WV',
           'other_counties': 24}


def _comp(sums=SUMS, county='Hillsborough County, Florida', geoid5='12057'):
    return build_comparison(sums, SUMMARY, YEARS, county, geoid5)


def test_rows_and_column_order():
    comp = _comp()
    rows = comp['rows']
    assert [r['Metric'] for r in rows] == [TOTAL, LMI_WHITE, MMCT_MUI, BOTH]
    assert list(rows[0]) == ['Metric', '% Change Since 2022', 'County (2026)', 'Metro (2026)', 'State (2026)',
                             'National (2026)']
    by = {r['Metric']: r for r in rows}
    # The county column is Table 1's latest year over its total.
    assert by[TOTAL]['County (2026)'] == 259 and by[LMI_WHITE]['County (2026)'] == round(11 / 259 * 100, 1)
    assert by[MMCT_MUI]['Metro (2026)'] == round(12 / 350 * 100, 1)
    assert by[BOTH]['National (2026)'] == round(9012 / 75859 * 100, 1)
    # Change: percent for the total, points for the shares.
    assert by[TOTAL]['% Change Since 2022'] == round((259 - 258) / 258 * 100, 1)
    assert by[LMI_WHITE]['% Change Since 2022'] == round(11 / 259 * 100 - 14 / 258 * 100, 1)
    assert all('%' in label for label in (LMI_WHITE, MMCT_MUI, BOTH)) and '%' not in TOTAL


def test_dc_has_no_state_column():
    comp = _comp(DC_SUMS, 'District of Columbia, District of Columbia', '11001')
    assert comp['dc'] and list(comp['rows'][0]) == ['Metric', '% Change Since 2022', 'County (2026)', 'Metro (2026)',
                                                    'National (2026)']
    assert '(DC is its own state)' in comp['intro'] and 'Washington, DC, with' in comp['intro']
    assert 'not counting DC.' in comp['intro']


def test_no_metro_column_without_a_cbsa():
    comp = _comp(NO_CBSA, 'Newton County, Texas', '48351')
    assert comp['metro'] is None
    assert all(not k.startswith('Metro (') for k in comp['rows'][0])
    assert 'Metro:' not in comp['intro'] and 'with the state and the nation in 2026' in comp['intro']


def test_lead_in_wording():
    intro = _comp()['intro']
    assert intro.startswith('This table compares bank branches in Hillsborough County, Florida, with the rest of its '
                            'metro area, the state and the nation in 2026.')
    assert ('Metro: the other 3 counties of the Tampa-St. Petersburg-Clearwater, FL metro area, not counting this '
            'county.') in intro
    assert UNCLASSIFIED in intro and 'majority-White' in intro
    assert 'Source: FDIC Summary of Deposits, with FFIEC census tract income and minority data.' in intro
    assert '—' not in intro and ', and ' not in intro          # no em dash, no Oxford comma
    assert 'Metro: the other 3 counties' in _comp()['caption']


def test_query_is_one_scan_with_conditional_sums():
    from justdata.apps.branchsight.data_utils import area_comparison_sql
    sql = area_comparison_sql('12057', 2026)
    assert sql.count('branchsight.sod`') == 1 and 'sod_legacy' not in sql
    assert 'SUM(IF(b.in_metro AND b.lmi = 1 AND b.mmct = 0, 1, 0)) AS metro_lmi_only' in sql
    assert 'GROUP BY uninumbr' in sql and 'members' in sql and "b.geoid5 = '12057'" in sql
    for col in ('cbsa_code', 'cbsa_name', 'metro_micro', 'other_counties'):
        assert f'AS {col}' in sql
    assert 'branchsight.sod_legacy`' in area_comparison_sql('12057', 2025)
    # Connecticut: placed by tract, the other geographies of its CBSA given.
    ct = area_comparison_sql('09110', 2026, ['09190'])
    assert "STARTS_WITH(CAST(b.geoid5 AS STRING), '09')" in ct and "'09190'" in ct


def test_narrative_compares_with_the_metro_and_overview_mentions_it():
    from justdata.apps.branchsight.analysis import build_facts, build_narratives, compare_claims
    report_data = {'summary': pd.DataFrame(SUMMARY), 'comparison': _comp()}
    counties = ['Hillsborough County, Florida']
    fs = build_facts(report_data, counties, YEARS)
    claims = compare_claims(fs)
    texts = ' '.join(v for c in claims for v in c.variants)
    assert 'the rest of the Tampa-St. Petersburg-Clearwater, FL metro area' in texts and 'in Florida' in texts
    assert any(c.id == 'compare.total' for c in claims)
    out = build_narratives(report_data, counties, YEARS, None)
    assert 'Tampa-St. Petersburg-Clearwater' in out['table_narratives']['comparison']
    assert 'compares the county with the rest of its metro area, the state and the nation' in out['overview_intro']


def test_small_county_makes_no_share_claims():
    from justdata.apps.branchsight.analysis import build_facts, compare_claims
    small = {**NO_CBSA, 'county_total': 2, 'county_lmi_only': 0, 'county_mmct_only': 0, 'county_both': 0}
    summary = [{'Variable': 'Total Branches', '2022': 2, '2026': 2}]
    comp = build_comparison(small, summary, YEARS, 'Newton County, Texas', '48351')
    fs = build_facts({'summary': summary, 'comparison': comp}, ['Newton County, Texas'], YEARS)
    assert [c.id for c in compare_claims(fs)] == ['compare.total']


def test_rebuild_carries_the_metro(monkeypatch):
    import justdata.apps.branchsight.analysis as an
    from justdata.apps.branchsight.core import rebuild_narratives
    seen = {}
    monkeypatch.setattr(an, 'BranchSightAnalyzer', lambda: None)
    monkeypatch.setattr(an, 'build_narratives', lambda rd, c, y, a: seen.update(rd) or {})
    comp = {**_comp(), 'metro': None}
    rebuild_narratives({'report_data': {'comparison': comp}, 'counties': ['x'], 'years': YEARS,
                        'comparison_metro': _comp()['metro']})
    assert seen['comparison']['metro']['name'] == 'Tampa-St. Petersburg-Clearwater, FL'


def test_excel_sheet_follows_section_1_with_formats(tmp_path):
    from openpyxl import Workbook, load_workbook
    path = tmp_path / 'r.xlsx'
    wb = Workbook()
    wb.active.title = 'Notes'
    wb.create_sheet('Section 1- Yearly Breakdown')
    wb.create_sheet('Section 3- Banks (2026)')
    wb.save(path)
    add_comparison_sheet(str(path), {'comparison': _comp()})
    wb = load_workbook(path)
    assert wb.sheetnames == ['Notes', 'Section 1- Yearly Breakdown', 'Section 2- Comparison (2026)',
                             'Section 3- Banks (2026)']
    ws = wb['Section 2- Comparison (2026)']
    assert [c.value for c in ws[1]] == ['Metric', 'Change Since 2022', 'County (2026)', 'Metro (2026)',
                                        'State (2026)', 'National (2026)']
    assert ws['B2'].number_format.endswith('"%"') and 'pp' in ws['B3'].number_format
    assert ws['C2'].number_format == '#,##0' and ws['C3'].number_format == '0.0"%"'
    notes = [c.value for c in wb['Notes']['B'] if c.value]
    assert any('Tampa-St. Petersburg-Clearwater, FL metro area' in str(v) for v in notes)


def test_pdf_table_fits_portrait_without_wrapping_headings():
    from justdata.apps.branchsight.comparison_pdf import comparison_cell
    from justdata.shared.pdf.area_comparison_table import build_area_comparison_table
    from justdata.shared.pdf.base_report import USABLE_WIDTH
    table, has = build_area_comparison_table(_comp()['rows'], comparison_cell, 'Metro')
    w, _ = table.wrap(USABLE_WIDTH, 10_000)
    assert has and w <= USABLE_WIDTH + 0.1
    assert table._rowHeights[0] == table._rowHeights[1] == 20     # one line each
    assert comparison_cell(TOTAL, 'National (2026)', 75859) == '75,859'
    assert comparison_cell(BOTH, 'County (2026)', 16.6) == '16.6%'


def test_page_has_section_2_and_renumbered_sections():
    tpl = (ROOT / 'justdata/apps/branchsight/templates/partials/branchsight_report_template.html').read_text(encoding='utf-8')
    order = [tpl.index(s) for s in ('Section 1: Yearly Breakdown', 'id="brComparisonTable"',
                                    'Section 3: Bank Networks', 'Section 4: Market Concentration')]
    assert order == sorted(order)
    page = (ROOT / 'justdata/apps/branchsight/templates/branchsight_analysis.html').read_text(encoding='utf-8')
    assert page.index('js/area_comparison.js') < page.index('js/branchsight/br_report.js')
    js = (ROOT / 'justdata/shared/web/static/js/branchsight/br_report.js').read_text(encoding='utf-8')
    assert 'AreaComparison.renderTable' in js and "'brSection4'" in js and 'tn.comparison' in js
