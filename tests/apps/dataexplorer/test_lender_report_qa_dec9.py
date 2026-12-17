"""QA round 4 (2026-12-09) fixes to the DataExplorer Lender Report page.

1. Table 1 always shows every race and ethnicity group, even at 0%.
2. Section 1 chart titles and caption state their real scope (nationwide or analysis geography).
3. The loan features footnote states the share rule the table actually applies.
4. A year the lender made no loans shows dashes and says so; the peers are not blamed.
"""
from pathlib import Path

import pandas as pd

from justdata.apps.dataexplorer import lender_report_builder as lrb

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
JS = DE / 'static' / 'js'

RACES = ['hispanic_originations', 'black_originations', 'white_originations', 'asian_originations',
         'native_american_originations', 'hopi_originations', 'multi_racial_originations']


def _rows(year, total, **counts):
    r = {'year': year, 'total_originations': total, 'loans_with_demographic_data': total}
    r.update({c: 0 for c in RACES})
    r.update(counts)
    return r


def test_race_table_keeps_groups_under_one_percent():
    # 1 Black borrower in 500 (0.2%) and no Asian or Hispanic borrowers: the rows still show.
    subject = pd.DataFrame([_rows(2025, 500, white_originations=499, black_originations=1)])
    peers = pd.DataFrame([_rows(2025, 5000, white_originations=4000, black_originations=600, asian_originations=200, hispanic_originations=200)])
    df = lrb.create_lender_race_ethnicity_comparison_table(subject, peers, [2025])
    metrics = list(df['Metric'])
    for label in ('Hispanic (%)', 'Black (%)', 'White (%)', 'Asian (%)', 'Native American (%)', 'Hawaiian/Pacific Islander (%)'):
        assert label in metrics
    assert metrics[0] == 'Total Loans'
    black = df[df['Metric'] == 'Black (%)'].iloc[0]
    assert black['2025_Subject'] == '0.2%'


def test_year_without_lender_loans_is_blanked_not_zero():
    rows = [{'Metric': 'Total Loans', '2023_Subject': '0', '2023_Peer': '8,428', '2023_Diff': '—'},
            {'Metric': 'Majority Minority', '2023_Subject': '0.0%', '2023_Peer': '16.5%', '2023_Diff': '-16.5pp'}]
    subject = pd.DataFrame([{'year': 2024, 'total_originations': 80}])
    lrb._blank_years_without_lender(rows, subject, [2023])
    assert rows[0]['2023_Subject'] == 'N/A' and rows[0]['2023_Peer'] == '8,428'
    assert rows[1]['2023_Subject'] == 'N/A' and rows[1]['2023_Diff'] == 'N/A' and rows[1]['2023_Peer'] == '16.5%'
    assert rows[1]['2023_Diff_Tested'] is False


def test_year_with_lender_loans_is_untouched():
    rows = [{'Metric': 'Majority Minority', '2025_Subject': '12.0%', '2025_Peer': '16.5%', '2025_Diff': '-4.5pp'}]
    lrb._blank_years_without_lender(rows, pd.DataFrame([{'year': 2025, 'total_originations': 50}]), [2025])
    assert rows[0]['2025_Subject'] == '12.0%' and rows[0]['2025_Diff'] == '-4.5pp'


def test_table_note_names_the_lender_not_the_peers_when_the_lender_had_no_loans():
    js = (JS / 'de_lender_tables.js').read_text(encoding='utf-8')
    assert "The lender had no loans in " in js
    assert "noLender.indexOf(y) === -1" in js  # a lender-less year is never reported as a peer gap


def test_summary_tiles_dash_a_year_without_lender_loans():
    js = (JS / 'de_lender_report.js').read_text(encoding='utf-8')
    assert "fig: none ? DASH" in js and "(lenderSmall || none) ? DASH" in js


def test_section1_titles_and_caption_follow_the_scope():
    tpl = (DE / 'templates' / 'lender_report.html').read_text(encoding='utf-8')
    assert 'id="deSection1Caption"' in tpl and 'id="deAmountChartTitle"' in tpl
    assert "All of the lender's lending in the analysis geography" not in tpl
    js = (JS / 'de_lender_report.js').read_text(encoding='utf-8')
    assert "rd.section1_scope" in js and "', nationwide'" in js and "', analysis geography'" in js


def test_loan_features_footnote_states_the_real_share_rule():
    js = (JS / 'de_lender_background.js').read_text(encoding='utf-8')
    assert 'shares are not shown when fewer than' not in js
    assert 'a share is shown only when it is a share of at least' in js


def test_header_chips_follow_the_lender_type():
    from justdata.apps.dataexplorer.blueprint import lender_report_sources as chips
    assert chips({'lender': {'type_name': 'Bank or Affiliate'}}) == ['HMDA', 'FDIC', 'CRA exams', 'GLEIF']
    assert chips({'lender': {'type_name': 'Credit Union'}}) == ['HMDA', 'NCUA', 'GLEIF']
    assert chips({'lender': {'type_name': 'Credit Union'}}, {'lender_background': {'lender_kind': 'credit_union_no_match'}}) == ['HMDA', 'GLEIF']
    assert chips({'lender': {'type_name': 'Mortgage Company'}}) == ['HMDA', 'GLEIF']
