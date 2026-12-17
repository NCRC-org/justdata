"""Codex review 2 fixes for BranchSight (2026-12-12): F1 to F9."""
import re
from pathlib import Path

import pandas as pd
import pytest

from justdata.apps.branchsight.comparison import build_comparison
from justdata.shared.reporting import report_builder as rb

ROOT = Path(__file__).resolve().parents[3]
YEARS = [2022, 2023, 2024, 2025, 2026]


def _read(rel):
    return (ROOT / rel).read_text(encoding='utf-8')


# F1
def test_hhi_chart_lines_do_not_call_2500_high():
    for rel in ('justdata/shared/web/static/js/branchsight/br_report.js', 'justdata/apps/branchsight/pdf_charts.py'):
        text = _read(rel)
        assert 'High (2,500)' not in text
        assert 'High (above 2,500)' in text
        assert 'Moderate (1,500 and above)' in text


# F2
def test_branchsight_deck_connecticut_note_says_tract_for_every_year():
    from justdata.apps.branchsight import pptx_slides
    from justdata.shared.reporting.pptx import notes
    assert 'every year' in pptx_slides.CONNECTICUT and 'census tract' in pptx_slides.CONNECTICUT
    assert 'cover only the years' not in pptx_slides.CONNECTICUT
    assert 'cover only the years' in notes.CONNECTICUT      # BizSight and LendSight keep the shared note
    from tests.apps.branchsight.test_branchsight_pptx import result
    spec = pptx_slides.deck_spec(result(['Hartford County, Connecticut']))
    assert spec.slides[0].notes
    flat = repr(spec.methods_notes) + repr([s.notes for s in spec.slides])
    assert pptx_slides.CONNECTICUT in flat
    assert notes.CONNECTICUT not in flat


# F3
SUMS = {'cbsa_code': None, 'cbsa_name': None, 'metro_micro': None, 'other_counties': 0,
        'county_total': 0, 'county_lmi_only': 0, 'county_mmct_only': 0, 'county_both': 0,
        'metro_total': 0, 'metro_lmi_only': 0, 'metro_mmct_only': 0, 'metro_both': 0,
        'state_total': 400, 'state_lmi_only': 40, 'state_mmct_only': 90, 'state_both': 50,
        'national_total': 7500, 'national_lmi_only': 900, 'national_mmct_only': 900, 'national_both': 900}
SUMMARY = [{'Variable': 'Total Branches', '2022': 20, '2026': None},
           {'Variable': 'LMI Only Branches', '2022': 2, '2026': None},
           {'Variable': 'MMCT Only Branches', '2022': 3, '2026': None},
           {'Variable': 'Both LMICT/MMCT Branches', '2022': 1, '2026': None}]


def test_county_with_no_rows_in_the_latest_year_is_no_data_in_section_2():
    comp = build_comparison(SUMS, SUMMARY, YEARS, 'Newton County, Texas', '48351')
    row = next(r for r in comp['rows'] if r['Metric'] == 'Total Branches')
    assert row['County (2026)'] is None
    assert row['National (2026)'] == 7500
    for r in comp['rows']:
        assert r['County (2026)'] is None


def test_county_with_rows_still_shows_its_count():
    comp = build_comparison({**SUMS, 'county_total': 12}, SUMMARY, YEARS, 'Newton County, Texas', '48351')
    assert next(r for r in comp['rows'] if r['Metric'] == 'Total Branches')['County (2026)'] == 12


def test_web_hides_the_empty_latest_year_bank_section():
    js = _read('justdata/shared/web/static/js/branchsight/br_report.js')
    assert 'so no bank table is shown' in js


# F4, F6, F7, F9 wording
METHODS = 'justdata/apps/branchsight/templates/partials/branchsight_methods.html'


def test_methods_name_the_headquarters_source_and_the_fallback():
    t = _read(METHODS)
    assert 'FDIC BankFind institutions lookup' in t and 'RSSD ID instead' in t


def test_hhi_definition_says_percentage_shares_everywhere():
    assert 'expressed as a percentage (0 to 100)' in _read(METHODS)
    assert 'expressed as a percentage (0 to 100). The result runs from 0 to 10,000' in _read('justdata/apps/branchsight/blueprint.py')
    assert '\\u00d7 10,000' not in _read('justdata/apps/branchsight/blueprint.py')
    assert 'expressed as a percentage (0 to 100)' in _read('justdata/apps/branchsight/pdf_report.py')


def test_deck_small_base_exception_is_stated():
    assert 'Bank branches by year slide, which the deck always keeps' in _read(METHODS)
    from justdata.apps.branchsight import pptx_slides
    from tests.apps.branchsight.test_branchsight_pptx import result
    spec = pptx_slides.deck_spec(result(['Montgomery County, Maryland']))
    assert 'always kept' in repr(spec.methods_notes)


def test_uninumbr_is_the_branch_number_not_the_institution_number():
    for rel in (METHODS, 'justdata/apps/branchsight/blueprint.py', 'justdata/apps/branchsight/pdf_report.py'):
        text = _read(rel)
        flat = re.sub(r"['\\s]+", ' ', text)
        assert 'unique institution number' not in flat
        assert 'FDIC branch number' in text


# F8
def test_multi_county_number_of_banks_counts_rssds_not_names():
    df = pd.DataFrame({
        'year': 2026, 'county_state': ['A County, TX'] * 3 + ['B County, TX'],
        'uninumbr': [1, 2, 3, 4], 'rssd': ['10', '20', '10', '30'],
        'bank_name': ['Pinnacle Bank', 'Pinnacle Bank', 'Pinnacle Bank', 'Other Bank'],
        'br_lmi': [0, 0, 0, 0], 'br_minority': [0, 0, 0, 0], 'total_deposits': 1})
    out = rb.create_county_summary(df, ['A', 'B'], [2026]).set_index('County')
    a = out[out.index.str.startswith('A')].iloc[0]
    assert a['Number of Banks'] == 2
