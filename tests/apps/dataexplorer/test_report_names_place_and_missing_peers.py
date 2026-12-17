"""A report says which county it covers and why it has no peers (end-to-end test, 2026-12-17: Navy Federal, home equity,
Prince George's County, was titled "Washington metro" and said peers were "widened ... or has no peers, 0 lenders")."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer' / 'static' / 'js'
pytestmark = pytest.mark.skipif(not shutil.which('node'), reason='needs Node')


def node(script):
    r = subprocess.run(['node', '-e', f"const P=require({json.dumps(str(JS / 'de_lender_peers.js'))});{script}"],
                       capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def entry(status, **by_year):
    return {'status': status, 'method': 'RULE', 'count': sum(by_year.values()),
            'by_year': {y.strip('_'): {'count': n} for y, n in by_year.items()}}


def intro(meta, purpose='equity'):
    return node(f"console.log(JSON.stringify(P.introText({json.dumps(meta)},'{purpose}')))")


def test_no_peers_in_any_year_shown_is_said_plainly():
    """Peers exist in 2021 only, which the page does not show."""
    meta = {'peer_count': 0, 'years': [2023, 2024, 2025], 'comparison_group': 'peers',
            'peers_by_purpose': {'equity': entry('ok', _2021=6, _2023=0, _2024=0, _2025=0)}}
    text = intro(meta)
    assert text.startswith('Peers: None. No other lender in this geography made between 25% and 400%')
    assert 'widened' not in text and 'RULE' not in text


def test_a_year_with_peers_keeps_the_rule_and_the_yearly_counts():
    meta = {'peer_count': 4, 'years': [2024, 2025], 'comparison_group': 'peers',
            'peers_by_purpose': {'equity': entry('ok', _2024=4, _2025=0)}}
    assert 'RULE (4 in 2024, 0 in 2025)' in intro(meta)


@pytest.mark.parametrize('over', [{'peers_chosen_by_user': True}, {'comparison_group': 'banks'}, {'peer_count': 3},
                                  {'peers_by_purpose': {'equity': {'status': 'no_subject_loans'}}}])
def test_the_reason_is_given_only_for_the_peer_rule(over):
    meta = {'peer_count': 0, 'comparison_group': 'peers', **over}
    assert node(f"console.log(JSON.stringify(P.noPeersText({json.dumps(meta)})))") == ''
