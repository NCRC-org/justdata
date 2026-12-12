"""HHI bands come from the unrounded index (Codex review 2, BranchSight F5).

hhi_value is the displayed value (two decimals). hhi_value_exact is the
index itself, and every band is derived from it.
"""
import pandas as pd

from justdata.shared.reporting import report_builder as rb


def _df(shares, year=2026):
    return pd.DataFrame({'year': year, 'rssd': [str(i) for i in range(len(shares))],
                         'bank_name': [f'Bank {i}' for i in range(len(shares))],
                         'total_deposits': shares})


def test_exactly_2500_is_moderate_in_the_latest_year_scalar():
    # Four banks at 25% each: exactly 2,500.
    out = rb.calculate_hhi(_df([25, 25, 25, 25]), names={})
    assert out['hhi'] == 2500.0
    assert out['concentration_level'] == 'Moderate concentration'


def test_by_year_keeps_the_exact_value_next_to_the_displayed_one():
    row = rb.calculate_hhi_by_year(_df([25, 25, 25, 25]), [2026])[0]
    assert row['hhi_value'] == 2500.0 and row['hhi_value_exact'] == 2500.0


def _shares_1499_995():
    # One bank at 31.2131%, nine at the same smaller share: HHI 1499.995124.
    big = 31.2131
    small = (100 - big) / 9
    return [big] + [small] * 9


def test_1499_995_is_low_but_displays_as_1500():
    shares = _shares_1499_995()
    row = rb.calculate_hhi_by_year(_df(shares), [2026])[0]
    assert row['hhi_value'] == 1500.0
    assert 1499.99 < row['hhi_value_exact'] < 1500
    from justdata.shared.utils.hhi import hhi_level
    assert hhi_level(row['hhi_value_exact']) == 'low'
    scalar = rb.calculate_hhi(_df(shares), names={})
    assert scalar['concentration_level'] == 'Low concentration'


def _facts(row):
    from justdata.shared.analysis.narrative.facts import FactSet, hhi_facts, parse_number
    fs = FactSet('branchsight', 'Test County', [2025, 2026])
    hhi_facts(fs, 'hhi', {2025: 2000.0, 2026: parse_number(row.get('hhi_value_exact', row.get('hhi_value')))},
              'deposits')
    return fs


def test_narrative_band_uses_the_exact_value():
    from justdata.apps.branchsight.analysis import _band
    from justdata.shared.analysis.narrative.claims import hhi_claims
    row = rb.calculate_hhi_by_year(_df(_shares_1499_995()), [2026])[0]
    fs = _facts(row)
    assert fs.get('hhi.band.2026').value == 'unconcentrated'
    assert _band(fs) == 'unconcentrated'
    text = ' '.join(c.text() for c in hhi_claims(fs, 'deposits'))
    assert 'low concentration' in text and 'moderate concentration in 2026' not in text
