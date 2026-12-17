from justdata.apps.dataexplorer.lender_report_builder import _signed_dollars


def test_sign_comes_before_the_dollar_sign():
    assert _signed_dollars(-59929.4) == '-$59,929'
    assert _signed_dollars(1234) == '+$1,234'


def test_a_gap_that_rounds_to_zero_has_no_minus_sign():
    assert _signed_dollars(-0.4) == '+$0'
