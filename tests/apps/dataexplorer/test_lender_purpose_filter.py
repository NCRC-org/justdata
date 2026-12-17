"""The lender report honors the loan purpose filter (QA follow-up F4, 2026-12-04:
TD Bank, Philadelphia metro, Home purchase only still showed refinance and home
equity loans because '@loan_purpose' was hard-coded to 'all')."""
import inspect

from justdata.apps.dataexplorer.lender_analysis import core
from justdata.apps.dataexplorer.lender_analysis.filters import loan_purpose_clause
from justdata.apps.lendsight.data_utils import loan_purpose_param


def test_no_hard_coded_all_purposes_left():
    assert "'@loan_purpose', \"'all'\"" not in inspect.getsource(core)


def test_purpose_param_and_clause():
    assert loan_purpose_param(['purchase']) == 'purchase'
    assert loan_purpose_param(['purchase', 'refinance', 'equity']) == 'all'
    assert loan_purpose_clause(['purchase']) == "h.loan_purpose IN ('1')"
    assert loan_purpose_clause(['refinance', 'equity']) == "h.loan_purpose IN ('31', '32', '2', '4')"
    # Loan purpose 5 is never counted: none or all three still name the codes
    assert loan_purpose_clause(None) == loan_purpose_clause(['purchase', 'refinance', 'equity']) == "h.loan_purpose IN ('1', '31', '32', '2', '4')"


def test_peer_sheet_query_has_a_purpose_slot():
    from pathlib import Path
    sql = (Path(core.__file__).parents[1] / "sql_templates" / "peer_data.sql").read_text(encoding="utf-8")
    assert "{purpose_clause}" in sql
