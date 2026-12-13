"""Minority borrower share: card and Key Findings (Jay, 2026-12-13)."""
from justdata.apps.lendsight import analysis as A
from justdata.apps.lendsight import minority_borrowers as M


def _report():
    rows = [
        {'year': 2024, 'total_loans': 1000, 'available': True, 'loans_with_race_data': 800, 'white': 600},
        {'year': 2025, 'total_loans': 1000, 'available': True, 'loans_with_race_data': 900, 'white': 450},
    ]
    overview = [
        {'Metric': 'Total Loans', '2024': '1,000', '2025': '1,000', 'Population Share (%)': ''},
        {'Metric': 'White', '2024': '75.0%', '2025': '50.0%', 'Population Share (%)': '60.0'},
    ]
    return {'race_disclosure': {'rows': rows}, 'demographic_overview': overview}


def test_share_is_loans_with_race_data_minus_white():
    got = M.minority_borrower_shares(_report())
    assert got[2024]['share'] == 25.0
    assert got[2025]['share'] == 50.0
    assert got[2025]['base'] == 900


def test_year_without_race_count_has_no_share():
    rd = _report()
    rd['race_disclosure']['rows'][1].update(available=False, loans_with_race_data=None)
    assert 2025 not in M.minority_borrower_shares(rd)


def test_facts_compare_to_population_of_color():
    fs = A.FactSet('lendsight', 'Test County', [2024, 2025])
    M.minority_facts(fs, _report(), [2024, 2025])
    assert fs.get('minority_borrowers.2025').display == '50.0%'
    assert fs.get('minority_borrowers.population').display == '40.0%'
    assert fs.get('minority_borrowers.2025').compare == 'above'


def test_key_findings_bullet_states_share_against_population():
    rd = _report()
    fs = A.FactSet('lendsight', 'Test County', [2024, 2025])
    M.minority_facts(fs, rd, [2024, 2025])
    text = A.key_findings_text(fs)
    assert '**Minority borrowers:**' in text
    assert '50.0% of loans went to minority borrowers, above the 40.0% share of the population who are people of color' in text
