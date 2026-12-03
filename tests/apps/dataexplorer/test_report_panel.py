"""The DataExplorer report panel (report_panel.html), which replaces the card wizard."""
import json
import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
PAYLOAD_JS = DE / 'static' / 'js' / 'de_panel_payload.js'
API_CLIENT_JS = DE / 'static' / 'js' / 'api-client.js'


@pytest.fixture
def app():
    from justdata.main.app import create_app
    a = create_app()
    a.config['TESTING'] = True
    return a


def _render(app):
    from flask import render_template
    from justdata.apps.dataexplorer.blueprint import report_panel_context
    with app.test_request_context('/dataexplorer/'):
        return render_template('report_panel.html', **report_panel_context())


def test_panel_renders_on_app_page(app):
    html = _render(app)
    # app_page.html frame: controls column, results column, shared scripts
    assert 'class="app-container app-workbench"' in html
    assert 'id="dePanelForm"' in html and 'form="dePanelForm"' in html
    assert 'js/app_states.js' in html and 'css/tokens.css' in html
    assert 'de_panel_payload.js' in html and 'de_panel.js' in html and 'css/de_panel.css' in html
    # Report type switch and the four geography choices with Jay's labels
    assert 'Lender report' in html and 'Area report' in html
    for label in ('Metros with at least 1% of the lender’s loans', 'Metros with more than 1% of the lender’s branches',
                  'One metro', 'Nationwide'):
        assert label in html
    for value in ('loan_cbsas', 'branch_cbsas', 'custom', 'all_cbsas'):
        assert f'name="geo" value="{value}"' in html
    # Filters and comparison group sit under a collapsed "More options"
    assert '<details class="app-details de-p-more" id="dePMore">' in html
    # No disclaimer step
    assert 'disclaimer' not in html.lower()


def test_routes_entry_is_panel_and_legacy_wizard_kept(app):
    rules = {r.rule: r.endpoint for r in app.url_map.iter_rules()}
    assert rules['/dataexplorer/'] == 'dataexplorer.index'
    assert rules['/dataexplorer/wizard-legacy'] == 'dataexplorer.wizard_legacy'
    assert rules['/dataexplorer/api/lender-markets'] == 'dataexplorer.api_lender_markets'
    assert rules['/dataexplorer/api/lender-markets/<code>/counties'] == 'dataexplorer.api_lender_market_counties'


def _client_returning(rows):
    client = MagicMock()
    client.query.return_value.result.return_value = rows
    return client


def test_lender_markets_ranks_and_shares():
    from justdata.apps.dataexplorer.panel_data import lender_markets
    client = _client_returning([
        {'code': '35620', 'name': 'New York-Newark-Jersey City, NY-NJ-PA', 'loans': 75},
        {'code': '99999-55', 'name': 'Wisconsin non-metro', 'loans': 25},
    ])
    out = lender_markets('03D0JEWFDFUS0SEEKG89', year=2025, client=client)
    assert out['year'] == 2025 and out['total_loans'] == 100
    assert [m['share_pct'] for m in out['markets']] == [75.0, 25.0]
    sql = client.query.call_args[0][0]
    assert 'shared.de_hmda' in sql and "action_taken = '1'" in sql and "'99999-'" in sql
    params = {p.name: p.value for p in client.query.call_args[1]['job_config'].query_parameters}
    assert params == {'lei': '03D0JEWFDFUS0SEEKG89', 'year': 2025}


def test_lender_markets_rejects_bad_input():
    from justdata.apps.dataexplorer.panel_data import lender_markets, lender_market_counties
    with pytest.raises(ValueError):
        lender_markets("x' OR 1=1 --", client=MagicMock())
    with pytest.raises(ValueError):
        lender_market_counties('03D0JEWFDFUS0SEEKG89', '3798', client=MagicMock())


def test_market_counties_lists_every_county():
    from justdata.apps.dataexplorer.panel_data import lender_market_counties
    client = _client_returning([
        {'geoid': '34007', 'name': 'Camden County, New Jersey', 'loans': 474},
        {'geoid': '24015', 'name': 'Cecil County, Maryland', 'loans': None},
    ])
    out = lender_market_counties('03D0JEWFDFUS0SEEKG89', '37980', year=2025, client=client)
    assert [c['loans'] for c in out['counties']] == [474, 0]
    assert "BETWEEN '09001' AND '09015'" in client.query.call_args[0][0]


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def _api_client_keys(func):
    """Top-level keys of the JSON body api-client.js posts in generateAreaReport/generateLenderReport."""
    src = API_CLIENT_JS.read_text(encoding='utf-8')
    body = src.split(f'async {func}(wizardData)', 1)[1].split('JSON.stringify({', 1)[1].split('})\n', 1)[0]
    keys, depth = [], 0
    for line in body.splitlines():
        m = re.match(r'\s*([a-z_]+):', line)
        if m and depth == 0:
            keys.append(m.group(1))
        depth += line.count('{') - line.count('}')
    return set(keys)


def test_payload_matches_wizard_keys():
    p = str(PAYLOAD_JS).replace('\\', '/')
    out = _node(f"""
      const P = require('{p}');
      const lender = P.lenderPayload({{lender: {{name: 'TD BANK', lei: '03D0JEWFDFUS0SEEKG89', rssd: 497404, type: 'Bank'}},
        geo: 'custom', metro: '37980', metroName: 'Philadelphia', counties: ['34007'], cmp: 'peers'}});
      const area = P.areaPayload({{metro: '37980', metroName: 'Philadelphia', counties: ['34007', '42101']}});
      console.log(JSON.stringify({{lender, area}}));
    """)
    lender_expected = _api_client_keys('generateLenderReport') - {'disclaimer_accepted'}
    area_expected = _api_client_keys('generateAreaReport') - {'disclaimer_accepted'}
    assert 'geography_scope' in lender_expected and 'geography' in area_expected
    assert set(out['lender']) == lender_expected
    assert set(out['area']) == area_expected
    assert set(out['lender']['lender']) == {'name', 'lei', 'rssd', 'sb_resid', 'type', 'city', 'state'}
    assert out['lender']['lender']['rssd'] == '0000497404'
    assert out['lender']['custom_counties'] == ['34007'] and out['lender']['geography_scope'] == 'custom'
    assert set(out['area']['geography']) == {'counties', 'cbsa', 'cbsa_name', 'state'}
    # Same default filters the wizard sent
    assert out['lender']['filters'] == {
        'actionTaken': 'origination', 'occupancy': ['owner-occupied'], 'totalUnits': '1-4',
        'construction': ['site-built', 'manufactured'], 'loanPurpose': ['home-purchase', 'refinance', 'home-equity'],
        'loanType': ['conventional', 'fha', 'va', 'rhs'], 'reverseMortgage': True,
    }


def test_url_query_round_trip():
    p = str(PAYLOAD_JS).replace('\\', '/')
    out = _node(f"""
      const P = require('{p}');
      const f = Object.assign({{}}, P.DEFAULT_FILTERS, {{actionTaken: 'application', loanPurpose: ['refinance']}});
      const q = P.toQuery({{type: 'lender', lender: {{lei: '03D0JEWFDFUS0SEEKG89'}}, geo: 'custom', metro: '37980',
                             excluded: ['24015'], cmp: 'banks', filters: f}});
      const dflt = P.toQuery({{type: 'lender', lender: {{lei: '03D0JEWFDFUS0SEEKG89'}}, geo: 'loan_cbsas', cmp: 'peers',
                                filters: P.DEFAULT_FILTERS}});
      console.log(JSON.stringify({{q, dflt, back: P.fromQuery('?' + q)}}));
    """)
    assert out['dflt'] == 'lei=03D0JEWFDFUS0SEEKG89'
    back = out['back']
    assert back['lei'] == '03D0JEWFDFUS0SEEKG89' and back['geo'] == 'custom' and back['metro'] == '37980'
    assert back['excluded'] == ['24015'] and back['cmp'] == 'banks'
    assert back['filters']['actionTaken'] == 'application' and back['filters']['loanPurpose'] == ['refinance']
