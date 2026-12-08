"""A one-county Area Report (Worcester, MA-CT) names its county in "Counties analyzed"."""
import pytest


@pytest.fixture
def app():
    from justdata.main.app import create_app
    a = create_app()
    a.config['TESTING'] = True
    return a


def _render(app, county_names):
    from flask import render_template
    from justdata.shared.web.app_page import find_app
    group_label, entry = find_app('dataexplorer')
    metadata = {'counties': ['25027'], 'county_names': county_names, 'years': [2025], 'cbsa': '49340',
                'cbsa_name': 'Worcester, MA-CT', 'cbsa_total_counties': 1, 'filters': {}, 'job_id': 'abc'}
    with app.test_request_context('/dataexplorer/report/abc'):
        return render_template('area_report.html', report_data={'section2': {'years': [2025]}}, metadata=metadata,
                               historical_census_data={}, job_id='abc', app=entry, group_label=group_label,
                               data_vintage='HMDA 2025', help_url=None)


def test_one_county_is_listed_and_visible(app):
    html = _render(app, ['Worcester County, Massachusetts'])
    block = html.split('id="deCountiesDetails"', 1)[1].split('</details>', 1)[0]
    assert 'hidden' not in block.split('>', 1)[0]
    assert 'Counties analyzed (1)' in block
    assert '<li>Worcester County, Massachusetts</li>' in block


def test_one_county_name_is_escaped(app):
    html = _render(app, ['<b>x</b>'])
    assert '<li>&lt;b&gt;x&lt;/b&gt;</li>' in html


def test_two_or_more_counties_stay_hidden_until_the_script_fills_them(app):
    html = _render(app, ['A County, X', 'B County, X'])
    block = html.split('id="deCountiesDetails"', 1)[1].split('</details>', 1)[0]
    assert 'hidden' in block.split('>', 1)[0]
    assert '<li>' not in block
