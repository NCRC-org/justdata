"""The rebuilt DataExplorer Lender Report page renders on the shared framework."""
import json

import pytest


def _sample():
    year_row = lambda metric, s, p, d: {  # noqa: E731
        'Metric': metric, '2025_Subject': s, '2025_Peer': p, '2025_Diff': d,
        '2025_Diff_Significant': d.endswith('*'), '2025_Diff_IsNegative': d.startswith('-'),
    }
    report_data = {
        'years': [2023, 2024, 2025],
        'loan_purpose_over_time': [{'year': 2025, 'Home Purchase': 10, 'Refinance': 5, 'Home Equity': 2}],
        'loan_amount_purpose_over_time': [{'year': 2025, 'Home Purchase': 1e6, 'Refinance': 5e5, 'Home Equity': 2e5}],
        'top_metros': [],
        'section2': {'years': [2025], 'by_purpose': {'all': {
            'loans_by_race_ethnicity': [year_row('Total Loans', '17', '900', '—'), year_row('Black (%)', '5.0%', '9.0%', '-4.0pp*')],
        }}},
        'lender_background': None,
    }
    metadata = {'lender': {'name': 'TEST BANK <script>', 'lei': 'X', 'rssd': '1'}, 'years': [2023, 2024, 2025],
                'peer_count': 12, 'markets_analyzed': [{'name': 'Test Metro', 'counties': 2}]}
    return report_data, metadata


@pytest.fixture
def app():
    from justdata.main.app import create_app
    a = create_app()
    a.config['TESTING'] = True
    return a


def test_lender_report_renders_on_shared_framework(app):
    from flask import render_template
    from justdata.shared.web.app_page import find_app
    report_data, metadata = _sample()
    group_label, entry = find_app('dataexplorer')
    with app.test_request_context('/dataexplorer/report/abc'):
        html = render_template('lender_report.html', report_data=report_data, metadata=metadata, job_id='abc',
                               app=entry, group_label=group_label, data_vintage='HMDA 2023 to 2025', help_url=None)
    # Shared framework: app header band, shared tokens and AppReport helpers
    assert 'class="app-header"' in html
    assert 'css/tokens.css' in html and 'js/app_report.js' in html
    # Page scripts and sections
    for marker in ('de_lender_report.js', 'de_lender_tables.js', 'de_lender_background.js', 'de_lender_export.js',
                   'id="deSection2"', 'id="bgSection"', 'id="deMethods"'):
        assert marker in html
    # Data is injected as JSON, with the job id for the cached Excel export,
    # and the lender name is escaped in the <title>
    assert '"jobId": "abc"' in html or '"abc"' in html
    assert 'TEST BANK <script>' not in html.split('<body')[0]
    payload = html.split('reportData: ', 1)[1].split(',\n', 1)[0]
    assert json.loads(payload)['years'] == [2023, 2024, 2025]
