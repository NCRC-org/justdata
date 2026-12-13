"""Cache keys must survive the years parameter arriving in either shape.

BranchSight passes the parsed list of ints from parse_web_parameters, while the
other apps pass the raw comma-separated string from the form. normalize_parameters
called .strip() on it unconditionally, so BranchSight raised AttributeError inside
store_cached_result. Its caller swallows exceptions and falls back to in-memory
storage, so the failure was silent: BranchSight wrote 2 cache rows ever, the last
in January 2026, while LendSight wrote 68 and BizSight 41.
"""

import pytest

from justdata.shared.utils.analysis_cache import generate_cache_key, normalize_parameters


BRANCHSIGHT_PARAMS = {
    'counties': ['Montgomery County, Maryland'],
    'selection_type': 'county',
    'state_code': '24',
    'metro_code': '',
}


def test_branchsight_accepts_a_list_of_years():
    """The exact shape BranchSight's blueprint builds."""
    key = generate_cache_key('branchsight', {**BRANCHSIGHT_PARAMS, 'years': [2020, 2021, 2022]})
    assert key.startswith('branchsight_')


def test_list_and_equivalent_string_agree():
    as_list = normalize_parameters('branchsight', {**BRANCHSIGHT_PARAMS, 'years': [2020, 2021]})
    as_string = normalize_parameters('branchsight', {**BRANCHSIGHT_PARAMS, 'years': '2020,2021'})
    assert as_list['years'] == as_string['years'] == '2020,2021'


def test_the_same_request_is_stable_across_calls():
    """A cache that changes key per call would never hit."""
    params = {**BRANCHSIGHT_PARAMS, 'years': [2020, 2021, 2022]}
    assert generate_cache_key('branchsight', params) == generate_cache_key('branchsight', params)


@pytest.mark.parametrize('app,params', [
    ('lendsight', {'counties': 'Montgomery County, Maryland', 'years': '2020,2021'}),
    ('branchmapper', {'counties': 'Montgomery County, Maryland', 'years': '2020,2021'}),
    ('bizsight', {'county_data': {'geoid5': '24031'}, 'years': '2020,2021'}),
])
def test_string_years_are_unchanged(app, params):
    """Existing cache entries for the other apps must keep their keys."""
    assert normalize_parameters(app, params)['years'] == '2020,2021'


@pytest.mark.parametrize('value,expected', [
    (None, ''),
    ('', ''),
    ('  2020,2021  ', '2020,2021'),
    ([2020], '2020'),
    ((2020, 2021), '2020,2021'),
    (2020, '2020'),
])
def test_year_shapes(value, expected):
    params = {**BRANCHSIGHT_PARAMS, 'years': value}
    assert normalize_parameters('branchsight', params)['years'] == expected


def test_bizsight_key_carries_its_report_revision():
    """BizSight results cached before the classified-loan denominator are not reused."""
    from justdata.shared.utils import analysis_cache
    params = {'county_data': {'geoid5': '17031'}, 'years': '2020,2021,2022,2023,2024'}
    # 2: classified-loan denominator; 3: no data is an em dash, not 0.0 (2026-11-17)
    assert normalize_parameters('bizsight', params)['revision'] == analysis_cache.REPORT_REVISIONS['bizsight'] >= 10
    current = generate_cache_key('bizsight', params)
    old = dict(analysis_cache.REPORT_REVISIONS)
    try:
        analysis_cache.REPORT_REVISIONS['bizsight'] = 1
        assert generate_cache_key('bizsight', params) != current
    finally:
        analysis_cache.REPORT_REVISIONS.clear()
        analysis_cache.REPORT_REVISIONS.update(old)


def test_lendsight_key_carries_its_report_revision():
    """LendSight results stored before the narrative fixes are not reused."""
    params = {'counties': 'Hillsborough County, Florida', 'years': '2021,2022,2023,2024,2025',
              'loan_purpose': ['purchase'], 'selection_type': 'county', 'state_code': '12'}
    # 4: no data is an em dash, not 0.0% or 0.0pp (2026-11-17)
    # 5: lenders keyed by LEI, same-named LEIs suffixed (2026-12-01)
    # 6: HUD middle band corrected; tract populations from the FFIEC file (2026-12-03)
    # 7: de_hmda Connecticut rebuild, summaries and lenders18 types (2026-12-03)
    # 8: real tract population shares, no tract-count fallback (2026-12-04)
    # 9: full lender names and lender type labels (QA round 2, 2026-12-04)
    # 10: narratives from templates and one validated AI overview (2026-12-04)
    # 11: section text by the model from code-chosen facts; tract populations found (2026-12-06)
    # 12: lender names in proper case (2026-12-06)
    # 13: comparison sentences and "What this means" paragraphs (2026-12-06)
    # 14: "What this means" may not call lending concentrated against the HHI band (2026-12-07)
    # 15: woven narratives rerun, not dropped, and checked by a second model; too-few statements (2026-12-07)
    # 16: borrower income shares over loans with income above zero (2026-12-07)
    # 17: woven reruns remember every refusal (2026-12-07)
    # 18: no-loan statement for a last year with no loans (2026-12-07)
    # 19: two lenders' monthly 2025 incomes made annual (2026-12-07)
    # 20: legacy Connecticut loans on 2010 tracts placed in their planning region (2026-12-07)
    # 21: Connecticut old counties by tract; census and HUD for both geographies (2026-12-07)
    # 22: place names repaired for display, District of Columbia not repeated (2026-12-09)
    # 23: the same for the county names stored with the report (2026-12-09)
    # 24: DC reads "Washington, DC" in titles and "DC" in later sentences (2026-12-09)
    # 25: no statewide comparison for DC, its own state (2026-12-09)
    # 30: LMI defined in dollars, metro counties listed in Methods (2026-12-10)
    # 31: tract universe, all-purposes filter and HHI boundary fixes (2026-12-11)
    # 32: no-income tracts not counted as low income; narrative wording (2026-12-11)
    # 33: income fallback reads the latest year only; wording (2026-12-12)
    # 34: race disclosure, HUD note, HHI narrative wording (2026-12-12)
    # 35: second Codex review fixes (2026-12-12)
    # 36: build round after the info sessions (2026-12-12)
    # 37: minority borrower card and Key Findings bullet (2026-12-13)
    # 38: loan counts kept with each share table, for the hover and the numbers sheets (2026-12-13)
    from justdata.shared.utils import analysis_cache
    assert normalize_parameters('lendsight', params)['revision'] == analysis_cache.REPORT_REVISIONS['lendsight'] == 39


MERGERMETER_FORM = {
    'acquirer_lei': '549300ZTT08EKQRVTR15', 'acquirer_rssd': '693224', 'acquirer_sb_id': '0000693224',
    'target_lei': 'DX0JX77PRMOELF7VG772', 'target_rssd': '395238', 'target_sb_id': '0000395238',
    'acquirer_assessment_areas': '[{"cbsa_name": "A", "counties": ["X County, Virginia"]}]',
    'target_assessment_areas': '[]', 'use_national_data': '0', 'loan_purpose': '', 'peer_group': 'volume_50_200',
    'hmda_start_year': '2023', 'hmda_end_year': '2025', 'sb_start_year': '2023', 'sb_end_year': '2024',
    'baseline_hmda_start_year': '2023', 'baseline_hmda_end_year': '2025',
    'baseline_sb_start_year': '2023', 'baseline_sb_end_year': '2024',
    'action_taken': '1', 'occupancy_type': '1', 'total_units': '1,2,3,4', 'construction_method': '1,2', 'not_reverse': '1',
}


def test_mergermeter_key_covers_every_setting_that_changes_the_workbook():
    base = generate_cache_key('mergermeter', MERGERMETER_FORM)
    assert generate_cache_key('mergermeter', dict(MERGERMETER_FORM)) == base
    for field, value in (('hmda_start_year', '2021'), ('sb_end_year', '2023'), ('baseline_hmda_end_year', '2024'),
                         ('peer_group', 'all_banks'), ('use_national_data', '1'), ('loan_purpose', '1'),
                         ('target_sb_id', '0000000001')):
        assert generate_cache_key('mergermeter', dict(MERGERMETER_FORM, **{field: value})) != base, field


def test_branchsight_key_carries_its_report_revision():
    """BranchSight results cached before the no-data change (zeros for missing
    years, HHI years dropped) are not reused (2026-11-17)."""
    from justdata.shared.utils import analysis_cache
    # 5: narratives from templates and one validated AI overview (2026-12-04)
    assert normalize_parameters('branchsight', BRANCHSIGHT_PARAMS)['revision'] == analysis_cache.REPORT_REVISIONS['branchsight'] >= 5
    current = generate_cache_key('branchsight', BRANCHSIGHT_PARAMS)
    old = dict(analysis_cache.REPORT_REVISIONS)
    try:
        analysis_cache.REPORT_REVISIONS['branchsight'] = 0
        assert generate_cache_key('branchsight', BRANCHSIGHT_PARAMS) != current
    finally:
        analysis_cache.REPORT_REVISIONS.clear()
        analysis_cache.REPORT_REVISIONS.update(old)


def test_lendsight_key_includes_loan_purpose():
    """QA LS-001 (triage T2): a purchase-only run and a purchase-plus-refinance
    run for the same county were served the same cached report."""
    base = {'counties': 'Price County, Wisconsin', 'years': '2021,2022,2023,2024,2025'}
    purchase = generate_cache_key('lendsight', {**base, 'loan_purpose': ['purchase']})
    both = generate_cache_key('lendsight', {**base, 'loan_purpose': ['purchase', 'refinance']})
    assert purchase != both
    # Order, case and the default don't matter.
    assert both == generate_cache_key('lendsight', {**base, 'loan_purpose': ['Refinance', 'purchase']})
    assert purchase == generate_cache_key('lendsight', base)
    assert purchase == generate_cache_key('lendsight', {**base, 'loan_purpose': []})


def test_bizsight_and_branchsight_store_their_what_this_means_paragraphs():
    """2026-12-07: the two apps stored a fixed list of keys, so their
    paragraphs never reached the page or the PDF."""
    from justdata.shared.utils.analysis_cache import extract_sections
    ai = {'overview': 'x', 'section_sources': {'table1': 'ai'}, 'section_explanations': {'table1': 'Plain words.'}}
    for app, data in (('bizsight', {'ai_insights': ai}), ('branchsight', {'ai_insights': ai, 'report_data': {}})):
        names = {s['section_name']: s['section_data'] for s in extract_sections(app, data)}
        assert names.get('section_explanations') == {'table1': 'Plain words.'}, app


def test_bizsight_cache_keeps_the_county_summary_counts_for_the_hover():
    """The county tables' hover reads county_summary_counts. The cache stores only the tables it lists, so a
    table left off the list never reaches the page (Jay, 2026-12-13)."""
    from justdata.shared.utils.analysis_cache import extract_sections
    counts = [{'Variable': 'Loans Under $100K (% of Total)', '2024': 60}]
    sections = extract_sections('bizsight', {'county_summary_table': [{'Variable': 'Total Loans', '2024': 100}],
                                            'county_summary_counts': counts})
    stored = {s['section_name']: s['section_data'] for s in sections}
    assert stored.get('county_summary_counts') == counts
    import inspect
    from justdata.shared.utils import analysis_cache
    assert "'county_summary_counts': report_data.get('county_summary_counts', [])" in inspect.getsource(analysis_cache)
