"""Monthly 2025 incomes made annual (Nova, BoxCar) and MergerMeter borrower
income over loans that reported an income above zero (Jay, 2026-12-07)."""
import pandas as pd

from justdata.shared.core.hmda_income_fix import MONTHLY_INCOME, corrected_hmda, use_corrected_hmda

NOVA, BOXCAR = "549300HIVO8XPBPNVG69", "549300T7HRS5DVBUPQ06"


def test_lenders_and_conversions():
    assert MONTHLY_INCOME == {(NOVA, 2025): (12, 1), (BOXCAR, 2025): (12, 1000)}


def test_subquery_keeps_every_column_and_redoes_the_flags():
    sql = corrected_hmda("justdata-ncrc.shared.de_hmda")
    assert sql.startswith("(SELECT * REPLACE(") and sql.endswith("FROM `justdata-ncrc.shared.de_hmda`)")
    assert f"WHEN lei = '{NOVA}' AND CAST(activity_year AS INT64) = 2025 THEN CAST(ROUND(income * 12 / 1) AS INT64)" in sql
    assert f"WHEN lei = '{BOXCAR}' AND CAST(activity_year AS INT64) = 2025 THEN CAST(ROUND(income * 12 / 1000) AS INT64)" in sql
    for col in ("is_low_income_borrower", "is_moderate_income_borrower", "is_middle_income_borrower",
                "is_upper_income_borrower", "is_lmib"):
        assert f"AS {col}" in sql
    assert "<= 50" in sql and "> 50 AND" in sql and "<= 80" in sql and "> 120" in sql


def test_lendsight_template_reads_the_corrected_table():
    from justdata.apps.lendsight.core import load_sql_template
    sql = load_sql_template()
    assert "FROM (SELECT * REPLACE(" in sql and NOVA in sql
    assert "FROM `justdata-ncrc.dataexplorer.de_hmda` h" not in sql


def test_use_corrected_hmda_replaces_only_the_named_table():
    sql = "SELECT 1 FROM `a.b.de_hmda` h JOIN `a.b.other` o"
    out = use_corrected_hmda(sql, "a.b.de_hmda")
    assert "`a.b.other`" in out and out.count("FROM `a.b.de_hmda`") == 1 and "REPLACE(" in out


def test_mergermeter_queries_use_reported_income():
    from justdata.apps.mergermeter.query_builders import build_hmda_peer_query, build_hmda_subject_query
    for q in (build_hmda_subject_query("X", ["24031"], ["2025"]), build_hmda_peer_query("X", ["24031"], ["2025"])):
        assert "CASE WHEN h.is_lmib AND h.income > 0 THEN 1 ELSE 0 END as is_lmib" in q
        assert "COUNTIF(has_income = 1) as income_loans" in q
        assert "SAFE_DIVIDE(COUNTIF(is_lmib = 1), COUNTIF(has_income = 1)) * 100 as lmib_percentage" in q
        assert NOVA in q


def test_excel_lmib_share_is_over_loans_with_income():
    from openpyxl import Workbook
    from justdata.shared.reporting.excel.computations import (
        _calculate_mortgage_grand_total, _compute_mortgage_pct_diff, _write_mortgage_metric_new_format)
    bank = _calculate_mortgage_grand_total(pd.DataFrame({'total_loans': [100], 'income_loans': [80], 'lmib_loans': [20],
                                                         'lmict_loans': [10]}))
    peer = _calculate_mortgage_grand_total(pd.DataFrame({'total_loans': [200], 'lmib_loans': [40]}))
    assert bank['income_loans'] == 80 and peer['income_loans'] == 200  # no column: all loans
    ws = Workbook().active
    _write_mortgage_metric_new_format(ws, 1, 1, 'LMIB%', bank)
    _write_mortgage_metric_new_format(ws, 2, 1, 'LMICT%', bank)
    assert ws.cell(1, 1).value == 0.25 and ws.cell(2, 1).value == 0.10
    assert abs(_compute_mortgage_pct_diff('LMIB%', bank, peer) - 0.05) < 1e-9
