"""SB goals annualize over the chosen baseline years, not a fixed two."""
import pandas as pd
from openpyxl import Workbook

from justdata.shared.reporting.excel.worksheets.sb_goals import _create_sb_goals_sheet

ROW = {'state_name': 'Maryland', 'sb_loans_total': 300, 'lmict_count': 90,
       'lmict_loans_amount': 900000.0, 'loans_rev_under_1m_count': 150,
       'amount_rev_under_1m': 1500000.0}


def _grand_total_sb_proposal(years):
    wb = Workbook()
    _create_sb_goals_sheet(wb, pd.DataFrame([ROW]), years)
    ws = wb['SB Goals']
    assert ws.cell(3, 2).value == 'SB Loans'
    return float(ws.cell(3, 4).value)


def test_two_baseline_years():
    assert _grand_total_sb_proposal(['2023', '2024']) == 300 / 2 * 1.2 * 5


def test_three_baseline_years():
    assert _grand_total_sb_proposal(['2022', '2023', '2024']) == 300 / 3 * 1.2 * 5
