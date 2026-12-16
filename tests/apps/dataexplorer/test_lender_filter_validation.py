"""Lender Report filter values are validated before they can reach SQL text.

The wizard mappings used to pass unknown request strings straight through
(occupancy_map.get(o, o) and the construction and loan type equivalents), and the
values were written into SQL f-strings. Every filter value must now be a known name
or HMDA code; anything else is rejected before a query is built.
"""
import copy

import pytest

from justdata.apps.dataexplorer.lender_analysis import core
from justdata.apps.dataexplorer.lender_analysis.filters import (
    FilterValueError,
    apply_filters_to_sql_template,
    parse_lender_wizard_parameters,
    validate_query_filters,
)

HOSTILE = "1') OR 1=1 --"

# Exactly what static/js/de_panel_payload.js sends by default.
PANEL_DEFAULTS = {
    'actionTaken': 'origination',
    'occupancy': ['owner-occupied'],
    'totalUnits': '1-4',
    'construction': ['site-built', 'manufactured'],
    'loanPurpose': ['home-purchase', 'refinance', 'home-equity'],
    'loanType': ['conventional', 'fha', 'va', 'rhs'],
    'reverseMortgage': True,
}


def _wizard(filters):
    return {'lender': {'name': 'Bank', 'lei': 'LEI1'}, 'geography_scope': 'loan_cbsas', 'filters': filters}


@pytest.mark.parametrize('field, bad', [
    ('actionTaken', HOSTILE),
    ('occupancy', [HOSTILE]),
    ('occupancy', ['owner-occupied', HOSTILE]),
    ('totalUnits', HOSTILE),
    ('construction', [HOSTILE]),
    ('loanPurpose', [HOSTILE]),
    ('loanType', [HOSTILE]),
    ('reverseMortgage', HOSTILE),
    ('occupancy', ['9']),
    ('construction', ['3']),
    ('loanType', ['5']),
    ('occupancy', [1]),
])
def test_hostile_or_unknown_values_are_rejected(field, bad):
    filters = copy.deepcopy(PANEL_DEFAULTS)
    filters[field] = bad
    with pytest.raises(FilterValueError):
        parse_lender_wizard_parameters(_wizard(filters))


def test_every_value_the_report_panel_can_send_is_accepted():
    for action in ('origination', 'application'):
        for units in ('1-4', '5+'):
            for occupancy in (['owner-occupied'], ['second-home'], ['investor'], ['owner-occupied', 'second-home', 'investor']):
                for construction in (['site-built'], ['manufactured'], ['site-built', 'manufactured']):
                    for purpose in (['home-purchase'], ['refinance'], ['home-equity'],
                                    ['home-purchase', 'refinance', 'home-equity']):
                        for loan_type in (['conventional'], ['fha'], ['va'], ['rhs'],
                                          ['conventional', 'fha', 'va', 'rhs']):
                            for reverse in (True, False):
                                filters = {'actionTaken': action, 'occupancy': occupancy, 'totalUnits': units,
                                           'construction': construction, 'loanPurpose': purpose,
                                           'loanType': loan_type, 'reverseMortgage': reverse}
                                _, _, _, _, qf, _ = parse_lender_wizard_parameters(_wizard(filters))
                                validate_query_filters(qf)
    # An empty list (the panel's "none" choice) and the defaults are accepted too.
    parse_lender_wizard_parameters(_wizard(dict(PANEL_DEFAULTS, occupancy=[], loanType=[])))
    parse_lender_wizard_parameters(_wizard(PANEL_DEFAULTS))
    parse_lender_wizard_parameters(_wizard({}))


def test_hmda_codes_already_in_the_payload_still_work():
    filters = dict(PANEL_DEFAULTS, occupancy=['1', '2'], construction=['1'], loanType=['1', '4'])
    _, _, _, _, qf, _ = parse_lender_wizard_parameters(_wizard(filters))
    assert qf['occupancy'] == ['1', '2'] and qf['construction'] == ['1'] and qf['loan_type'] == ['1', '4']


def test_the_sql_builder_refuses_query_filters_with_unknown_values():
    for field in ('action_taken', 'occupancy', 'total_units', 'construction', 'loan_type', 'loan_purpose'):
        with pytest.raises(FilterValueError):
            apply_filters_to_sql_template('SELECT 1', {field: [HOSTILE]})
    with pytest.raises(FilterValueError):
        apply_filters_to_sql_template('SELECT 1', {'exclude_reverse_mortgages': HOSTILE})
    assert apply_filters_to_sql_template('SELECT 1', {'action_taken': ['1', '2'], 'total_units': ['5+']}) == 'SELECT 1'


def test_a_rejected_request_returns_an_error_and_builds_no_query(monkeypatch):
    def no_client(*a, **k):
        raise AssertionError('a BigQuery client was requested for a rejected request')
    monkeypatch.setattr(core, 'get_bigquery_client', no_client)

    class Tracker:
        def __init__(self):
            self.done = None

        def update_progress(self, *a, **k):
            pass

        def complete(self, success=True, error=None):
            self.done = (success, error)

    tracker = Tracker()
    result = core.run_lender_analysis(_wizard(dict(PANEL_DEFAULTS, occupancy=[HOSTILE])), None, tracker)
    assert result['success'] is False and result['status'] == 400 and result['error_type'] == 'invalid_filter'
    assert 'occupancy' in result['error'] and HOSTILE not in result['error']
    assert tracker.done == (False, result['error'])


def test_all_liens_choice_reaches_the_query_filters():
    """The panel's All liens choice was dropped by the Lender Report parser (2026-12-16)."""
    for choice, want in (('all', 'all'), ('first', 'first'), (None, 'first')):
        filters = dict(PANEL_DEFAULTS)
        filters.pop('lienStatus', None)
        if choice:
            filters['lienStatus'] = choice
        assert parse_lender_wizard_parameters(_wizard(filters))[4]['lien_status'] == want
