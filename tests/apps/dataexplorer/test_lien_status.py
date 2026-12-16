"""First lien status: required for purchase and refinance, never applied to home equity."""
from pathlib import Path

from justdata.apps.dataexplorer.shared.filters import (
    LIEN_TEMPLATE_LINE, apply_lien_to_template, lien_status_clause)

APPS = Path(__file__).resolve().parents[3] / 'justdata' / 'apps'


def test_first_lien_clause_leaves_home_equity_alone():
    clause = lien_status_clause('first')
    assert clause == "(h.loan_purpose IN ('2','4') OR h.lien_status = '1')"
    assert lien_status_clause({}) == clause
    assert lien_status_clause({'lien_status': 'first'}, alias='') == "(loan_purpose IN ('2','4') OR lien_status = '1')"


def test_all_liens_adds_no_restriction():
    assert lien_status_clause('all') == '1=1'
    assert lien_status_clause({'lien_status': 'all'}) == '1=1'


def test_lendsight_templates_carry_first_lien_for_purchase_and_refinance_only():
    for name in ('mortgage_report.sql', 'state_hhi_lender_amounts.sql'):
        sql = (APPS / 'lendsight' / 'sql_templates' / name).read_text(encoding='utf-8')
        assert "(h.loan_purpose IN ('2','4') OR h.lien_status = '1')" in sql, name
    ct = (APPS / 'lendsight' / 'ct_queries.py').read_text(encoding='utf-8')
    assert "(h.loan_purpose IN ('2','4') OR h.lien_status = '1')" in ct


def test_dataexplorer_swaps_the_template_line_for_all_liens():
    sql = (APPS / 'lendsight' / 'sql_templates' / 'mortgage_report.sql').read_text(encoding='utf-8')
    assert LIEN_TEMPLATE_LINE in sql
    assert apply_lien_to_template(sql, 'first') == sql
    swapped = apply_lien_to_template(sql, 'all')
    assert LIEN_TEMPLATE_LINE not in swapped and 'lien_status' not in swapped.split('WHERE', 1)[1]


def test_every_area_query_function_takes_lien_status_and_core_passes_it():
    """core.py passes lien_status to the area query; a missing parameter failed every area report."""
    import inspect
    from justdata.apps.dataexplorer import data_utils
    for fn in (data_utils.execute_area_mortgage_query, data_utils.build_area_mortgage_query,
               data_utils.execute_mortgage_query_with_filters, data_utils._apply_mortgage_filters):
        assert 'lien_status' in inspect.signature(fn).parameters, fn.__name__
    core_src = (APPS / 'dataexplorer' / 'core.py').read_text(encoding='utf-8')
    assert "lien_status=filters.get('lien_status', 'first')" in core_src


def test_area_query_defaults_to_first_lien_and_all_liens_drops_it():
    from justdata.apps.dataexplorer import data_utils
    tpl = (APPS / 'lendsight' / 'sql_templates' / 'mortgage_report.sql').read_text(encoding='utf-8')
    first, _ = data_utils.build_area_mortgage_query(tpl, ['Marion County, Indiana'], [2025], ['purchase', 'refinance', 'equity'])
    assert "(h.loan_purpose IN ('2','4') OR h.lien_status = '1')" in first
    every, _ = data_utils.build_area_mortgage_query(
        tpl, ['Marion County, Indiana'], [2025], ['purchase', 'refinance', 'equity'], lien_status='all')
    assert 'h.lien_status' not in every.split('WHERE', 1)[1]
