"""Unit tests for the Lender Report background (Tier 1) small-number rules.

feature_profile() is a pure function, so these run without BigQuery.
"""
from justdata.apps.dataexplorer.lender_background import records


def _lender(lei, originations, exempt=0, **counts):
    row = {c: 0 for c, _, _, _ in records.FEATURE_ROWS}
    row.update({
        'lei': lei, 'type_name': 'Bank or Affiliate', 'originations': originations,
        'applications': originations * 2, 'denied': originations // 4, 'withdrawn': 0,
        'incomplete': 0, 'approved_not_accepted': 0, 'orig_exempt': exempt,
    })
    row.update(counts)
    return row


def _peers(n=50, originations=500):
    return [_lender(f'P{i}', originations, orig_open_end=i * 5, orig_fha=i) for i in range(n)]


def _row(profile, label):
    return next(f for f in profile['features'] if f['label'] == label)


def test_tiny_lender_shows_counts_only():
    profile = records.feature_profile(_peers() + [_lender('S', 12, orig_open_end=3)], 'S', 2025)
    row = _row(profile, 'Open-end line of credit')
    assert row['count'] == 3
    assert row['pct'] is None and row['peer_median_pct'] is None and row['percentile'] is None
    assert profile['small_lender'] is True


def test_mid_size_lender_gets_shares_but_no_comparison():
    profile = records.feature_profile(_peers() + [_lender('S', 60, orig_open_end=30)], 'S', 2025)
    row = _row(profile, 'Open-end line of credit')
    assert row['pct'] == 50.0
    assert row['peer_median_pct'] is None and row['percentile'] is None


def test_percentile_needs_enough_loans_with_the_feature():
    subject = _lender('S', 1000, orig_open_end=400, orig_fha=5)
    profile = records.feature_profile(_peers() + [subject], 'S', 2025)
    assert _row(profile, 'Open-end line of credit')['percentile'] is not None
    fha = _row(profile, 'FHA')
    assert fha['pct'] == 0.5 and fha['percentile'] is None  # 5 loans is below the floor


def test_exemptable_fields_use_non_exempt_denominator():
    subject = _lender('S', 1000, exempt=600, orig_open_end=200)
    profile = records.feature_profile(_peers() + [subject], 'S', 2025)
    assert _row(profile, 'Open-end line of credit')['pct'] == 50.0   # 200 of 400 reporting
    assert _row(profile, 'Conventional')['base'] == 1000                # not exemptable


def test_exempt_reporters_do_not_drag_peer_median_to_zero():
    peers = _peers()
    peers += [_lender(f'E{i}', 500, exempt=500) for i in range(200)]  # report 1111, never "yes"
    profile = records.feature_profile(peers + [_lender('S', 1000, orig_open_end=100)], 'S', 2025)
    assert _row(profile, 'Open-end line of credit')['peer_median_pct'] > 0


def test_no_originations_returns_no_data():
    profile = records.feature_profile(_peers(), 'MISSING', 2025)
    assert profile['has_data'] is False
