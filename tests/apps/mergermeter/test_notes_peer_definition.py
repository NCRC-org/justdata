"""The Notes sheet names the peer group the run used (QA follow-up F6,
2026-12-04: an "All banks" run still said 50% to 200%)."""
from justdata.shared.reporting.excel.worksheets.notes import peer_definition


def test_default_is_volume_band():
    assert "50% to 200% of the subject bank's application volume" in peer_definition()


def test_all_options_say_all_lenders_and_sb_stays_volume_band():
    for option in ('all_banks', 'all_credit_unions', 'all_mortgage_companies', 'all_lenders'):
        text = peer_definition(option)
        assert "all other HMDA lenders" in text and "Small business peers: lenders making 50% to 200%" in text
